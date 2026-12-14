"""Layered SQLite + FTS5 + TF-IDF/RRF/MMR hybrid memory store (Memmy core extracted)."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
import sqlite3
import time
import uuid
from collections import Counter
from typing import Any

from backend.db.repository import Repository, date_key_from_ts
from backend.memory.redactor import redact_secrets

VALID_LAYERS = ("L1", "L2", "L3", "UserMemory", "Skill")
VALID_STATUSES = ("active", "archived", "deleted")

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]{1,32}")
_STRIP_PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fff]+")

LAYER_PRIOR_BOOST: dict[str, float] = {
    "UserMemory": 1.18,
    "L3": 1.15,
    "L2": 1.12,
    "Skill": 1.10,
    "L1": 1.00,
}


def tokenize_for_search(text: str) -> str:
    """Produce space-separated search tokens including CJK unigrams/bigrams and English stems."""
    if not text:
        return ""
    tokens: list[str] = []
    seen_cap = 0
    for word in _LATIN_WORD_RE.findall(text.lower()):
        tokens.append(word)
        seen_cap += 1
        if seen_cap >= 400:
            break
    for run in _CJK_RUN_RE.findall(text):
        n = len(run)
        if n == 1:
            tokens.append(run)
        else:
            for i in range(n - 1):
                tokens.append(run[i : i + 2])
                if i + 3 <= n:
                    tokens.append(run[i : i + 3])
        if len(tokens) >= 900:
            break
    return " ".join(tokens)


def _token_counter(text: str) -> Counter[str]:
    toks = tokenize_for_search(text).split()
    return Counter(toks)


def _cosine_similarity(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _jaccard_tokens(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def content_digest(layer: str, title: str, content: str) -> str:
    norm = _STRIP_PUNCT_RE.sub("", f"{layer}|{title}|{content}".lower()).strip()
    return hashlib.sha256(norm.encode("utf-8", errors="ignore")).hexdigest()[:24]


_QUERY_FILLER_RE = re.compile(
    r"(?:请问|帮我|告诉我|查一下|回忆一下|还记得|之前|以前|最近|为什么|怎么|如何|是什么|有哪些|什么|一下|关于|的|了|吗|呢|\b(?:please|help me|tell me|what|how|why|when|where|which|about|did we|is there)\b)",
    re.IGNORECASE,
)


def rewrite_query_for_recall(raw_query: str) -> str:
    """Strip conversational filler to sharpen FTS5 & TF-IDF recall (Memmy query-rewrite)."""
    q = (raw_query or "").strip()
    if not q:
        return ""
    stripped = _QUERY_FILLER_RE.sub(" ", q)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    return stripped if len(stripped) >= 2 else q


def _build_fts_query(raw_query: str) -> str:
    """Build a safe OR-based FTS5 MATCH expression from mixed Chinese/English query."""
    rewritten = rewrite_query_for_recall(raw_query)
    toks = list(dict.fromkeys(tokenize_for_search(rewritten).split()))[:20]
    if not toks:
        return ""
    escaped = ['"' + t.replace('"', '""') + '"' for t in toks if t]
    return " OR ".join(escaped)


class MemoryStore:
    """Manages layered memories (L1/L2/L3/UserMemory/Skill), FTS5 indexing, and hybrid recall."""

    def __init__(self, repo: Repository):
        self.repo = repo

    def _connect(self) -> sqlite3.Connection:
        return self.repo._connect()

    def _sanitize(self, text: str) -> str:
        return self.repo.redact_text(redact_secrets(text or ""))

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
        except Exception:
            d["tags"] = []
        try:
            d["metadata"] = json.loads(d.pop("metadata_json", "{}") or "{}")
        except Exception:
            d["metadata"] = {}
        return d

    def _sync_fts(self, conn: sqlite3.Connection, row_id: str, title: str, summary: str, content: str, tags: list[str], project_name: str) -> None:
        conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (row_id,))
        tags_text = " ".join(str(t) for t in tags if t)
        combined = f"{title}\n{summary}\n{content}\n{tags_text}\n{project_name}"
        search_tokens = tokenize_for_search(combined)
        conn.execute(
            """
            INSERT INTO memories_fts (memory_id, title, summary, content, tags_text, project_name, search_tokens)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (row_id, title, summary, content, tags_text, project_name, search_tokens),
        )

    # ------------------------------------------------------------------ CRUD

    def upsert_memory(
        self,
        *,
        layer: str,
        content: str,
        kind: str = "trace",
        source: str = "manual",
        title: str = "",
        summary: str = "",
        project_name: str = "",
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        importance: float = 0.5,
        evidence_quote: str = "",
        source_ref: str = "",
        date_key: str | None = None,
        created_at: float | None = None,
        status: str = "active",
    ) -> tuple[dict[str, Any], bool]:
        """Insert or update a memory (deduplicating by source_ref or content_hash). Returns (item, created)."""
        if layer not in VALID_LAYERS:
            raise ValueError(f"不支持的记忆层级: {layer}")
        if status not in VALID_STATUSES:
            status = "active"

        clean_content = self._sanitize(content).strip()
        if not clean_content:
            raise ValueError("记忆内容不能为空")
        clean_title = self._sanitize(title).strip()[:160]
        clean_summary = self._sanitize(summary).strip()[:1200]
        clean_quote = self._sanitize(evidence_quote).strip()[:800]
        clean_project = (project_name or "").strip()[:120]
        clean_tags = [str(t).strip()[:40] for t in (tags or []) if str(t).strip()][:12]
        clean_meta = metadata if isinstance(metadata, dict) else {}

        if not clean_title:
            first_line = clean_content.splitlines()[0].strip()
            clean_title = first_line[:80] + ("…" if len(first_line) > 80 else "")
        if not clean_summary:
            clean_summary = clean_content[:260] + ("…" if len(clean_content) > 260 else "")

        now = time.time()
        ts = float(created_at) if created_at else now
        dkey = date_key or date_key_from_ts(ts)
        digest = content_digest(layer, clean_title, clean_content)
        imp = max(0.0, min(1.0, float(importance)))

        with self.repo._write_lock:
            conn = self._connect()
            try:
                existing = None
                if source_ref:
                    existing = conn.execute(
                        "SELECT * FROM memories WHERE source = ? AND source_ref = ? AND status != 'deleted' LIMIT 1",
                        (source, source_ref),
                    ).fetchone()
                if existing is None:
                    existing = conn.execute(
                        "SELECT * FROM memories WHERE content_hash = ? AND layer = ? AND status != 'deleted' LIMIT 1",
                        (digest, layer),
                    ).fetchone()

                if existing is not None:
                    mem_id = str(existing["id"])
                    old_tags = json.loads(existing["tags_json"] or "[]")
                    merged_tags = list(dict.fromkeys([*old_tags, *clean_tags]))[:12]
                    old_meta = json.loads(existing["metadata_json"] or "{}")
                    merged_meta = {**old_meta, **clean_meta}
                    conn.execute(
                        """
                        UPDATE memories
                        SET kind = ?, project_name = ?, title = ?, content = ?, summary = ?,
                            tags_json = ?, metadata_json = ?, content_hash = ?, importance = ?,
                            evidence_quote = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            kind or existing["kind"],
                            clean_project or existing["project_name"],
                            clean_title,
                            clean_content,
                            clean_summary,
                            json.dumps(merged_tags, ensure_ascii=False),
                            json.dumps(merged_meta, ensure_ascii=False),
                            digest,
                            max(float(existing["importance"]), imp),
                            clean_quote or existing["evidence_quote"],
                            now,
                            mem_id,
                        ),
                    )
                    self._sync_fts(
                        conn, mem_id, clean_title, clean_summary, clean_content, merged_tags, clean_project or existing["project_name"]
                    )
                    conn.commit()
                    row = conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
                    return self._row_to_dict(row), False

                mem_id = f"mem_{uuid.uuid4().hex[:16]}"
                conn.execute(
                    """
                    INSERT INTO memories
                        (id, layer, kind, status, source, project_name, title, content, summary,
                         tags_json, metadata_json, content_hash, importance, evidence_quote,
                         date_key, source_ref, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mem_id,
                        layer,
                        kind,
                        status,
                        source,
                        clean_project,
                        clean_title,
                        clean_content,
                        clean_summary,
                        json.dumps(clean_tags, ensure_ascii=False),
                        json.dumps(clean_meta, ensure_ascii=False),
                        digest,
                        imp,
                        clean_quote,
                        dkey,
                        source_ref,
                        ts,
                        now,
                    ),
                )
                self._sync_fts(conn, mem_id, clean_title, clean_summary, clean_content, clean_tags, clean_project)
                conn.commit()
                row = conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
                return self._row_to_dict(row), True
            finally:
                conn.close()

    def get_memory(self, memory_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            return self._row_to_dict(row) if row else None
        finally:
            conn.close()

    def update_memory(self, memory_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        current = self.get_memory(memory_id)
        if not current:
            return None

        title = self._sanitize(str(patch.get("title", current["title"]))).strip()[:160]
        content = self._sanitize(str(patch.get("content", current["content"]))).strip()
        summary = self._sanitize(str(patch.get("summary", current["summary"]))).strip()[:1200]
        layer = str(patch.get("layer", current["layer"]))
        if layer not in VALID_LAYERS:
            layer = current["layer"]
        kind = str(patch.get("kind", current["kind"]))
        status = str(patch.get("status", current["status"]))
        if status not in VALID_STATUSES:
            status = current["status"]
        project_name = str(patch.get("project_name", current["project_name"])).strip()[:120]
        tags = patch.get("tags", current["tags"])
        if not isinstance(tags, list):
            tags = current["tags"]
        clean_tags = [str(t).strip()[:40] for t in tags if str(t).strip()][:12]
        metadata = patch.get("metadata", current["metadata"])
        if not isinstance(metadata, dict):
            metadata = current["metadata"]
        importance = max(0.0, min(1.0, float(patch.get("importance", current["importance"]))))
        digest = content_digest(layer, title, content)
        now = time.time()

        with self.repo._write_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE memories
                    SET layer = ?, kind = ?, status = ?, project_name = ?, title = ?, content = ?,
                        summary = ?, tags_json = ?, metadata_json = ?, content_hash = ?,
                        importance = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        layer,
                        kind,
                        status,
                        project_name,
                        title,
                        content,
                        summary,
                        json.dumps(clean_tags, ensure_ascii=False),
                        json.dumps(metadata, ensure_ascii=False),
                        digest,
                        importance,
                        now,
                        memory_id,
                    ),
                )
                if status == "deleted":
                    conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
                else:
                    self._sync_fts(conn, memory_id, title, summary, content, clean_tags, project_name)
                conn.commit()
                row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
                return self._row_to_dict(row) if row else None
            finally:
                conn.close()

    def delete_memory(self, memory_id: str) -> bool:
        with self.repo._write_lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
                conn.execute(
                    "DELETE FROM memory_relations WHERE from_memory_id = ? OR to_memory_id = ?",
                    (memory_id, memory_id),
                )
                cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def delete_by_source(self, source: str) -> int:
        """Delete all memories originating from a specific source (e.g. cleaning legacy desktop_ocr)."""
        with self.repo._write_lock:
            conn = self._connect()
            try:
                ids = [
                    r[0]
                    for r in conn.execute("SELECT id FROM memories WHERE source = ?", (source,)).fetchall()
                ]
                if not ids:
                    return 0
                placeholders = ",".join("?" for _ in ids)
                conn.execute(f"DELETE FROM memories_fts WHERE memory_id IN ({placeholders})", ids)
                conn.execute(
                    f"DELETE FROM memory_relations WHERE from_memory_id IN ({placeholders}) OR to_memory_id IN ({placeholders})",
                    [*ids, *ids],
                )
                cur = conn.execute("DELETE FROM memories WHERE source = ?", (source,))
                conn.commit()
                return int(cur.rowcount)
            finally:
                conn.close()

    def delete_claw_memories(self) -> int:
        """Remove any memories originating from Claw / OpenClaw workspaces or sources."""
        with self.repo._write_lock:
            conn = self._connect()
            try:
                ids = [
                    r[0]
                    for r in conn.execute(
                        "SELECT id FROM memories WHERE lower(source) LIKE '%claw%' OR lower(project_name) LIKE '%claw%'"
                    ).fetchall()
                ]
                if not ids:
                    return 0
                placeholders = ",".join("?" for _ in ids)
                conn.execute(f"DELETE FROM memories_fts WHERE memory_id IN ({placeholders})", ids)
                conn.execute(
                    f"DELETE FROM memory_relations WHERE from_memory_id IN ({placeholders}) OR to_memory_id IN ({placeholders})",
                    [*ids, *ids],
                )
                cur = conn.execute(f"DELETE FROM memories WHERE id IN ({placeholders})", ids)
                conn.commit()
                return int(cur.rowcount)
            finally:
                conn.close()

    def get_project_context(self, project_name: str, limit_traces: int = 8) -> dict[str, Any]:
        """Return a structured cross-agent project brief: L3 World Model + L2 Policies + Work Memories + Recent Agent Traces."""
        proj = (project_name or "").strip()
        if not proj:
            return {
                "project_name": "",
                "world_models": [],
                "policies": [],
                "work_memories": [],
                "recent_traces": [],
                "user_memories": self.list_memories(layer="UserMemory", limit=8)["items"],
            }

        # Exact match first; fallback to case-insensitive substring recall if needed
        all_proj = self.list_memories(project_name=proj, limit=80)["items"]
        if not all_proj:
            # Fuzzy project match across stored memories
            all_proj = self.recall(proj, limit=25)

        world_models = [m for m in all_proj if m["layer"] == "L3"][:3]
        policies = [m for m in all_proj if m["layer"] in ("L2", "Skill")][:6]
        work_memories = [m for m in all_proj if m["layer"] == "L1" and m["kind"] == "work_memory"][:8]
        recent_traces = [
            m
            for m in all_proj
            if m["layer"] == "L1" and m["kind"] != "work_memory" and m["source"] != "desktop_ocr"
        ][:limit_traces]
        user_memories = self.list_memories(layer="UserMemory", limit=6)["items"]

        return {
            "project_name": proj,
            "world_models": world_models,
            "policies": policies,
            "work_memories": work_memories,
            "recent_traces": recent_traces,
            "user_memories": user_memories,
        }

    def add_relation(
        self, from_memory_id: str, to_memory_id: str, relation: str = "derived_from", strength: float = 1.0
    ) -> None:
        with self.repo._write_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO memory_relations (from_memory_id, to_memory_id, relation, strength, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (from_memory_id, to_memory_id, relation, float(strength), time.time()),
                )
                conn.commit()
            finally:
                conn.close()

    def list_memories(
        self,
        *,
        layer: str = "",
        kind: str = "",
        source: str = "",
        project_name: str = "",
        status: str = "active",
        query: str = "",
        start_date: str = "",
        end_date: str = "",
        limit: int = 80,
        offset: int = 0,
    ) -> dict[str, Any]:
        conn = self._connect()
        try:
            where = ["1 = 1"]
            params: list[Any] = []
            if status and status != "all":
                where.append("status = ?")
                params.append(status)
            else:
                where.append("status != 'deleted'")
            if layer:
                where.append("layer = ?")
                params.append(layer)
            if kind:
                where.append("kind = ?")
                params.append(kind)
            if source:
                where.append("source = ?")
                params.append(source)
            if project_name:
                where.append("project_name = ?")
                params.append(project_name)
            if start_date:
                where.append("date_key >= ?")
                params.append(start_date)
            if end_date:
                where.append("date_key <= ?")
                params.append(end_date)
            if query.strip():
                like = f"%{query.strip()}%"
                where.append("(title LIKE ? OR summary LIKE ? OR content LIKE ? OR tags_json LIKE ? OR project_name LIKE ?)")
                params.extend([like, like, like, like, like])

            where_sql = " AND ".join(where)
            total = conn.execute(f"SELECT COUNT(*) FROM memories WHERE {where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT * FROM memories
                WHERE {where_sql}
                ORDER BY updated_at DESC, created_at DESC
                LIMIT ? OFFSET ?
                """,
                [*params, max(1, min(500, limit)), max(0, offset)],
            ).fetchall()
            return {"items": [self._row_to_dict(r) for r in rows], "total": int(total)}
        finally:
            conn.close()

    def list_memories_in_date_range(
        self, start_date: str, end_date: str, layers: tuple[str, ...] | None = None, limit: int = 120
    ) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            where = ["status = 'active'", "date_key BETWEEN ? AND ?"]
            params: list[Any] = [start_date, end_date]
            if layers:
                placeholders = ",".join("?" for _ in layers)
                where.append(f"layer IN ({placeholders})")
                params.extend(layers)
            rows = conn.execute(
                f"""
                SELECT * FROM memories
                WHERE {' AND '.join(where)}
                ORDER BY created_at ASC
                LIMIT ?
                """,
                [*params, limit],
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]
        finally:
            conn.close()

    # --------------------------------------------------------- Hybrid Recall

    def recall(
        self,
        query: str,
        *,
        layers: list[str] | None = None,
        sources: list[str] | None = None,
        project_name: str = "",
        start_date: str = "",
        end_date: str = "",
        limit: int = 8,
        mmr_lambda: float = 0.72,
    ) -> list[dict[str, Any]]:
        """Hybrid retrieval: FTS5 BM25 + local char-ngram TF-IDF cosine + RRF + MMR diversity."""
        q = (query or "").strip()
        max_out = max(1, min(30, int(limit)))
        conn = self._connect()
        try:
            filter_clauses = ["m.status = 'active'"]
            filter_params: list[Any] = []
            if layers:
                valid = [l for l in layers if l in VALID_LAYERS]
                if valid:
                    filter_clauses.append(f"m.layer IN ({','.join('?' for _ in valid)})")
                    filter_params.extend(valid)
            if sources:
                clean_src = [s for s in sources if s]
                if clean_src:
                    filter_clauses.append(f"m.source IN ({','.join('?' for _ in clean_src)})")
                    filter_params.extend(clean_src)
            if project_name:
                filter_clauses.append("m.project_name = ?")
                filter_params.append(project_name)
            if start_date:
                filter_clauses.append("m.date_key >= ?")
                filter_params.append(start_date)
            if end_date:
                filter_clauses.append("m.date_key <= ?")
                filter_params.append(end_date)

            where_sql = " AND ".join(filter_clauses)

            # Empty query: return most important & recent memories
            if not q:
                rows = conn.execute(
                    f"""
                    SELECT m.* FROM memories m
                    WHERE {where_sql}
                    ORDER BY m.importance DESC, m.updated_at DESC
                    LIMIT ?
                    """,
                    [*filter_params, max_out],
                ).fetchall()
                return [{**self._row_to_dict(r), "score": round(float(r["importance"]), 4), "routes": ["recent"]} for r in rows]

            # Route 1: FTS5 BM25 lexical recall
            fts_ranks: dict[str, int] = {}
            candidate_rows: dict[str, dict[str, Any]] = {}
            fts_expr = _build_fts_query(q)
            if fts_expr:
                try:
                    fts_rows = conn.execute(
                        f"""
                        SELECT m.*, bm25(memories_fts) AS rank_score
                        FROM memories_fts
                        JOIN memories m ON m.id = memories_fts.memory_id
                        WHERE memories_fts MATCH ? AND {where_sql}
                        ORDER BY rank_score ASC
                        LIMIT 60
                        """,
                        [fts_expr, *filter_params],
                    ).fetchall()
                    for idx, row in enumerate(fts_rows):
                        item = self._row_to_dict(row)
                        item.pop("rank_score", None)
                        mid = item["id"]
                        fts_ranks[mid] = idx + 1
                        candidate_rows[mid] = item
                except sqlite3.OperationalError:
                    pass

            # Pool recent/important candidates for Route 2 (TF-IDF cosine) even if FTS missed synonyms
            pool_rows = conn.execute(
                f"""
                SELECT m.* FROM memories m
                WHERE {where_sql}
                ORDER BY m.updated_at DESC
                LIMIT 180
                """,
                filter_params,
            ).fetchall()
            for row in pool_rows:
                mid = str(row["id"])
                if mid not in candidate_rows:
                    candidate_rows[mid] = self._row_to_dict(row)

            if not candidate_rows:
                return []

            # Route 2: Local TF-IDF / token cosine similarity
            rewritten_q = rewrite_query_for_recall(q)
            q_vec = _token_counter(rewritten_q)
            q_lower = rewritten_q.lower()
            cosine_scores: list[tuple[str, float]] = []
            doc_token_sets: dict[str, set[str]] = {}
            for mid, item in candidate_rows.items():
                doc_text = f"{item['title']} {item['summary']} {item['content'][:800]} {' '.join(item['tags'])} {item['project_name']}"
                d_vec = _token_counter(doc_text)
                doc_token_sets[mid] = set(d_vec.keys())
                sim = _cosine_similarity(q_vec, d_vec)
                if q_lower in doc_text.lower():
                    sim = min(1.0, sim + 0.35)
                if sim > 0.02:
                    cosine_scores.append((mid, sim))
            cosine_scores.sort(key=lambda kv: kv[1], reverse=True)
            cosine_ranks = {mid: idx + 1 for idx, (mid, _) in enumerate(cosine_scores[:60])}
            cosine_map = dict(cosine_scores)

            # Route 3: RRF Fusion + Recency & Layer & Importance boost
            rrf_k = 12.0
            now = time.time()
            scored: list[dict[str, Any]] = []
            for mid, item in candidate_rows.items():
                in_fts = mid in fts_ranks
                in_cos = mid in cosine_ranks
                if not in_fts and not in_cos:
                    continue
                rrf = 0.0
                routes: list[str] = []
                if in_fts:
                    rrf += 1.0 / (rrf_k + fts_ranks[mid])
                    routes.append("fts5_bm25")
                if in_cos:
                    rrf += 1.0 / (rrf_k + cosine_ranks[mid])
                    routes.append("semantic_ngram")

                age_days = max(0.0, (now - float(item["updated_at"])) / 86400.0)
                recency_factor = 1.0 + 0.20 * math.exp(-age_days / 14.0)
                importance_factor = 0.85 + 0.35 * float(item["importance"])
                layer_factor = LAYER_PRIOR_BOOST.get(item["layer"], 1.0)
                final_score = rrf * recency_factor * importance_factor * layer_factor

                scored.append(
                    {
                        **item,
                        "score": round(final_score, 5),
                        "cosine": round(cosine_map.get(mid, 0.0), 4),
                        "routes": routes,
                    }
                )

            if not scored:
                return []

            # Normalize scores to [0, 1] for MMR
            max_s = max(x["score"] for x in scored) or 1.0
            for x in scored:
                x["_norm_score"] = x["score"] / max_s

            # MMR diversification (Memmy mmrRecallHits)
            pool = sorted(scored, key=lambda x: x["_norm_score"], reverse=True)[: max(max_out * 4, 24)]
            selected: list[dict[str, Any]] = []
            lam = max(0.3, min(0.95, float(mmr_lambda)))

            while pool and len(selected) < max_out:
                best_idx = 0
                best_mmr = -1e9
                for idx, cand in enumerate(pool):
                    rel = cand["_norm_score"]
                    if not selected:
                        redundancy = 0.0
                    else:
                        cand_set = doc_token_sets.get(cand["id"], set())
                        redundancy = max(
                            _jaccard_tokens(cand_set, doc_token_sets.get(prior["id"], set()))
                            for prior in selected
                        )
                    mmr_val = lam * rel - (1.0 - lam) * redundancy
                    if mmr_val > best_mmr:
                        best_mmr = mmr_val
                        best_idx = idx
                picked = pool.pop(best_idx)
                picked.pop("_norm_score", None)
                selected.append(picked)

            return selected
        finally:
            conn.close()

    # ------------------------------------------------------------ Checkpoints

    def get_checkpoint(self, source_id: str, file_path: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM memory_source_checkpoints WHERE source_id = ? AND file_path = ?",
                (source_id, file_path),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def upsert_checkpoint(
        self,
        source_id: str,
        file_path: str,
        mtime: float,
        file_size: int,
        cursor_offset: int,
        items_ingested: int,
    ) -> None:
        now = time.time()
        with self.repo._write_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO memory_source_checkpoints
                        (source_id, file_path, mtime, file_size, cursor_offset, items_ingested, last_scanned_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source_id, file_path) DO UPDATE SET
                        mtime = excluded.mtime,
                        file_size = excluded.file_size,
                        cursor_offset = excluded.cursor_offset,
                        items_ingested = excluded.items_ingested,
                        last_scanned_at = excluded.last_scanned_at
                    """,
                    (source_id, file_path, mtime, file_size, cursor_offset, items_ingested, now),
                )
                conn.commit()
            finally:
                conn.close()

    def reset_checkpoints(self, source_ids: list[str] | None = None) -> int:
        """Clear scan checkpoints (all or for specific sources) so updated parsers re-scan cleanly."""
        with self.repo._write_lock:
            conn = self._connect()
            try:
                if source_ids:
                    placeholders = ",".join("?" for _ in source_ids)
                    cur = conn.execute(
                        f"DELETE FROM memory_source_checkpoints WHERE source_id IN ({placeholders})",
                        source_ids,
                    )
                else:
                    cur = conn.execute("DELETE FROM memory_source_checkpoints")
                conn.commit()
                return int(cur.rowcount)
            finally:
                conn.close()

    # ------------------------------------------------------------------ Stats

    def get_stats(self) -> dict[str, Any]:
        conn = self._connect()
        try:
            total = conn.execute("SELECT COUNT(*) FROM memories WHERE status = 'active'").fetchone()[0]
            by_layer_rows = conn.execute(
                "SELECT layer, COUNT(*) AS cnt FROM memories WHERE status = 'active' GROUP BY layer"
            ).fetchall()
            by_layer = {l: 0 for l in VALID_LAYERS}
            for r in by_layer_rows:
                by_layer[r["layer"]] = int(r["cnt"])

            by_source_rows = conn.execute(
                "SELECT source, COUNT(*) AS cnt FROM memories WHERE status = 'active' GROUP BY source ORDER BY cnt DESC"
            ).fetchall()
            by_source = {r["source"]: int(r["cnt"]) for r in by_source_rows}

            by_kind_rows = conn.execute(
                "SELECT kind, COUNT(*) AS cnt FROM memories WHERE status = 'active' GROUP BY kind ORDER BY cnt DESC"
            ).fetchall()
            by_kind = {r["kind"]: int(r["cnt"]) for r in by_kind_rows}

            projects_rows = conn.execute(
                """
                SELECT project_name, COUNT(*) AS cnt
                FROM memories
                WHERE status = 'active' AND project_name != ''
                GROUP BY project_name
                ORDER BY cnt DESC
                LIMIT 20
                """
            ).fetchall()
            projects = [{"name": r["project_name"], "count": int(r["cnt"])} for r in projects_rows]

            today_key = dt.date.today().strftime("%Y-%m-%d")
            today_count = conn.execute(
                "SELECT COUNT(*) FROM memories WHERE status = 'active' AND date_key = ?",
                (today_key,),
            ).fetchone()[0]

            return {
                "total": int(total),
                "today_count": int(today_count),
                "by_layer": by_layer,
                "by_source": by_source,
                "by_kind": by_kind,
                "projects": projects,
            }
        finally:
            conn.close()
