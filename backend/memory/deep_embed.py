"""Local numpy embedding layer for deep retrieval (no external dependencies).

No embedding API is available in this environment (the configured LLM gateway
exposes only chat models; no ollama / sentence-transformers / faiss either), so
this module provides a dependency-free dense-vector embedding:

    char n-gram bag  ->  TF-IDF weighting  ->  truncated SVD projection

The SVD projection is what makes this a *quantitative* vector retrieval rather
than plain lexical matching: it maps documents into a latent space where
co-occurring n-grams land near each other, so a query can score against chunks
that share no exact tokens.

Model state (vocab, IDF, projection) is persisted in ``memory_embed_model`` so
vectors stay reproducible across restarts and incremental ingestion.

To upgrade to a real embedding provider later, implement ``EmbedProvider`` and
pass it to ``DeepRetriever``; nothing else needs to change.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Any, Protocol

try:  # numpy is the only hard requirement for this layer
    import numpy as np
except Exception:  # pragma: no cover - numpy missing
    np = None  # type: ignore

DEFAULT_DIM = 192
MAX_VOCAB = 60000
NGRAM_MIN = 2
NGRAM_MAX = 4

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_LATIN_RE = re.compile(r"[A-Za-z0-9_]+")


class EmbedProvider(Protocol):
    """Pluggable embedding provider interface."""

    name: str
    model: str
    dim: int

    def fit(self, texts: list[str]) -> None: ...

    def encode(self, texts: list[str]) -> "np.ndarray": ...


# --------------------------------------------------------------------------- features


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def ngrams(text: str) -> list[str]:
    """Extract char n-grams; CJK uses dense char n-grams, latin uses word pieces.

    Chinese has no word boundaries, so char n-grams (2-4) are the standard
    robust choice; for latin identifiers we keep whole words plus sub-word
    pieces so that ``FSSVMotionBlend`` also yields ``fssv``, ``motion`` etc.
    """
    norm = _normalize(text)
    if not norm:
        return []
    feats: list[str] = []

    for run in _LATIN_RE.findall(norm):
        if len(run) >= 2:
            feats.append(run)
            # camelCase / snake_case sub-pieces
            for piece in re.split(r"[_\-]", run):
                if len(piece) >= 3 and piece != run:
                    feats.append(piece)
            if len(run) > 6:
                for i in range(0, len(run) - 3):
                    feats.append(run[i : i + 4])

    # Dense char n-grams over CJK runs (and mixed text) give semantic-ish recall.
    compact = re.sub(r"\s+", "", norm)
    n = len(compact)
    for k in range(NGRAM_MIN, NGRAM_MAX + 1):
        if n < k:
            continue
        for i in range(n - k + 1):
            feats.append(compact[i : i + k])
    return feats


class LocalNgramSvdEmbedder:
    """TF-IDF + truncated SVD dense embedding built on numpy only."""

    name = "local_ngram_svd"
    model = "char-ngram-tfidf-svd"

    def __init__(self, dim: int = DEFAULT_DIM) -> None:
        if np is None:
            raise RuntimeError("numpy 未安装，无法启用本地向量检索层")
        self.dim = int(dim)
        # Remember the requested dimensionality so a refit after load_state()
        # restores the intended size instead of reusing a stale smaller dim.
        self._target_dim = int(dim)
        self.vocab: dict[str, int] = {}
        self.idf: "np.ndarray" = np.zeros(0, dtype=np.float32)
        self.projection: "np.ndarray" = np.zeros((0, 0), dtype=np.float32)
        self.doc_count = 0

    # ------------------------------------------------------------------ state
    def to_state(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "model": self.model,
            "dim": self.dim,
            "vocab": self.vocab,
            "idf": self.idf.tolist() if self.idf.size else [],
            "projection": self.projection.tolist() if self.projection.size else [],
            "doc_count": self.doc_count,
        }

    def load_state(self, state: dict[str, Any]) -> None:
        self.dim = int(state.get("dim") or DEFAULT_DIM)
        # Keep _target_dim at the configured size; a refit must not inherit a
        # stale, smaller dimension from a previously persisted model.
        self._target_dim = max(int(self._target_dim or DEFAULT_DIM), self.dim)
        self.vocab = {str(k): int(v) for k, v in (state.get("vocab") or {}).items()}
        idf = state.get("idf") or []
        self.idf = np.asarray(idf, dtype=np.float32) if idf else np.zeros(0, dtype=np.float32)
        proj = state.get("projection") or []
        self.projection = (
            np.asarray(proj, dtype=np.float32) if proj else np.zeros((0, 0), dtype=np.float32)
        )
        self.doc_count = int(state.get("doc_count") or 0)

    @property
    def fitted(self) -> bool:
        return bool(self.vocab) and self.idf.size == len(self.vocab) and self.projection.size > 0

    # ------------------------------------------------------------------ fit
    def fit(self, texts: list[str]) -> None:
        """Build vocab + IDF + SVD projection from a corpus."""
        texts = [t for t in (texts or []) if t and t.strip()]
        if not texts:
            raise ValueError("没有可用于训练向量的文本")

        df: dict[str, int] = {}
        doc_feats: list[list[str]] = []
        for t in texts:
            feats = ngrams(t)
            doc_feats.append(feats)
            for f in set(feats):
                df[f] = df.get(f, 0) + 1

        # Keep the most informative features (highest document frequency), capped.
        if len(df) > MAX_VOCAB:
            keep = sorted(df.items(), key=lambda kv: kv[1], reverse=True)[:MAX_VOCAB]
            df = dict(keep)
        self.vocab = {f: i for i, f in enumerate(sorted(df.keys()))}
        n_docs = len(texts)
        self.doc_count = n_docs

        idf = np.zeros(len(self.vocab), dtype=np.float32)
        for f, i in self.vocab.items():
            idf[i] = math.log((1.0 + n_docs) / (1.0 + df[f])) + 1.0
        self.idf = idf

        # Build the TF-IDF matrix (docs x vocab) as a dense float32 array.
        # Chunk counts here are modest, so dense is acceptable and keeps SVD simple.
        mat = np.zeros((n_docs, len(self.vocab)), dtype=np.float32)
        for row, feats in enumerate(doc_feats):
            if not feats:
                continue
            counts: dict[int, int] = {}
            for f in feats:
                idx = self.vocab.get(f)
                if idx is not None:
                    counts[idx] = counts.get(idx, 0) + 1
            if not counts:
                continue
            total = float(sum(counts.values()))
            for idx, c in counts.items():
                mat[row, idx] = (c / total) * idf[idx]

        # Truncated SVD. X = U S Vt ; we keep Vt[:dim] as the projection.
        # Use numpy's SVD directly (exact) rather than a Gram eigen-decomposition:
        # the Gram route discards near-zero eigenvalues and collapses the effective
        # dimension to a handful of components, which is too coarse for retrieval.
        dim = max(2, min(self.dim, min(mat.shape) - 1 if min(mat.shape) > 2 else 2))
        try:
            # mat is (n_docs x vocab); n_docs << vocab, so compute the thin SVD.
            u, s, vt = np.linalg.svd(mat, full_matrices=False)
            k = max(2, min(dim, vt.shape[0]))
            proj = vt[:k].T  # (vocab x k)
            if not np.isfinite(proj).all():
                raise ValueError("SVD 产出非有限值")
            self.projection = np.ascontiguousarray(proj, dtype=np.float32)
            self.dim = int(self.projection.shape[1])
        except Exception:
            # Degenerate corpus: fall back to an identity-like projection so the
            # pipeline still produces usable (lexical) vectors.
            self.projection = np.eye(len(self.vocab), dtype=np.float32)[:, : max(2, min(dim, len(self.vocab)))]
            self.dim = int(self.projection.shape[1])

    # ------------------------------------------------------------------ encode
    def _tfidf_row(self, text: str) -> "np.ndarray":
        vec = np.zeros(len(self.vocab), dtype=np.float32)
        feats = ngrams(text)
        if not feats:
            return vec
        counts: dict[int, int] = {}
        for f in feats:
            idx = self.vocab.get(f)
            if idx is not None:
                counts[idx] = counts.get(idx, 0) + 1
        if not counts:
            return vec
        total = float(sum(counts.values()))
        for idx, c in counts.items():
            vec[idx] = (c / total) * self.idf[idx]
        return vec

    def encode(self, texts: list[str]) -> "np.ndarray":
        """Encode texts into L2-normalized dense vectors (n x dim)."""
        if not self.fitted:
            raise RuntimeError("向量模型尚未训练")
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            row = self._tfidf_row(t)
            dense = row @ self.projection
            norm = float(np.linalg.norm(dense))
            if norm > 1e-9:
                dense = dense / norm
            out[i] = dense
        return out

    def encode_one(self, text: str) -> list[float]:
        return self.encode([text])[0].tolist()


def cosine_top_k(
    query_vec: list[float] | "np.ndarray",
    matrix: "np.ndarray",
    ids: list[str],
    top_k: int = 8,
    min_score: float = 0.0,
) -> list[tuple[str, float]]:
    """Rank ``ids`` by cosine similarity of ``matrix`` rows against ``query_vec``."""
    if np is None or matrix is None or len(ids) == 0:
        return []
    q = np.asarray(query_vec, dtype=np.float32)
    qn = float(np.linalg.norm(q))
    if qn <= 1e-9:
        return []
    q = q / qn
    if matrix.shape[1] != q.shape[0]:
        return []
    scores = matrix @ q
    order = np.argsort(scores)[::-1]
    out: list[tuple[str, float]] = []
    for i in order[: max(1, top_k)]:
        s = float(scores[i])
        if s < min_score:
            continue
        out.append((ids[i], s))
    return out


def vector_to_json(vec: list[float] | "np.ndarray") -> str:
    arr = np.asarray(vec, dtype=np.float32) if np is not None else vec
    return json.dumps([round(float(x), 6) for x in (arr.tolist() if hasattr(arr, "tolist") else arr)])


def vector_from_json(raw: str) -> "np.ndarray":
    if np is None:
        return []
    try:
        return np.asarray(json.loads(raw or "[]"), dtype=np.float32)
    except Exception:
        return np.zeros(0, dtype=np.float32)


def now_ts() -> float:
    return time.time()
