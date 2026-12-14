"""Deep retrieval over full raw source text (chunks + dense vectors).

Flow:
    memories (compact, truncated)
        -> source_ref -> recover_full_text()  (full original text)
        -> split_chunks()                     (overlapping paragraph chunks)
        -> embedder.encode()                  (dense vectors, persisted)
        -> deep_search()                      (vector + lexical hybrid, RRF)

This is the layer that lets a hit on a compact memory be expanded to the
untruncated original text, and lets a query find paragraphs that were dropped
by the scanner's truncation.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Any

from backend.memory.deep_embed import (
    LocalNgramSvdEmbedder,
    cosine_top_k,
    vector_from_json,
    vector_to_json,
)
from backend.memory.deep_source import recover_full_text, split_chunks
from backend.memory.store import rewrite_query_for_recall, tokenize_for_search

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None  # type: ignore

MODEL_ID = "default"


class DeepRetriever:
    """Owns memory_chunks + the embedding model; provides deep search."""

    def __init__(self, repo: Any, embedder: Any | None = None) -> None:
        self.repo = repo
        self.embedder = embedder or LocalNgramSvdEmbedder()
        self._loaded = False

    # ------------------------------------------------------------------ db
    def _connect(self) -> sqlite3.Connection:
        return self.repo._connect()

    def _load_model(self) -> None:
        if self._loaded:
            return
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM memory_embed_model WHERE id = ?", (MODEL_ID,)
            ).fetchone()
        finally:
            conn.close()
        if row:
            try:
                self.embedder.load_state(
                    {
                        "dim": row["dim"],
                        "vocab": json.loads(row["vocab_json"] or "{}"),
                        "idf": json.loads(row["idf_json"] or "[]"),
                        "projection": json.loads(row["projection_json"] or "[]"),
                        "doc_count": row["doc_count"],
                    }
                )
            except Exception:
                pass
        self._loaded = True

    def _save_model(self) -> None:
        state = self.embedder.to_state()
        now = time.time()
        with self.repo._write_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO memory_embed_model
                        (id, provider, model, dim, vocab_json, idf_json, projection_json,
                         doc_count, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        provider = excluded.provider,
                        model = excluded.model,
                        dim = excluded.dim,
                        vocab_json = excluded.vocab_json,
                        idf_json = excluded.idf_json,
                        projection_json = excluded.projection_json,
                        doc_count = excluded.doc_count,
                        updated_at = excluded.updated_at
                    """,
                    (
                        MODEL_ID,
                        state["provider"],
                        state["model"],
                        state["dim"],
                        json.dumps(state["vocab"], ensure_ascii=False),
                        json.dumps(state["idf"]),
                        json.dumps(state["projection"]),
                        state["doc_count"],
                        now,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    # ------------------------------------------------------------------ ingest
    def ingest_memory(self, memory: dict[str, Any], full_text: str | None = None) -> int:
        """Chunk + store full text for one memory. Returns chunk count written."""
        source = str(memory.get("source") or "")
        source_ref = str(memory.get("source_ref") or "")
        mem_id = str(memory.get("id") or "")
        if not mem_id or not source_ref:
            return 0

        text = full_text if full_text is not None else recover_full_text(source, source_ref, self.repo)
        if not text or len(text) < 40:
            return 0

        pieces = split_chunks(text)
        if not pieces:
            return 0

        now = time.time()
        with self.repo._write_lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM memory_chunks WHERE memory_id = ?", (mem_id,))
                for idx, (c_start, c_end, c_text) in enumerate(pieces):
                    conn.execute(
                        """
                        INSERT INTO memory_chunks
                            (id, memory_id, source, source_ref, project_name, chunk_index,
                             char_start, char_end, chunk_text, token_count,
                             embedding_provider, embedding_model, embedding_dim,
                             embedding_json, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?)
                        """,
                        (
                            f"chk_{uuid.uuid4().hex[:16]}",
                            mem_id,
                            source,
                            source_ref,
                            str(memory.get("project_name") or ""),
                            idx,
                            c_start,
                            c_end,
                            c_text,
                            len(tokenize_for_search(c_text).split()),
                            self.embedder.name,
                            self.embedder.model,
                            now,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        return len(pieces)

    def build_vectors(self, memory_ids: list[str] | None = None, refit: bool = False) -> dict[str, int]:
        """Train (or reuse) the embedder and vectorize stored chunks."""
        conn = self._connect()
        try:
            if memory_ids:
                marks = ",".join("?" for _ in memory_ids)
                rows = conn.execute(
                    f"SELECT id, chunk_text FROM memory_chunks WHERE memory_id IN ({marks}) ORDER BY id",
                    memory_ids,
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, chunk_text FROM memory_chunks ORDER BY id"
                ).fetchall()
            all_rows = conn.execute("SELECT id, chunk_text FROM memory_chunks ORDER BY id").fetchall()
        finally:
            conn.close()

        if not rows:
            return {"chunks": 0, "dim": 0, "refit": 0}

        self._load_model()
        refit_done = 0
        if refit or not self.embedder.fitted:
            corpus = [str(r["chunk_text"]) for r in all_rows]
            # Reset to the configured target dimension: a previously persisted
            # model may carry a stale (much smaller) dim that would otherwise
            # be reused and silently degrade retrieval quality.
            self.embedder.dim = getattr(self.embedder, "_target_dim", None) or self.embedder.dim
            self.embedder.fit(corpus)
            self._save_model()
            self._loaded = True
            refit_done = 1
            # Dimension may change after a refit: clear stale vectors.
            with self.repo._write_lock:
                c2 = self._connect()
                try:
                    c2.execute(
                        "UPDATE memory_chunks SET embedding_json = '', embedding_dim = 0"
                    )
                    c2.commit()
                finally:
                    c2.close()
            # Re-read rows so we vectorize everything consistently.
            conn = self._connect()
            try:
                rows = conn.execute("SELECT id, chunk_text FROM memory_chunks ORDER BY id").fetchall()
            finally:
                conn.close()

        ids = [str(r["id"]) for r in rows]
        texts = [str(r["chunk_text"]) for r in rows]
        vecs = self.embedder.encode(texts)

        with self.repo._write_lock:
            conn = self._connect()
            try:
                for cid, vec in zip(ids, vecs):
                    conn.execute(
                        """
                        UPDATE memory_chunks
                        SET embedding_json = ?, embedding_dim = ?, embedding_provider = ?, embedding_model = ?
                        WHERE id = ?
                        """,
                        (
                            vector_to_json(vec),
                            self.embedder.dim,
                            self.embedder.name,
                            self.embedder.model,
                            cid,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        return {"chunks": len(ids), "dim": self.embedder.dim, "refit": refit_done}

    # ------------------------------------------------------------------ search
    def deep_search(
        self,
        query: str,
        *,
        memory_ids: list[str] | None = None,
        project_name: str = "",
        limit: int = 8,
        min_score: float = 0.05,
    ) -> list[dict[str, Any]]:
        """Hybrid vector + lexical search over chunks, fused with RRF."""
        q = (query or "").strip()
        if not q:
            return []
        self._load_model()
        if not self.embedder.fitted:
            return []

        conn = self._connect()
        try:
            clauses = ["c.embedding_dim > 0"]
            params: list[Any] = []
            if memory_ids:
                marks = ",".join("?" for _ in memory_ids)
                clauses.append(f"c.memory_id IN ({marks})")
                params.extend(memory_ids)
            if project_name:
                clauses.append("c.project_name = ?")
                params.append(project_name)
            where = " AND ".join(clauses)
            rows = conn.execute(
                f"""
                SELECT c.id, c.memory_id, c.source, c.source_ref, c.project_name,
                       c.chunk_index, c.char_start, c.char_end, c.chunk_text,
                       c.embedding_json, m.title AS memory_title, m.layer, m.date_key
                FROM memory_chunks c
                LEFT JOIN memories m ON m.id = c.memory_id
                WHERE {where}
                """,
                params,
            ).fetchall()
        finally:
            conn.close()

        if not rows:
            return []

        ids = [str(r["id"]) for r in rows]
        mat = np.vstack([vector_from_json(str(r["embedding_json"])) for r in rows])

        # Route 1: dense vector similarity
        qv = self.embedder.encode_one(q)
        vec_hits = cosine_top_k(qv, mat, ids, top_k=min(60, len(ids)), min_score=min_score)
        vec_rank = {cid: i + 1 for i, (cid, _) in enumerate(vec_hits)}
        vec_score = dict(vec_hits)

        # Route 2: lexical token overlap (catches exact identifiers)
        q_tokens = set(tokenize_for_search(rewrite_query_for_recall(q)).split())
        lex_scores: list[tuple[str, float]] = []
        lex_sets: dict[str, set[str]] = {}
        if q_tokens:
            for r in rows:
                cid = str(r["id"])
                d_tokens = set(tokenize_for_search(str(r["chunk_text"])).split())
                lex_sets[cid] = d_tokens
                inter = len(q_tokens & d_tokens)
                if inter:
                    lex_scores.append((cid, inter / max(1, len(q_tokens))))
        lex_scores.sort(key=lambda kv: kv[1], reverse=True)
        lex_rank = {cid: i + 1 for i, (cid, _) in enumerate(lex_scores[:60])}
        lex_score = dict(lex_scores)

        # RRF fusion
        rrf_k = 12.0
        by_id = {str(r["id"]): r for r in rows}
        scored: list[dict[str, Any]] = []
        for cid in set(vec_rank) | set(lex_rank):
            row = by_id[cid]
            rrf = 0.0
            routes: list[str] = []
            if cid in vec_rank:
                rrf += 1.0 / (rrf_k + vec_rank[cid])
                routes.append("vector")
            if cid in lex_rank:
                rrf += 1.0 / (rrf_k + lex_rank[cid])
                routes.append("lexical")
            scored.append(
                {
                    "chunk_id": cid,
                    "memory_id": str(row["memory_id"]),
                    "source": str(row["source"]),
                    "source_ref": str(row["source_ref"]),
                    "project_name": str(row["project_name"]),
                    "chunk_index": int(row["chunk_index"]),
                    "char_range": [int(row["char_start"]), int(row["char_end"])],
                    "chunk_text": str(row["chunk_text"]),
                    "memory_title": str(row["memory_title"] or ""),
                    "layer": str(row["layer"] or ""),
                    "date_key": str(row["date_key"] or ""),
                    "score": round(rrf, 5),
                    "vector_score": round(vec_score.get(cid, 0.0), 4),
                    "lexical_score": round(lex_score.get(cid, 0.0), 4),
                    "routes": routes,
                }
            )

        scored.sort(key=lambda x: x["score"], reverse=True)

        # Light MMR: avoid returning near-duplicate chunks from the same memory.
        selected: list[dict[str, Any]] = []
        seen_text: set[str] = set()
        for cand in scored:
            if len(selected) >= max(1, min(30, limit)):
                break
            key = cand["chunk_text"][:200]
            if key in seen_text:
                continue
            seen_text.add(key)
            selected.append(cand)
        return selected

    def get_full_text(self, memory_id: str) -> str:
        """Reassemble the stored full text for one memory from its chunks."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT chunk_text, char_start, char_end FROM memory_chunks "
                "WHERE memory_id = ? ORDER BY chunk_index",
                (memory_id,),
            ).fetchall()
        finally:
            conn.close()
        if not rows:
            return ""
        # Chunks overlap; rebuild by non-overlapping char ranges.
        out: list[str] = []
        last_end = 0
        for r in rows:
            start = int(r["char_start"])
            text = str(r["chunk_text"])
            if start >= last_end:
                out.append(text)
                last_end = int(r["char_end"])
            elif not out:
                out.append(text)
                last_end = int(r["char_end"])
        return "\n".join(out).strip()

    def stats(self) -> dict[str, Any]:
        conn = self._connect()
        try:
            chunks = conn.execute("SELECT COUNT(*) FROM memory_chunks").fetchone()[0]
            vectorized = conn.execute(
                "SELECT COUNT(*) FROM memory_chunks WHERE embedding_dim > 0"
            ).fetchone()[0]
            mems = conn.execute(
                "SELECT COUNT(DISTINCT memory_id) FROM memory_chunks"
            ).fetchone()[0]
            total_chars = conn.execute(
                "SELECT COALESCE(SUM(length(chunk_text)), 0) FROM memory_chunks"
            ).fetchone()[0]
            model = conn.execute(
                "SELECT * FROM memory_embed_model WHERE id = ?", (MODEL_ID,)
            ).fetchone()
        finally:
            conn.close()
        return {
            "chunks": int(chunks),
            "vectorized_chunks": int(vectorized),
            "memories_with_chunks": int(mems),
            "total_chunk_chars": int(total_chars),
            "model": {
                "provider": str(model["provider"]) if model else "",
                "model": str(model["model"]) if model else "",
                "dim": int(model["dim"]) if model else 0,
                "vocab": len(json.loads(model["vocab_json"] or "{}")) if model else 0,
                "doc_count": int(model["doc_count"]) if model else 0,
            },
        }
