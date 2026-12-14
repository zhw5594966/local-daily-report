"""De-clawed local AI Agent & open-notes passive scanners (zero OpenClaw dependency).

Replaces Memmy's OpenClaw plugin/gateway path with pure read-only, incremental-checkpointed
local scanners for mainstream tools + an open Markdown/Obsidian notes directory scanner.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
import urllib.parse
from pathlib import Path
from typing import Any

from backend.db.repository import Repository, date_key_from_ts
from backend.memory.redactor import redact_secrets
from backend.memory.store import MemoryStore

# Explicitly excludes OpenClaw; lists supported open & native local alternatives.
SOURCE_CATALOG: list[dict[str, str]] = [
    {
        "id": "deepseek_harness",
        "name": "DeepSeek Harness (DSH)",
        "kind": "agent_jsonl",
        "description": "只读扫描 ~/.dsh/sessions 下的本地对话记录（免插件）",
    },
    {
        "id": "claude_code",
        "name": "Claude Code",
        "kind": "agent_jsonl",
        "description": "只读扫描 ~/.claude/projects 下的 JSONL 会话转录",
    },
    {
        "id": "codex",
        "name": "Codex CLI",
        "kind": "agent_jsonl",
        "description": "只读扫描 ~/.codex/sessions 下的任务执行记录",
    },
    {
        "id": "cursor",
        "name": "Cursor IDE",
        "kind": "agent_sqlite",
        "description": "只读读取 Cursor state.vscdb 中的 Composer 聊天记录",
    },
    {
        "id": "workbuddy",
        "name": "WorkBuddy",
        "kind": "agent_jsonl",
        "description": "只读扫描 ~/.workbuddy/projects 下的会话记录",
    },
    {
        "id": "opencode",
        "name": "OpenCode",
        "kind": "agent_sqlite",
        "description": "只读读取 ~/.local/share/opencode/opencode.db 会话库",
    },
    {
        "id": "markdown_notes",
        "name": "本地 Markdown / Obsidian 笔记目录",
        "kind": "open_notes",
        "description": "开放替代方案：同步自定义目录中的 .md 笔记、会议纪要与项目文档",
    },
]

_MEMMY_TAG_RE = re.compile(r"<memmy_memory_context[\s\S]*?</memmy_memory_context>", re.IGNORECASE)
_WORKSPACE_GUIDELINE_RE = re.compile(r"<workspace_guidelines>[\s\S]*?</workspace_guidelines>", re.IGNORECASE)
_SYSTEM_REMINDER_RE = re.compile(r"<system-reminder\b[^>]*>[\s\S]*?</system-reminder>", re.IGNORECASE)
_AGENT_WRAPPER_RE = re.compile(
    r"<(?:environment_context|permissions instructions|collaboration_mode|turn_aborted|local-command-caveat|ide_opened_file|ide_selection|INSTRUCTIONS|runtime_context|conversation_history_summary)>[\s\S]*?"
    r"</(?:environment_context|permissions instructions|collaboration_mode|turn_aborted|local-command-caveat|ide_opened_file|ide_selection|INSTRUCTIONS|runtime_context|conversation_history_summary)>",
    re.IGNORECASE,
)
_AGENTS_MD_HEADER_RE = re.compile(r"^\s*#\s*AGENTS\.md instructions(?:\s+for\s+[^\n]*)?\s*\n?", re.IGNORECASE)
_STOP_HOOK_NOISE_RE = re.compile(r"^\s*Ran\s+\d+\s+stop\s+hooks?\b", re.IGNORECASE)
_CURRENT_REQ_RE = re.compile(r"<current_user_request>([\s\S]*?)</current_user_request>", re.IGNORECASE)
_USER_QUERY_RE = re.compile(r"<user_query>([\s\S]*?)</user_query>", re.IGNORECASE)
_TIMESTAMP_DIR_RE = re.compile(
    r"(?:^(?:workbuddy-)?\d{4}-\d{2}-\d{2}(?:-\d{2}-\d{2}-\d{2})?$|workbuddy-\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
_GENERIC_DIRS = {
    "", "users", "admin", "administrator", "temp", "tmp", "desktop", "documents", "home",
    "empty-window", "workbuddy", "claw", "openclaw",
}
_SQLITE_SUFFIXES = (".vscdb", ".db", ".sqlite", ".sqlite3")


def _clean_user_prompt(raw: str) -> str:
    if not raw:
        return ""
    m_cur = _CURRENT_REQ_RE.search(raw)
    if m_cur:
        text = m_cur.group(1)
    else:
        m_uq = _USER_QUERY_RE.search(raw)
        text = m_uq.group(1) if m_uq else raw
    text = _MEMMY_TAG_RE.sub("", text)
    text = _WORKSPACE_GUIDELINE_RE.sub("", text)
    text = _SYSTEM_REMINDER_RE.sub("", text)
    text = _AGENT_WRAPPER_RE.sub("", text)
    text = _AGENTS_MD_HEADER_RE.sub("", text).strip()
    if text.startswith("The following is the Codex agent history "):
        return ""
    if _STOP_HOOK_NOISE_RE.match(text):
        return ""
    return text


def _extract_content_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                itype = str(item.get("type") or "")
                if itype in ("text", "input_text", "output_text", "user.text", ""):
                    txt = item.get("text") or item.get("content") or ""
                    if isinstance(txt, str) and txt.strip():
                        parts.append(txt.strip())
        return "\n".join(parts).strip()
    if isinstance(value, dict):
        return _extract_content_text(value.get("text") or value.get("content") or "")
    return ""


def _parse_iso_ts(value: Any, fallback: float) -> float:
    if isinstance(value, (int, float)):
        v = float(value)
        return v / 1000.0 if v > 1e12 else v
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            v = float(raw)
            return v / 1000.0 if v > 1e12 else v
        except ValueError:
            pass
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            return dt.datetime.fromisoformat(raw).timestamp()
        except Exception:
            pass
    return fallback


def _sqlite_ro_uri(db_path: Path) -> str:
    try:
        return f"{db_path.resolve().as_uri()}?mode=ro"
    except Exception:
        return f"file:{urllib.parse.quote(str(db_path))}?mode=ro"


def _file_change_signature(fp: Path) -> tuple[float, int]:
    """Return (effective_mtime, effective_size), folding SQLite -wal activity for DB files."""
    st = fp.stat()
    eff_mtime = st.st_mtime
    eff_size = st.st_size
    if fp.suffix.lower() in _SQLITE_SUFFIXES:
        wal = fp.with_name(f"{fp.name}-wal")
        try:
            if wal.is_file():
                wst = wal.stat()
                if wst.st_mtime > eff_mtime:
                    eff_mtime = wst.st_mtime
                eff_size += wst.st_size
        except OSError:
            pass
    return eff_mtime, eff_size


def _loads_json_obj(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _extract_lexical_text(raw: Any) -> str:
    """Extract plain text fallback from Cursor Lexical richText JSON."""
    obj = raw if isinstance(raw, dict) else _loads_json_obj(raw)
    if not obj:
        return ""
    parts: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            txt = node.get("text")
            if isinstance(txt, str) and txt:
                parts.append(txt)
            children = node.get("children")
            if isinstance(children, list):
                for ch in children:
                    walk(ch)
            root = node.get("root")
            if isinstance(root, dict):
                walk(root)
        elif isinstance(node, list):
            for ch in node:
                walk(ch)

    walk(obj)
    return " ".join(p.strip() for p in parts if p.strip()).strip()


def _project_from_path(raw_path: str) -> str:
    if not raw_path:
        return ""
    try:
        p = Path(raw_path.strip().rstrip("\\/"))
        name = p.name.strip()
        low = name.lower()
        if low in _GENERIC_DIRS or "claw" in low or _TIMESTAMP_DIR_RE.search(name):
            return ""
        return name[:80]
    except Exception:
        return ""


def _is_claw_path(path: Path) -> bool:
    low = str(path).lower()
    return any(tok in low for tok in ("openclaw", "-claw", "\\claw", "/claw", "claw\\"))


def _resolve_source_paths(repo: Repository) -> dict[str, Path]:
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
    mem_cfg = repo.get_setting("memory", {}) or {}
    md_dir_raw = str(mem_cfg.get("markdown_notes_dir") or "").strip()

    dsh_home = Path(os.environ.get("DSH_HOME") or (home / ".dsh"))
    claude_home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or (home / ".claude"))
    codex_home = Path(os.environ.get("CODEX_HOME") or (home / ".codex"))
    wb_home = Path(os.environ.get("WORKBUDDY_CONFIG_DIR") or os.environ.get("CODEBUDDY_CONFIG_DIR") or (home / ".workbuddy"))
    xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))

    return {
        "deepseek_harness": dsh_home / "sessions",
        "claude_code": claude_home / "projects",
        "codex": codex_home / "sessions",
        "cursor": appdata / "Cursor" / "User",
        "workbuddy": wb_home / "projects",
        "opencode": xdg_data / "opencode" / "opencode.db",
        "markdown_notes": Path(md_dir_raw).expanduser() if md_dir_raw else Path(""),
    }


def _collect_recent_files(root: Path, suffixes: tuple[str, ...], max_files: int = 40, lookback_days: int = 30) -> list[Path]:
    if not root or not str(root) or not root.exists():
        return []
    if root.is_file():
        return [root]
    cutoff = time.time() - lookback_days * 86400
    found: list[tuple[float, Path]] = []
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            # Prune heavy/irrelevant folders
            dirnames[:] = [
                d for d in dirnames
                if d not in ("node_modules", ".git", "__pycache__", "dist", "build", ".venv")
            ]
            for fn in filenames:
                low = fn.lower()
                if not any(low.endswith(sfx) for sfx in suffixes):
                    continue
                fp = Path(dirpath) / fn
                try:
                    eff_mtime, eff_size = _file_change_signature(fp)
                    is_sqlite = fp.suffix.lower() in _SQLITE_SUFFIXES
                    if eff_size <= 0:
                        continue
                    if not is_sqlite and eff_size > 128 * 1024 * 1024:
                        continue
                    if eff_mtime >= cutoff:
                        found.append((eff_mtime, fp))
                except OSError:
                    continue
    except OSError:
        return []
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [fp for _, fp in found[:max_files]]


def detect_local_sources(repo: Repository, store: MemoryStore) -> list[dict[str, Any]]:
    """Inspect machine for installed non-Claw local sources and return status + ingested counts."""
    paths = _resolve_source_paths(repo)
    mem_cfg = repo.get_setting("memory", {}) or {}
    enabled_set = set(mem_cfg.get("enabled_sources") or [])
    stats = store.get_stats()
    by_source = stats.get("by_source", {})

    results: list[dict[str, Any]] = []
    for meta in SOURCE_CATALOG:
        sid = meta["id"]
        path = paths[sid]
        configured = bool(str(path))
        detected = configured and path.exists()
        sample_count = 0
        if detected:
            if sid == "cursor":
                g_db = path / "globalStorage" / "state.vscdb"
                ws_dir = path / "workspaceStorage"
                sample_count = (1 if g_db.is_file() else 0) + len(_collect_recent_files(ws_dir, (".vscdb",), max_files=20, lookback_days=60))
            elif sid == "opencode":
                sample_count = 1 if path.is_file() else 0
            elif sid == "markdown_notes":
                sample_count = len(_collect_recent_files(path, (".md", ".markdown"), max_files=60, lookback_days=365))
            elif sid == "deepseek_harness":
                sample_count = len(_collect_recent_files(path, (".jsonl", ".zstd"), max_files=40, lookback_days=30))
            else:
                sample_count = len(_collect_recent_files(path, (".jsonl",), max_files=40, lookback_days=30))

        results.append(
            {
                **meta,
                "path": str(path) if configured else "",
                "detected": detected,
                "enabled": sid in enabled_set,
                "recent_files": sample_count,
                "ingested_count": int(by_source.get(sid, 0)),
            }
        )
    return results


_NODE_ZSTD_SCRIPT = (
    "const fs=require('fs'),z=require('zlib');"
    "const b=fs.readFileSync(process.argv[1]);"
    "const offs=[];"
    "for(let i=0;i<=b.length-4;i++){if(b[i]===0x28&&b[i+1]===0xb5&&b[i+2]===0x2f&&b[i+3]===0xfd)offs.push(i);}"
    "const out=[];"
    "for(let i=0;i<offs.length;i++){"
    "const s=offs[i],e=i+1<offs.length?offs[i+1]:b.length;"
    "try{out.push(z.zstdDecompressSync(b.subarray(s,e)).toString('utf8'));}catch{}}"
    "process.stdout.write(out.join(''));"
)


def _find_node_exe() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    dsh_home = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    cand = dsh_home / "dsh-runtimes" / "dsh-primary-runtime" / "dependencies" / "node" / "bin" / "node.exe"
    if cand.is_file():
        return str(cand)
    runtimes = dsh_home / "dsh-runtimes"
    if runtimes.is_dir():
        for p in runtimes.rglob("node.exe"):
            if p.is_file():
                return str(p)
    return None


def _read_zstd_lines(path: Path) -> list[str]:
    """Decompress single-frame or multi-frame .jsonl.zstd session files cleanly."""
    try:
        import zstandard as zstd  # type: ignore[import-not-found]

        raw = path.read_bytes()
        magic = b"\x28\xb5\x2f\xfd"
        offs: list[int] = []
        pos = 0
        while True:
            idx = raw.find(magic, pos)
            if idx == -1:
                break
            offs.append(idx)
            pos = idx + 4
        dctx = zstd.ZstdDecompressor()
        chunks: list[str] = []
        for i, start in enumerate(offs):
            end = offs[i + 1] if i + 1 < len(offs) else len(raw)
            try:
                chunks.append(dctx.decompress(raw[start:end], max_output_size=32 * 1024 * 1024).decode("utf-8", errors="replace"))
            except Exception:
                continue
        if chunks:
            return "".join(chunks).splitlines()
    except ImportError:
        pass
    except Exception:
        pass

    node_exe = _find_node_exe()
    if not node_exe:
        return []
    try:
        kwargs: dict[str, Any] = {"capture_output": True, "timeout": 20}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        res = subprocess.run([node_exe, "-e", _NODE_ZSTD_SCRIPT, str(path)], **kwargs)
        if res.returncode == 0 and res.stdout:
            return res.stdout.decode("utf-8", errors="replace").splitlines()
    except Exception:
        return []
    return []


def _iter_jsonl(path: Path):
    if path.suffix.lower() == ".zstd":
        for line in _read_zstd_lines(path):
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    yield obj
            except Exception:
                continue
        return

    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                    if isinstance(obj, dict):
                        yield obj
                except Exception:
                    continue
    except OSError:
        return


def _parse_dsh_file(path: Path) -> list[dict[str, Any]]:
    """Parse DeepSeek Harness session JSONL / JSONL.ZSTD into normalized turn dicts."""
    fallback_ts = path.stat().st_mtime
    conv_id = path.stem
    project_name = ""
    turns: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal cur
        if cur and cur["query"] and cur["answer"]:
            turns.append(cur)
        cur = None

    for ev in _iter_jsonl(path):
        etype = str(ev.get("type") or "")
        data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        ev_ts = _parse_iso_ts(ev.get("time") or ev.get("ts") or ev.get("timestamp") or ev.get("createdAt"), fallback_ts)
        if etype == "session":
            conv_id = str(ev.get("id") or data.get("id") or conv_id)
            project_name = _project_from_path(str(ev.get("cwd") or data.get("cwd") or "")) or project_name
        elif etype == "turn/start":
            flush()
            tno = data.get("turn")
            cur = {
                "turn_ref": f"{conv_id}:{tno if tno is not None else len(turns)}",
                "project_name": project_name,
                "query": "",
                "answer": "",
                "tools": [],
                "ts": ev_ts,
            }
        elif etype == "user/message":
            src = data.get("source") if isinstance(data.get("source"), dict) else {}
            src_kind = str(src.get("kind") or "")
            if src_kind and src_kind != "user":
                continue
            raw_txt = _extract_content_text(data.get("content"))
            if not src and raw_txt.lstrip().startswith(("<system-reminder", "<memmy_memory_context")):
                continue
            txt = _clean_user_prompt(raw_txt)
            if txt:
                if cur is not None and cur["answer"]:
                    flush()
                if cur is None:
                    cur = {
                        "turn_ref": f"{conv_id}:{len(turns)}",
                        "project_name": project_name,
                        "query": "",
                        "answer": "",
                        "tools": [],
                        "ts": ev_ts,
                    }
                cur["query"] = (cur["query"] + "\n" + txt).strip()
        elif etype == "assistant/message" and cur is not None:
            msg = data.get("message") if isinstance(data.get("message"), dict) else data
            txt = _extract_content_text(msg.get("content"))
            if txt:
                cur["answer"] = (cur["answer"] + "\n" + txt).strip()
            cur["ts"] = ev_ts
        elif etype == "tool/call" and cur is not None:
            tname = str(data.get("name") or "")
            if tname:
                cur["tools"].append(tname)
        elif etype == "turn/end":
            flush()
    flush()
    return turns[-40:]


def _parse_claude_code_file(path: Path) -> list[dict[str, Any]]:
    """Parse Claude Code project transcript JSONL."""
    fallback_ts = path.stat().st_mtime
    conv_id = path.stem
    fallback_proj = _project_from_path(path.parent.name.replace("-", "\\"))
    project_name = fallback_proj
    real_cwd_proj = ""
    turns: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal cur
        if cur and cur["query"] and cur["answer"]:
            turns.append(cur)
        cur = None

    for row in _iter_jsonl(path):
        if row.get("isSidechain") is True or row.get("isMeta") is True:
            continue
        conv_id = str(row.get("sessionId") or conv_id)
        if row.get("cwd"):
            found_proj = _project_from_path(str(row["cwd"]))
            if found_proj:
                if not real_cwd_proj:
                    for t in turns:
                        if t["project_name"] == fallback_proj or not t["project_name"]:
                            t["project_name"] = found_proj
                    if cur and (cur["project_name"] == fallback_proj or not cur["project_name"]):
                        cur["project_name"] = found_proj
                real_cwd_proj = found_proj
                project_name = found_proj
        rtype = str(row.get("type") or "")
        msg = row.get("message") if isinstance(row.get("message"), dict) else {}
        ts = _parse_iso_ts(row.get("timestamp"), fallback_ts)

        if rtype == "user":
            content = msg.get("content")
            # Ignore pure tool_result user rows
            if isinstance(content, list) and all(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
                continue
            txt = _clean_user_prompt(_extract_content_text(content))
            if txt:
                flush()
                cur = {
                    "turn_ref": f"{conv_id}:{row.get('uuid') or len(turns)}",
                    "project_name": project_name,
                    "query": txt,
                    "answer": "",
                    "tools": [],
                    "ts": ts,
                }
        elif rtype == "assistant" and cur is not None:
            content = msg.get("content")
            txt = _extract_content_text(content)
            if txt:
                cur["answer"] = (cur["answer"] + "\n" + txt).strip()
            if isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "tool_use" and item.get("name"):
                        cur["tools"].append(str(item["name"]))
            cur["ts"] = ts
    flush()
    return turns[-40:]


def _parse_codex_file(path: Path) -> list[dict[str, Any]]:
    """Parse Codex rollout JSONL."""
    fallback_ts = path.stat().st_mtime
    conv_id = path.stem
    project_name = ""
    turns: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal cur
        if cur and cur["query"] and cur["answer"]:
            turns.append(cur)
        cur = None

    for row in _iter_jsonl(path):
        rtype = str(row.get("type") or "")
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        ts = _parse_iso_ts(row.get("timestamp"), fallback_ts)
        if rtype == "session_meta":
            conv_id = str(payload.get("session_id") or payload.get("id") or conv_id)
            project_name = _project_from_path(str(payload.get("cwd") or "")) or project_name
        elif rtype == "turn_context" or (rtype == "event_msg" and payload.get("type") == "task_started"):
            if str(payload.get("model") or "") == "codex-auto-review":
                cur = None
                continue
            project_name = _project_from_path(str(payload.get("cwd") or "")) or project_name
            raw_tid = payload.get("turn_id")
            if raw_tid:
                target_ref = f"{conv_id}:{raw_tid}"
                if cur is None:
                    cur = {
                        "turn_ref": target_ref,
                        "project_name": project_name,
                        "query": "",
                        "answer": "",
                        "tools": [],
                        "ts": ts,
                    }
                elif cur["turn_ref"] != target_ref:
                    if cur["answer"]:
                        flush()
                        cur = {
                            "turn_ref": target_ref,
                            "project_name": project_name,
                            "query": "",
                            "answer": "",
                            "tools": [],
                            "ts": ts,
                        }
                    else:
                        cur["turn_ref"] = target_ref
                        if project_name and not cur["project_name"]:
                            cur["project_name"] = project_name
            elif cur is None or cur["answer"]:
                flush()
                cur = {
                    "turn_ref": f"{conv_id}:{len(turns)}",
                    "project_name": project_name,
                    "query": "",
                    "answer": "",
                    "tools": [],
                    "ts": ts,
                }
        elif rtype == "response_item" and payload.get("type") == "message":
            role = str(payload.get("role") or "")
            txt = _extract_content_text(payload.get("content"))
            if role == "user":
                clean = _clean_user_prompt(txt)
                if clean:
                    if cur is not None and cur["answer"]:
                        flush()
                    if cur is None:
                        cur = {
                            "turn_ref": f"{conv_id}:{len(turns)}",
                            "project_name": project_name,
                            "query": clean,
                            "answer": "",
                            "tools": [],
                            "ts": ts,
                        }
                    else:
                        cur["query"] = (cur["query"] + "\n" + clean).strip()
            elif role == "assistant" and cur is not None and txt:
                cur["answer"] = (cur["answer"] + "\n" + txt).strip()
                cur["ts"] = ts
        elif rtype == "response_item" and payload.get("type") in ("function_call", "custom_tool_call") and cur is not None:
            tname = str(payload.get("name") or "").strip()
            if tname and tname not in cur["tools"]:
                cur["tools"].append(tname)
        elif rtype == "event_msg" and payload.get("type") == "task_complete":
            flush()
    flush()
    return turns[-40:]


def _parse_workbuddy_file(path: Path) -> list[dict[str, Any]]:
    """Parse WorkBuddy JSONL session history (similar to Claude/OpenAI message format)."""
    fallback_ts = path.stat().st_mtime
    conv_id = path.stem
    project_name = _project_from_path(path.parent.name)
    turns: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal cur
        if cur and cur["query"] and cur["answer"]:
            turns.append(cur)
        cur = None

    for idx, row in enumerate(_iter_jsonl(path)):
        if row.get("isSidechain") is True or row.get("isMeta") is True:
            continue
        role = str(row.get("role") or row.get("type") or "").lower()
        msg = row.get("message") if isinstance(row.get("message"), dict) else row
        ts = _parse_iso_ts(row.get("timestamp") or row.get("createdAt"), fallback_ts)
        if row.get("cwd"):
            project_name = _project_from_path(str(row["cwd"])) or project_name
        if role in ("user", "human"):
            content = msg.get("content") if msg.get("content") is not None else msg.get("text")
            if isinstance(content, list) and all(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
                continue
            txt = _clean_user_prompt(_extract_content_text(content))
            if txt:
                flush()
                cur = {
                    "turn_ref": f"{conv_id}:{idx}",
                    "project_name": project_name,
                    "query": txt,
                    "answer": "",
                    "tools": [],
                    "ts": ts,
                }
        elif role == "assistant" and cur is not None:
            content = msg.get("content") if msg.get("content") is not None else msg.get("text")
            txt = _extract_content_text(content)
            if txt:
                cur["answer"] = (cur["answer"] + "\n" + txt).strip()
            if isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "tool_use" and item.get("name"):
                        tname = str(item["name"])
                        if tname not in cur["tools"]:
                            cur["tools"].append(tname)
            cur["ts"] = ts
    flush()
    return turns[-40:]


def _cursor_project_from_header(hdr_obj: dict[str, Any]) -> str:
    ws = hdr_obj.get("workspaceIdentifier")
    if isinstance(ws, dict):
        uri = ws.get("uri")
        if isinstance(uri, dict):
            fs_path = str(uri.get("fsPath") or uri.get("path") or "").strip()
            proj = _project_from_path(fs_path)
            if proj:
                return proj
    draft = hdr_obj.get("draftTarget")
    if isinstance(draft, dict) and isinstance(draft.get("environment"), dict):
        cfg = draft["environment"].get("configPath")
        if isinstance(cfg, dict):
            fs_path = str(cfg.get("fsPath") or "").strip()
            if fs_path:
                return Path(fs_path).stem[:80]
    return ""


def _parse_cursor_vscdb(
    db_path: Path,
    max_composers: int = 24,
    max_turns: int = 80,
) -> list[dict[str, Any]]:
    """Read-only Cursor state.vscdb Composer conversation extractor (headers + direct bubbleId fallback)."""
    turns: list[dict[str, Any]] = []
    if not db_path.is_file():
        return turns
    try:
        fallback_ts, _ = _file_change_signature(db_path)
    except OSError:
        return turns
    uri = _sqlite_ro_uri(db_path)
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
    except Exception:
        return turns

    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        if "cursorDiskKV" not in tables:
            return turns

        composer_entries: list[tuple[str, str, float]] = []
        if "composerHeaders" in tables:
            try:
                rows = conn.execute(
                    "SELECT composerId, value, COALESCE(lastUpdatedAt, createdAt) AS upd_ts FROM composerHeaders "
                    "WHERE COALESCE(isSubagent, 0) = 0 AND composerId IS NOT NULL "
                    "ORDER BY upd_ts DESC LIMIT ?",
                    (max_composers * 3,),
                ).fetchall()
                for cid, raw_val, upd in rows:
                    cid_s = str(cid or "").strip()
                    if not cid_s or cid_s == "empty-state-draft":
                        continue
                    proj = ""
                    hobj = _loads_json_obj(raw_val)
                    if hobj:
                        if hobj.get("isDraft") and not hobj.get("subtitle"):
                            continue
                        proj = _cursor_project_from_header(hobj)
                    composer_entries.append((cid_s, proj, _parse_iso_ts(upd, fallback_ts)))
                    if len(composer_entries) >= max_composers:
                        break
            except Exception:
                pass

        if not composer_entries:
            rows = conn.execute(
                "SELECT key, value FROM cursorDiskKV WHERE key LIKE 'composerData:%'"
            ).fetchall()
            ranked: list[tuple[float, str, str]] = []
            for k, raw_val in rows:
                cid_s = str(k).split(":", 1)[1] if ":" in str(k) else ""
                if not cid_s or cid_s == "empty-state-draft":
                    continue
                cobj = _loads_json_obj(raw_val) or {}
                if cobj.get("isSubagent"):
                    continue
                proj = _cursor_project_from_header(cobj)
                cts = _parse_iso_ts(cobj.get("lastUpdatedAt") or cobj.get("createdAt"), 0.0)
                ranked.append((cts, cid_s, proj))
            ranked.sort(key=lambda item: item[0], reverse=True)
            for cts, cid_s, proj in ranked[:max_composers]:
                composer_entries.append((cid_s, proj, cts or fallback_ts))

        for cid, header_proj, hdr_ts in composer_entries:
            row = conn.execute("SELECT value FROM cursorDiskKV WHERE key = ?", (f"composerData:{cid}",)).fetchone()
            cdata = _loads_json_obj(row[0]) if row else None
            if not isinstance(cdata, dict):
                cdata = {}

            title = str(cdata.get("name") or "").strip()
            project_name = header_proj or _cursor_project_from_header(cdata) or ""
            pending_ts = _parse_iso_ts(cdata.get("lastUpdatedAt") or cdata.get("createdAt"), hdr_ts)

            bubbles: list[tuple[float, int, str, dict[str, Any]]] = []
            headers = cdata.get("fullConversationHeadersOnly") or cdata.get("conversation") or []
            if isinstance(headers, list) and headers:
                for idx, item in enumerate(headers[-240:]):
                    if not isinstance(item, dict):
                        continue
                    bubble = item
                    bid = str(item.get("bubbleId") or idx)
                    if item.get("bubbleId") and not item.get("text"):
                        brow = conn.execute(
                            "SELECT value FROM cursorDiskKV WHERE key = ?",
                            (f"bubbleId:{cid}:{item['bubbleId']}",),
                        ).fetchone()
                        parsed_b = _loads_json_obj(brow[0]) if brow else None
                        if parsed_b is None:
                            continue
                        bubble = parsed_b
                    if isinstance(bubble, dict):
                        bts = _parse_iso_ts(bubble.get("createdAt"), pending_ts)
                        bubbles.append((bts, idx, bid, bubble))

            if not bubbles:
                brows = conn.execute(
                    "SELECT rowid, key, value FROM cursorDiskKV WHERE key LIKE ? ORDER BY rowid DESC LIMIT 300",
                    (f"bubbleId:{cid}:%",),
                ).fetchall()
                for rowid, bkey, bval in brows:
                    bubble = _loads_json_obj(bval)
                    if bubble is None:
                        continue
                    bid = str(bkey).split(":", 2)[-1]
                    bts = _parse_iso_ts(bubble.get("createdAt"), pending_ts)
                    bubbles.append((bts, int(rowid), bid, bubble))
                bubbles.sort(key=lambda t: (t[0], t[1]))

            cur_turn: dict[str, Any] | None = None

            def flush_cursor() -> None:
                nonlocal cur_turn
                if cur_turn and cur_turn["query"] and cur_turn["answer"]:
                    turns.append(cur_turn)
                cur_turn = None

            for bts, idx, bid, bubble in bubbles:
                btype = bubble.get("type")
                btext = str(bubble.get("text") or "").strip()
                if not btext:
                    btext = str(bubble.get("rawText") or "").strip()
                if not btext and bubble.get("richText"):
                    btext = _extract_lexical_text(bubble.get("richText"))
                tfd = bubble.get("toolFormerData")
                tname = str(tfd.get("name") or "") if isinstance(tfd, dict) else ""

                if btype == 1:
                    qtxt = _clean_user_prompt(btext)
                    if qtxt:
                        flush_cursor()
                        cur_turn = {
                            "turn_ref": f"cursor:{cid}:{bid}",
                            "project_name": project_name or title[:60],
                            "query": qtxt,
                            "answer": "",
                            "tools": [],
                            "ts": bts,
                        }
                elif btype == 2 and cur_turn is not None:
                    if btext:
                        cur_turn["answer"] = (cur_turn["answer"] + "\n" + btext).strip()
                    if tname and tname not in cur_turn["tools"]:
                        cur_turn["tools"].append(tname)
                    cur_turn["ts"] = bts
            flush_cursor()
    except Exception:
        pass
    finally:
        conn.close()
    turns.sort(key=lambda t: (float(t.get("ts") or 0.0), str(t.get("turn_ref") or "")))
    return turns[-max_turns:]


def _parse_opencode_db(db_path: Path, max_turns: int = 40) -> list[dict[str, Any]]:
    """Read-only OpenCode SQLite extractor."""
    turns: list[dict[str, Any]] = []
    if not db_path.is_file():
        return turns
    try:
        fallback_ts, _ = _file_change_signature(db_path)
    except OSError:
        return turns
    uri = _sqlite_ro_uri(db_path)
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
    except Exception:
        return turns
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        if "message" not in tables:
            return turns

        session_projects: dict[str, str] = {}
        if "session" in tables:
            try:
                scols = {r[1] for r in conn.execute("PRAGMA table_info(session)").fetchall()}
                dir_col = "directory" if "directory" in scols else ("cwd" if "cwd" in scols else "")
                if dir_col:
                    for sid_val, dir_val in conn.execute(f"SELECT id, {dir_col} FROM session").fetchall():
                        proj = _project_from_path(str(dir_val or ""))
                        if proj:
                            session_projects[str(sid_val)] = proj
            except Exception:
                pass

        rows = conn.execute(
            "SELECT id, session_id, data, time_created FROM message ORDER BY time_created DESC LIMIT 160"
        ).fetchall()
        rows = list(reversed(rows))

        part_texts: dict[str, list[str]] = {}
        if "part" in tables and rows:
            try:
                mids = [str(r[0]) for r in rows]
                placeholders = ",".join("?" for _ in mids)
                prows = conn.execute(
                    f"SELECT message_id, data FROM part WHERE message_id IN ({placeholders}) ORDER BY rowid ASC",
                    mids,
                ).fetchall()
                for mid_val, raw_pdata in prows:
                    pobj = _loads_json_obj(raw_pdata)
                    if not pobj:
                        continue
                    ptype = str(pobj.get("type") or "")
                    if ptype in ("text", "input_text", "output_text", ""):
                        ptxt = _extract_content_text(pobj.get("text") or pobj.get("content"))
                        if ptxt:
                            part_texts.setdefault(str(mid_val), []).append(ptxt)
            except Exception:
                pass

        by_session: dict[str, list[dict[str, Any]]] = {}
        for mid, sid, raw_data, t_created in rows:
            obj = _loads_json_obj(raw_data) or {}
            txt = _extract_content_text(obj.get("content") or obj.get("text") or obj.get("summary"))
            if not txt and str(mid) in part_texts:
                txt = "\n".join(part_texts[str(mid)]).strip()
            by_session.setdefault(str(sid), []).append(
                {
                    "id": str(mid),
                    "role": str(obj.get("role") or ""),
                    "text": txt,
                    "ts": _parse_iso_ts(t_created, fallback_ts),
                }
            )
        for sid, msgs in by_session.items():
            proj_name = session_projects.get(sid) or "OpenCode"
            cur_turn: dict[str, Any] | None = None

            def flush_oc() -> None:
                nonlocal cur_turn
                if cur_turn and cur_turn["query"] and cur_turn["answer"]:
                    turns.append(cur_turn)
                cur_turn = None

            for m in msgs:
                if m["role"] == "user" and m["text"]:
                    clean = _clean_user_prompt(m["text"])
                    if clean:
                        flush_oc()
                        cur_turn = {
                            "turn_ref": f"opencode:{sid}:{m['id']}",
                            "project_name": proj_name,
                            "query": clean,
                            "answer": "",
                            "tools": [],
                            "ts": m["ts"],
                        }
                elif m["role"] == "assistant" and cur_turn is not None and m["text"]:
                    cur_turn["answer"] = (cur_turn["answer"] + "\n" + m["text"]).strip()
                    cur_turn["ts"] = m["ts"]
            flush_oc()
    except Exception:
        pass
    finally:
        conn.close()
    turns.sort(key=lambda t: (float(t.get("ts") or 0.0), str(t.get("turn_ref") or "")))
    return turns[-max_turns:]


def _ingest_markdown_note(store: MemoryStore, path: Path) -> int:
    """Ingest a local Markdown note (Obsidian/personal wiki open alternative) into L1/L3 memory."""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return 0
    if len(raw) < 20:
        return 0
    st = path.stat()
    title = path.stem
    for ln in raw.splitlines()[:6]:
        if ln.startswith("# "):
            title = ln[2:].strip()[:120]
            break
    project = _project_from_path(str(path.parent))
    snippet = redact_secrets(raw[:2200])
    summary = re.sub(r"\s+", " ", snippet)[:240]
    _, created = store.upsert_memory(
        layer="L1",
        kind="note",
        source="markdown_notes",
        project_name=project,
        title=title,
        content=snippet,
        summary=summary,
        tags=["笔记", project] if project else ["笔记"],
        metadata={"file_path": str(path)},
        importance=0.62,
        source_ref=f"md:{path.resolve()}",
        date_key=date_key_from_ts(st.st_mtime),
        created_at=st.st_mtime,
    )
    return 1 if created else 0


def _ingest_turns(store: MemoryStore, source_id: str, turns: list[dict[str, Any]]) -> int:
    from backend.memory.pipelines import classify_user_memory

    created_count = 0
    for turn in turns:
        q = redact_secrets(str(turn.get("query") or "")).strip()
        a = redact_secrets(str(turn.get("answer") or "")).strip()
        if not q or not a:
            continue
        if len(q) < 4 and len(a) < 12:
            continue

        ts = float(turn.get("ts") or time.time())
        project = str(turn.get("project_name") or "").strip()
        if "claw" in project.lower():
            continue
        tools = list(dict.fromkeys(str(t) for t in (turn.get("tools") or []) if t))[:8]
        title = f"[{source_id}] {q.splitlines()[0][:64]}"
        summary = f"需求：{q[:120]} → 进展：{a[:160]}"
        body = f"用户请求：\n{q[:1200]}\n\n助手回复与结果：\n{a[:1800]}"
        if tools:
            body += f"\n\n调用工具：{', '.join(tools)}"

        tags = [source_id]
        if project:
            tags.append(project)
        tags.extend(tools[:3])

        mem, created = store.upsert_memory(
            layer="L1",
            kind="trace",
            source=source_id,
            project_name=project,
            title=title,
            content=body,
            summary=summary,
            tags=tags,
            metadata={"tools": tools, "turn_ref": turn.get("turn_ref", "")},
            importance=0.58 if tools else 0.50,
            evidence_quote=q[:240],
            source_ref=str(turn.get("turn_ref") or ""),
            date_key=date_key_from_ts(ts),
            created_at=ts,
        )
        if created:
            created_count += 1

        # Rule-based UserMemory extraction (ported from Memmy user-memory.js)
        um_types = classify_user_memory(q)
        if um_types:
            um_kind = "user_preference" if "User Preference" in um_types else "user_fact"
            um_mem, um_created = store.upsert_memory(
                layer="UserMemory",
                kind=um_kind,
                source=source_id,
                project_name=project,
                title=f"用户{'偏好' if um_kind == 'user_preference' else '事实'}：{q[:50]}",
                content=q[:600],
                summary=q[:200],
                tags=um_types + [source_id],
                metadata={"from_trace_id": mem["id"], "memory_types": um_types},
                importance=0.82,
                evidence_quote=q[:300],
                source_ref=f"um:{turn.get('turn_ref', '')}",
                date_key=date_key_from_ts(ts),
                created_at=ts,
            )
            if um_created:
                store.add_relation(um_mem["id"], mem["id"], "derived_from")
                created_count += 1
    return created_count


def scan_enabled_sources(
    repo: Repository,
    store: MemoryStore,
    source_ids: list[str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Incrementally scan enabled local non-Claw sources and persist new turns/notes as memories."""
    mem_cfg = repo.get_setting("memory", {}) or {}
    enabled = source_ids if source_ids is not None else list(mem_cfg.get("enabled_sources") or [])
    # Safety guard: OpenClaw is explicitly excluded even if passed manually
    enabled = [s for s in enabled if s and "claw" not in s.lower()]
    paths = _resolve_source_paths(repo)

    summary_by_source: dict[str, dict[str, Any]] = {}
    total_new = 0
    total_files_scanned = 0

    for sid in enabled:
        root = paths.get(sid)
        if not root or not str(root) or not root.exists():
            summary_by_source[sid] = {"detected": False, "files_scanned": 0, "new_memories": 0}
            continue

        if sid == "cursor":
            files = []
            g_db = root / "globalStorage" / "state.vscdb"
            if g_db.is_file():
                files.append(g_db)
            files.extend(_collect_recent_files(root / "workspaceStorage", (".vscdb",), max_files=12, lookback_days=45))
        elif sid == "opencode":
            files = [root] if root.is_file() else []
        elif sid == "markdown_notes":
            files = _collect_recent_files(root, (".md", ".markdown"), max_files=60, lookback_days=365)
        elif sid == "deepseek_harness":
            files = _collect_recent_files(root, (".jsonl", ".zstd"), max_files=35, lookback_days=30)
        else:
            files = _collect_recent_files(root, (".jsonl",), max_files=30, lookback_days=30)

        src_new = 0
        src_scanned = 0
        for fp in files:
            if _is_claw_path(fp):
                continue
            try:
                eff_mtime, eff_size = _file_change_signature(fp)
            except OSError:
                continue
            fp_str = str(fp.resolve())
            cp = store.get_checkpoint(sid, fp_str)
            if not force and cp and abs(float(cp["mtime"]) - eff_mtime) < 0.01 and int(cp["file_size"]) == eff_size:
                continue

            src_scanned += 1
            if sid == "deepseek_harness":
                added = _ingest_turns(store, sid, _parse_dsh_file(fp))
            elif sid == "claude_code":
                added = _ingest_turns(store, sid, _parse_claude_code_file(fp))
            elif sid == "codex":
                added = _ingest_turns(store, sid, _parse_codex_file(fp))
            elif sid == "workbuddy":
                added = _ingest_turns(store, sid, _parse_workbuddy_file(fp))
            elif sid == "cursor":
                added = _ingest_turns(store, sid, _parse_cursor_vscdb(fp))
            elif sid == "opencode":
                added = _ingest_turns(store, sid, _parse_opencode_db(fp))
            elif sid == "markdown_notes":
                added = _ingest_markdown_note(store, fp)
            else:
                added = 0

            prev_ingested = int(cp["items_ingested"]) if cp else 0
            store.upsert_checkpoint(sid, fp_str, eff_mtime, eff_size, eff_size, prev_ingested + added)
            src_new += added

        total_new += src_new
        total_files_scanned += src_scanned
        summary_by_source[sid] = {
            "detected": True,
            "files_scanned": src_scanned,
            "new_memories": src_new,
        }

    return {
        "ok": True,
        "total_files_scanned": total_files_scanned,
        "total_new_memories": total_new,
        "sources": summary_by_source,
        "scanned_at": time.time(),
    }
