"""Raw source recovery + chunking for the deep retrieval layer.

The compact ``memories.content`` written by the scanners is intentionally
truncated (see ``agent_scanners._ingest_turns``: ``q[:1200]`` / ``a[:1800]``).
This module recovers the *full* original text for a memory and slices it into
overlapping chunks, so a hit on a compact memory can be expanded and searched at
paragraph granularity.

Design note: rather than re-implementing each tool's session format, this module
**reuses the scanner's own parsers** (``_parse_*_file``). That keeps the recovery
logic byte-identical to ingestion and automatically handles quirks such as
DSH's ``.jsonl.zstd`` compression.

Nothing here mutates ``memories``; it only feeds ``memory_chunks``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from backend.memory import agent_scanners as scanners

# Chunk sizing. Overlap keeps sentences that straddle a boundary retrievable.
CHUNK_CHARS = 900
CHUNK_OVERLAP = 180
MIN_CHUNK_CHARS = 60

# source -> (parser callable, filename suffixes, needs_db_path)
_PARSERS: dict[str, tuple[Any, tuple[str, ...]]] = {
    "deepseek_harness": (scanners._parse_dsh_file, (".jsonl", ".zstd")),
    "claude_code": (scanners._parse_claude_code_file, (".jsonl",)),
    "codex": (scanners._parse_codex_file, (".jsonl",)),
    "workbuddy": (scanners._parse_workbuddy_file, (".jsonl",)),
}

# source_ref prefix used by the scanner for each source, when it is not
# "<conv_id>:<msg_id>".
_MD_PREFIX = "md:"


class _NullRepo:
    """Minimal stand-in so _resolve_source_paths works without a live DB."""

    def get_setting(self, key: str, default: Any = None) -> Any:
        return default


def source_roots(repo: Any | None = None) -> dict[str, Path]:
    """Read-only mirror of agent_scanners._resolve_source_paths.

    ``repo`` is optional: without it the markdown notes dir falls back to empty,
    which is fine because markdown recovery uses the absolute path in source_ref.
    """
    if repo is not None:
        try:
            return scanners._resolve_source_paths(repo)
        except Exception:
            pass
    return scanners._resolve_source_paths(_NullRepo())


def _candidate_files(root: Path, suffixes: tuple[str, ...]) -> list[Path]:
    """All session files under root, newest first (no lookback limit)."""
    if not root or not str(root) or not root.exists():
        return []
    if root.is_file():
        return [root]
    out: list[tuple[float, Path]] = []
    try:
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            low = p.name.lower()
            if not any(low.endswith(sfx) for sfx in suffixes):
                continue
            if any(part in ("node_modules", ".git", "__pycache__") for part in p.parts):
                continue
            try:
                out.append((p.stat().st_mtime, p))
            except OSError:
                continue
    except OSError:
        return []
    out.sort(key=lambda kv: kv[0], reverse=True)
    return [p for _, p in out]


def _turns_for_source(source: str, repo: Any | None = None) -> list[dict[str, Any]]:
    """Parse every session file for one source into normalized turns."""
    entry = _PARSERS.get(source)
    if not entry:
        return []
    parser, suffixes = entry
    root = source_roots(repo).get(source)
    if not root:
        return []

    turns: list[dict[str, Any]] = []
    for path in _candidate_files(root, suffixes):
        try:
            parsed = parser(path) or []
        except Exception:
            continue
        for t in parsed:
            if isinstance(t, dict):
                turns.append(t)
    return turns


def recover_full_text(source: str, source_ref: str, repo: Any | None = None) -> str:
    """Recover the untruncated original text for one memory.

    Returns '' when the raw source is unavailable (file deleted, ref unknown).
    """
    if not source_ref:
        return ""

    if source_ref.startswith(_MD_PREFIX):
        p = Path(source_ref[len(_MD_PREFIX) :])
        if not p.exists():
            return ""
        try:
            return p.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return ""

    roots = source_roots(repo)

    if source == "cursor":
        bits = source_ref.split(":")
        if len(bits) >= 3:
            try:
                turns = scanners._parse_cursor_vscdb(
                    roots["cursor"] / "globalStorage" / "state.vscdb"
                )
            except Exception:
                turns = []
            for t in turns:
                if str(t.get("turn_ref") or "") == source_ref:
                    return _compose(t.get("query", ""), t.get("answer", ""))
        return ""

    if source == "opencode":
        try:
            turns = scanners._parse_opencode_db(roots["opencode"])
        except Exception:
            turns = []
        for t in turns:
            if str(t.get("turn_ref") or "") == source_ref:
                return _compose(t.get("query", ""), t.get("answer", ""))
        return ""

    for t in _turns_for_source(source, repo):
        if str(t.get("turn_ref") or "") == source_ref:
            return _compose(t.get("query", ""), t.get("answer", ""))
    return ""


def _compose(query: Any, answer: Any) -> str:
    q = str(query or "").strip()
    a = str(answer or "").strip()
    if q and a:
        return f"用户请求：\n{q}\n\n助手回复与结果：\n{a}"
    return q or a


def split_chunks(text: str) -> list[tuple[int, int, str]]:
    """Split text into overlapping chunks on paragraph/sentence boundaries.

    Returns ``(char_start, char_end, chunk_text)`` tuples.
    """
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= CHUNK_CHARS:
        return [(0, len(text), text)]

    breaks: list[int] = []
    for m in re.finditer(r"\n\s*\n|\n|[。！？.!?;；]\s", text):
        breaks.append(m.end())
    breaks = sorted(set(breaks))

    out: list[tuple[int, int, str]] = []
    start = 0
    n = len(text)
    while start < n:
        ideal_end = min(start + CHUNK_CHARS, n)
        end = ideal_end
        if ideal_end < n:
            window_lo = start + int(CHUNK_CHARS * 0.65)
            cands = [b for b in breaks if window_lo <= b <= ideal_end]
            if cands:
                end = cands[-1]
        if end - start < MIN_CHUNK_CHARS and out:
            end = n
        chunk = text[start:end].strip()
        if chunk:
            out.append((start, end, chunk))
        if end >= n:
            break
        start = max(end - CHUNK_OVERLAP, start + 1)
    return out
