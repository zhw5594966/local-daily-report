"""Dual-core Code Knowledge Graph engine powered by local `codebase-memory-mcp` CLI.

Provides structural code intelligence (AST + Hybrid LSP + SQLite graph + bundled embeddings + ADR)
fused into `backend/memory` without running `codebase-memory-mcp install` (zero OpenClaw/Hook
pollution) and with `persistence: false` strictly enforced so business repositories are never
polluted with `.codebase-memory/graph.db.zst`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from backend.config import default_data_dir

logger = logging.getLogger(__name__)

STANDARD_ADR_SECTIONS = ("PURPOSE", "STACK", "ARCHITECTURE", "PATTERNS", "TRADEOFFS")

_CODE_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_./:-]{1,64}")
_ADR_HEADING_RE = re.compile(r"(?m)^##\s+([^\r\n]+?)\s*$")
_BUILTINS_PREFIXES = ("builtins.", "std.", "typing.")


def _norm_path_key(raw: str) -> str:
    if not raw:
        return ""
    try:
        p = Path(raw).expanduser().resolve()
        s = str(p)
    except Exception:
        s = raw
    return s.replace("\\", "/").rstrip("/").lower()


def _display_name_from_root(root_path: str, fallback: str = "") -> str:
    if root_path:
        cleaned = root_path.replace("\\", "/").rstrip("/")
        base = cleaned.rsplit("/", 1)[-1] if "/" in cleaned else cleaned
        if base:
            return base
    return fallback


def _short_symbol_from_qn(qn: str) -> str:
    if not qn:
        return ""
    if qn.startswith("__route__"):
        parts = qn.split("__", 3)
        return parts[-1] if len(parts) >= 4 else qn
    parts = [p for p in qn.split(".") if p]
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return qn


def parse_adr_sections(content: str) -> dict[str, str]:
    """Parse `## HEADING` markdown sections from a codebase-memory-mcp ADR document."""
    text = (content or "").replace("\r\n", "\n")
    matches = list(_ADR_HEADING_RE.finditer(text))
    if not matches:
        return {}
    sections: dict[str, str] = {}
    for idx, m in enumerate(matches):
        heading = m.group(1).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if heading:
            sections[heading] = body
    return sections


def _table_to_dicts(table: Any) -> list[dict[str, Any]]:
    """Convert CBM compact `{cols: [...], rows: [[...], ...]}` structure into dicts."""
    if not isinstance(table, dict):
        return []
    cols = table.get("cols")
    rows = table.get("rows")
    if not isinstance(cols, list) or not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, list):
            out.append({str(cols[i]): row[i] for i in range(min(len(cols), len(row)))})
    return out


def resolve_cbm_binary(repo=None, explicit_path: str = "") -> str:
    """Locate the local `codebase-memory-mcp` executable without touching global agent installs."""
    candidates: list[str] = []
    if explicit_path:
        candidates.append(explicit_path)
    if os.environ.get("CBM_BINARY_PATH"):
        candidates.append(os.environ["CBM_BINARY_PATH"])
    if repo is not None:
        mem_cfg = repo.get_setting("memory", {}) or {}
        cg_cfg = mem_cfg.get("code_graph") if isinstance(mem_cfg.get("code_graph"), dict) else {}
        if cg_cfg.get("binary_path"):
            candidates.append(str(cg_cfg["binary_path"]))

    home = Path.home()
    exe_name = "codebase-memory-mcp.exe" if os.name == "nt" else "codebase-memory-mcp"
    candidates.extend([
        str(home / ".local" / "bin" / exe_name),
        str(default_data_dir() / "bin" / exe_name),
    ])

    for cand in candidates:
        if not cand:
            continue
        p = Path(cand).expanduser()
        if p.is_file():
            return str(p)

    found = shutil.which("codebase-memory-mcp")
    return found or ""


class CodeGraphEngine:
    """Thin, safe wrapper around `codebase-memory-mcp cli` for dual-core memory fusion."""

    def __init__(
        self,
        repo=None,
        *,
        binary_path: str = "",
        cache_dir: str = "",
        timeout_sec: float = 15.0,
    ):
        self.repo = repo
        self._explicit_binary = binary_path
        self._explicit_cache_dir = cache_dir
        self.timeout_sec = timeout_sec
        self._projects_cache: list[dict[str, Any]] | None = None
        self._projects_cache_at: float = 0.0
        self._version_cache: str | None = None

    def _get_cfg(self) -> dict[str, Any]:
        if self.repo is None:
            return {}
        mem_cfg = self.repo.get_setting("memory", {}) or {}
        cg = mem_cfg.get("code_graph")
        return cg if isinstance(cg, dict) else {}

    def is_enabled(self) -> bool:
        cfg = self._get_cfg()
        return bool(cfg.get("enabled", True))

    def get_binary_path(self) -> str:
        return resolve_cbm_binary(self.repo, explicit_path=self._explicit_binary)

    def get_cache_dir(self) -> str:
        if self._explicit_cache_dir:
            return self._explicit_cache_dir
        if os.environ.get("CBM_CACHE_DIR"):
            return os.environ["CBM_CACHE_DIR"]
        cfg = self._get_cfg()
        if cfg.get("cache_dir"):
            return str(cfg["cache_dir"])
        return str(Path.home() / ".cache" / "codebase-memory-mcp")

    def is_available(self) -> bool:
        return self.is_enabled() and bool(self.get_binary_path())

    def _build_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        cache_dir = self._explicit_cache_dir or str(self._get_cfg().get("cache_dir") or "").strip()
        if cache_dir:
            env["CBM_CACHE_DIR"] = cache_dir
        return env

    def _run_subprocess(self, args: list[str], stdin_text: str = "", timeout: float | None = None) -> tuple[int, str, str]:
        binary = self.get_binary_path()
        if not binary:
            return 127, "", "codebase-memory-mcp binary not found"
        kwargs: dict[str, Any] = {
            "input": stdin_text.encode("utf-8") if stdin_text else None,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "env": self._build_env(),
            "timeout": timeout or self.timeout_sec,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            proc = subprocess.run([binary, *args], **kwargs)
            return (
                proc.returncode,
                proc.stdout.decode("utf-8", errors="replace"),
                proc.stderr.decode("utf-8", errors="replace"),
            )
        except subprocess.TimeoutExpired:
            return 124, "", f"codebase-memory-mcp timed out after {timeout or self.timeout_sec}s"
        except Exception as exc:
            return 1, "", str(exc)

    def _run_cli(
        self,
        tool_name: str,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
        cli_args: list[str] | None = None,
    ) -> dict[str, Any]:
        if not self.is_enabled():
            return {"ok": False, "error": "code_graph disabled in settings"}
        binary = self.get_binary_path()
        if not binary:
            return {"ok": False, "error": "codebase-memory-mcp binary not installed"}

        args = ["cli", "--quiet", tool_name]
        if cli_args:
            args.extend(cli_args)
            stdin_text = ""
        else:
            stdin_text = json.dumps(payload or {}, ensure_ascii=False)

        rc, stdout, stderr = self._run_subprocess(
            args,
            stdin_text=stdin_text,
            timeout=timeout,
        )
        raw = stdout.strip()
        if not raw:
            return {"ok": False, "error": stderr.strip() or f"exit code {rc}", "rc": rc}

        # Extract JSON object from stdout cleanly
        parsed: Any = None
        try:
            parsed = json.loads(raw)
        except Exception:
            idx = raw.find("{")
            if idx >= 0:
                try:
                    parsed = json.loads(raw[idx:])
                except Exception:
                    parsed = None
        if isinstance(parsed, dict):
            if rc != 0 or parsed.get("error"):
                return {
                    "ok": False,
                    "error": str(parsed.get("error") or stderr.strip() or f"exit code {rc}"),
                    "data": parsed,
                    "rc": rc,
                }
            return {"ok": True, "data": parsed}
        return {"ok": rc == 0, "text": raw, "error": "" if rc == 0 else (stderr.strip() or raw), "rc": rc}

    def get_version(self) -> str:
        if self._version_cache is not None:
            return self._version_cache
        binary = self.get_binary_path()
        if not binary:
            return ""
        rc, stdout, _ = self._run_subprocess(["--version"], timeout=5.0)
        if rc == 0 and stdout.strip():
            self._version_cache = stdout.strip().splitlines()[0].strip()
            return self._version_cache
        return ""

    def list_projects(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        now = time.time()
        if not force_refresh and self._projects_cache is not None and (now - self._projects_cache_at) < 15.0:
            return list(self._projects_cache)
        if not self.is_available():
            return []
        res = self._run_cli(
            "list_projects",
            timeout=10.0,
            cli_args=["--format", "json", "--detail", "stats"],
        )
        if not res.get("ok"):
            return []
        data = res.get("data") or {}
        projects: list[dict[str, Any]] = []
        for p in data.get("projects") or []:
            if not isinstance(p, dict):
                continue
            root_path = str(p.get("root_path") or "")
            cbm_name = str(p.get("name") or "")
            projects.append({
                "cbm_project": cbm_name,
                "display_name": _display_name_from_root(root_path, cbm_name),
                "root_path": root_path,
                "nodes": int(p.get("nodes") or 0),
                "edges": int(p.get("edges") or 0),
                "size_bytes": int(p.get("size_bytes") or 0),
            })
        self._projects_cache = projects
        self._projects_cache_at = now
        return list(projects)

    def get_status(self, *, force_refresh: bool = False) -> dict[str, Any]:
        binary = self.get_binary_path()
        enabled = self.is_enabled()
        available = bool(binary and enabled)
        projects = self.list_projects(force_refresh=force_refresh) if available else []
        cfg = self._get_cfg()
        return {
            "enabled": enabled,
            "available": available,
            "binary_path": binary,
            "version": self.get_version() if binary else "",
            "cache_dir": self.get_cache_dir(),
            "persistence": False,
            "global_install_used": False,
            "project_roots": cfg.get("project_roots") if isinstance(cfg.get("project_roots"), dict) else {},
            "indexed_projects": projects,
            "indexed_count": len(projects),
        }

    def resolve_project(
        self,
        *,
        project_name: str = "",
        cwd: str = "",
        force_refresh: bool = False,
    ) -> dict[str, Any] | None:
        """Resolve a human project_name or cwd to an indexed codebase-memory-mcp project entry."""
        projects = self.list_projects(force_refresh=force_refresh)
        if not projects:
            return None

        # 1. Exact or prefix cwd match (longest root wins)
        if cwd:
            norm_cwd = _norm_path_key(cwd)
            best_prefix: tuple[int, dict[str, Any]] | None = None
            for p in projects:
                norm_root = _norm_path_key(p["root_path"])
                if not norm_root:
                    continue
                if norm_cwd == norm_root:
                    return p
                if norm_cwd.startswith(norm_root + "/") or norm_root.startswith(norm_cwd + "/"):
                    score = len(norm_root)
                    if best_prefix is None or score > best_prefix[0]:
                        best_prefix = (score, p)
            if best_prefix is not None:
                return best_prefix[1]

        # 2. Match via project_name (exact cbm_project, exact display_name, or registered root)
        pname = (project_name or "").strip()
        if pname:
            plower = pname.lower()
            cfg_roots = self._get_cfg().get("project_roots") or {}
            if isinstance(cfg_roots, dict):
                mapped_root = cfg_roots.get(pname) or next(
                    (v for k, v in cfg_roots.items() if str(k).lower() == plower), ""
                )
                if mapped_root:
                    norm_mapped = _norm_path_key(str(mapped_root))
                    for p in projects:
                        if _norm_path_key(p["root_path"]) == norm_mapped:
                            return p

            for p in projects:
                if p["cbm_project"].lower() == plower or p["display_name"].lower() == plower:
                    return p
            # Fallback: path segment match (e.g. "SSV_AI_NPC_Demo" vs "E:/UGit/SSV_AI_NPC_Demo/SSV")
            for p in projects:
                segs = [s.lower() for s in p["root_path"].replace("\\", "/").split("/") if s]
                if plower in segs:
                    return p

        return None

    def _remember_project_root(self, project_name: str, repo_path: str) -> None:
        if self.repo is None or not project_name or not repo_path:
            return
        try:
            mem_cfg = self.repo.get_setting("memory", {}) or {}
            cg_cfg = dict(mem_cfg.get("code_graph") or {})
            roots = dict(cg_cfg.get("project_roots") or {})
            roots[project_name] = str(Path(repo_path).expanduser().resolve())
            cg_cfg["project_roots"] = roots
            cg_cfg["persistence"] = False
            self.repo.update_settings({"memory": {"code_graph": cg_cfg}})
        except Exception as exc:
            logger.debug("Failed to persist project_roots mapping: %s", exc)

    def index_repository(
        self,
        repo_path: str,
        *,
        mode: str = "",
        project_name: str = "",
        timeout_sec: float = 180.0,
    ) -> dict[str, Any]:
        """Index a repository into the local CBM cache with `persistence: false` strictly enforced."""
        if not self.is_available():
            return {"ok": False, "error": "本机未启用或未检测到 codebase-memory-mcp 二进制"}

        target = Path(repo_path).expanduser().resolve()
        if not target.is_dir():
            return {"ok": False, "error": f"代码目录不存在：{target}"}

        cfg = self._get_cfg()
        idx_mode = (mode or str(cfg.get("default_mode") or "moderate")).strip().lower()
        if idx_mode not in ("full", "moderate", "fast"):
            idx_mode = "moderate"

        # Guardrail: ALWAYS enforce persistence=False so .codebase-memory/graph.db.zst is never written into business repos.
        payload: dict[str, Any] = {
            "repo_path": str(target),
            "mode": idx_mode,
            "persistence": False,
        }
        res = self._run_cli("index_repository", payload, timeout=timeout_sec)
        self._projects_cache = None
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error", "索引失败"), "repo_path": str(target)}

        data = res.get("data") or {}
        display_name = (project_name or "").strip() or target.name
        self._remember_project_root(display_name, str(target))
        return {
            "ok": True,
            "project_name": display_name,
            "cbm_project": str(data.get("project") or ""),
            "repo_path": str(target),
            "mode": idx_mode,
            "persistence": False,
            "artifact_present": bool(data.get("artifact_present", False)),
            "nodes": int(data.get("nodes") or 0),
            "edges": int(data.get("edges") or 0),
            "adr_present": bool(data.get("adr_present", False)),
            "status": str(data.get("status") or "indexed"),
        }

    def search_graph(
        self,
        query: str,
        *,
        project_name: str = "",
        cwd: str = "",
        label: str = "",
        name_pattern: str = "",
        limit: int = 6,
        use_semantic: bool = True,
    ) -> dict[str, Any]:
        """Search code symbols/routes/files across one resolved project or top indexed projects."""
        q = (query or "").strip()
        max_out = max(1, min(20, int(limit)))
        if not self.is_available():
            return {"ok": False, "available": False, "items": [], "projects_searched": []}

        targets: list[dict[str, Any]] = []
        if project_name or cwd:
            matched = self.resolve_project(project_name=project_name, cwd=cwd)
            if matched:
                targets = [matched]
        else:
            targets = self.list_projects()[:3]

        if not targets:
            return {"ok": True, "available": True, "items": [], "projects_searched": []}

        code_tokens = _CODE_TOKEN_RE.findall(q)
        hits: list[dict[str, Any]] = []
        seen_qns: set[tuple[str, str]] = set()
        searched_names: list[str] = []

        per_proj_limit = max(3, max_out)

        def _append_rows(proj_entry: dict[str, Any], rows: list[dict[str, Any]], mode_name: str) -> None:
            for row in rows:
                qn = str(row.get("qn") or row.get("qualified_name") or "").strip()
                if not qn:
                    continue
                key = (proj_entry["cbm_project"], qn)
                if key in seen_qns:
                    continue
                seen_qns.add(key)
                raw_score = row.get("rank") if "rank" in row else row.get("score", 0.0)
                try:
                    score_val = abs(float(raw_score))
                except Exception:
                    score_val = 0.0
                hits.append({
                    "qn": qn,
                    "symbol": _short_symbol_from_qn(qn),
                    "label": str(row.get("label") or ""),
                    "file": str(row.get("file") or row.get("file_path") or ""),
                    "lines": str(row.get("lines") or ""),
                    "score": round(score_val, 4),
                    "search_mode": mode_name,
                    "project_name": proj_entry["display_name"],
                    "cbm_project": proj_entry["cbm_project"],
                    "root_path": proj_entry["root_path"],
                })

        for proj_entry in targets:
            cbm_proj = proj_entry["cbm_project"]
            searched_names.append(proj_entry["display_name"])

            # Pass 1: BM25 / structural search
            payload: dict[str, Any] = {
                "project": cbm_proj,
                "limit": per_proj_limit,
                "format": "json",
            }
            if label:
                payload["label"] = label
            if name_pattern:
                payload["name_pattern"] = name_pattern
            elif q:
                # Prefer code tokens for BM25 when mixed CJK + English query is given
                bm25_q = " ".join(code_tokens[:6]) if code_tokens else q
                payload["query"] = bm25_q

            res = self._run_cli("search_graph", payload, timeout=10.0)
            if res.get("ok"):
                data = res.get("data") or {}
                rows = _table_to_dicts(data)
                _append_rows(proj_entry, rows, str(data.get("search_mode") or "bm25"))

            # Pass 2: Pattern match for specific code identifiers if Pass 1 had few hits
            if len(hits) < max_out and code_tokens and not name_pattern:
                pat = "|".join(re.escape(t) for t in code_tokens[:4] if len(t) >= 3)
                if pat:
                    p_res = self._run_cli(
                        "search_graph",
                        {
                            "project": cbm_proj,
                            "name_pattern": f".*({pat}).*",
                            "limit": per_proj_limit,
                            "format": "json",
                            **({"label": label} if label else {}),
                        },
                        timeout=10.0,
                    )
                    if p_res.get("ok"):
                        _append_rows(proj_entry, _table_to_dicts(p_res.get("data")), "pattern")

            # Pass 3: Semantic embedding recall when lexical/pattern recall is sparse
            if use_semantic and q and len(hits) < max_out and not name_pattern:
                sem_res = self._run_cli(
                    "search_graph",
                    {
                        "project": cbm_proj,
                        "semantic_query": [q],
                        "semantic_limit": min(6, max_out),
                        "limit": 0,
                        "format": "json",
                        **({"label": label} if label else {}),
                    },
                    timeout=12.0,
                )
                if sem_res.get("ok"):
                    sem_table = (sem_res.get("data") or {}).get("semantic")
                    _append_rows(proj_entry, _table_to_dicts(sem_table), "semantic")

        return {
            "ok": True,
            "available": True,
            "items": hits[:max_out],
            "count": min(len(hits), max_out),
            "projects_searched": searched_names,
        }

    def get_architecture(self, *, project_name: str = "", cwd: str = "") -> dict[str, Any]:
        """Fetch live codebase architecture summary (languages, packages, hotspots, routes, entries)."""
        if not self.is_available():
            return {"ok": False, "available": False}
        proj = self.resolve_project(project_name=project_name, cwd=cwd)
        if not proj:
            return {"ok": False, "available": True, "indexed": False}

        res = self._run_cli(
            "get_architecture",
            {
                "project": proj["cbm_project"],
                "aspects": ["languages", "packages", "entry_points", "hotspots", "routes"],
                "format": "json",
            },
            timeout=12.0,
        )
        if not res.get("ok"):
            return {"ok": False, "available": True, "indexed": True, "error": res.get("error", "")}

        data = res.get("data") or {}
        languages = _table_to_dicts(data.get("languages"))[:8]
        packages = _table_to_dicts(data.get("packages"))[:12]
        entry_points = _table_to_dicts(data.get("entry_points"))[:12]
        routes = [r for r in _table_to_dicts(data.get("routes")) if r.get("path")][:20]
        raw_hotspots = _table_to_dicts(data.get("hotspots"))
        hotspots = [
            {
                "qn": str(h.get("qn") or ""),
                "symbol": _short_symbol_from_qn(str(h.get("qn") or "")),
                "fan_in": int(h.get("fan_in") or 0),
            }
            for h in raw_hotspots
            if not str(h.get("qn") or "").startswith(_BUILTINS_PREFIXES)
        ][:10]

        return {
            "ok": True,
            "available": True,
            "indexed": True,
            "project_name": proj["display_name"],
            "cbm_project": proj["cbm_project"],
            "root_path": proj["root_path"],
            "total_nodes": int(data.get("total_nodes") or proj["nodes"]),
            "total_edges": int(data.get("total_edges") or proj["edges"]),
            "languages": languages,
            "packages": packages,
            "entry_points": [
                {"symbol": _short_symbol_from_qn(str(e.get("qn") or "")), "file": str(e.get("file") or "")}
                for e in entry_points
            ],
            "hotspots": hotspots,
            "routes": routes,
        }

    def trace_path(
        self,
        function_name: str,
        *,
        project_name: str = "",
        cwd: str = "",
        direction: str = "both",
        depth: int = 3,
        mode: str = "calls",
        include_tests: bool = False,
    ) -> dict[str, Any]:
        """Trace inbound/outbound call chains or data flow for a symbol via CBM `trace_path`."""
        fn = (function_name or "").strip()
        if not fn:
            return {"ok": False, "error": "function_name 不能为空"}
        if not self.is_available():
            return {"ok": False, "error": "本机未启用或未检测到 codebase-memory-mcp"}
        proj = self.resolve_project(project_name=project_name, cwd=cwd)
        if not proj:
            return {"ok": False, "error": f"项目「{project_name or cwd}」尚未建立代码图谱索引，请先调用 memory_index_codebase"}

        dir_val = direction if direction in ("inbound", "outbound", "both") else "both"
        mode_val = mode if mode in ("calls", "data_flow", "cross_service", "topology", "deploy", "run") else "calls"
        depth_val = max(1, min(10, int(depth)))
        res = self._run_cli(
            "trace_path",
            {
                "project": proj["cbm_project"],
                "function_name": fn,
                "direction": dir_val,
                "depth": depth_val,
                "mode": mode_val,
                "include_tests": bool(include_tests),
                "format": "json",
            },
            timeout=15.0,
        )
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error", "trace_path 失败")}
        return {
            "ok": True,
            "project_name": proj["display_name"],
            "cbm_project": proj["cbm_project"],
            "function_name": fn,
            "direction": dir_val,
            "depth": depth_val,
            "mode": mode_val,
            "trace": res.get("data") or {},
        }

    def get_adr(self, *, project_name: str = "", cwd: str = "") -> dict[str, Any]:
        """Read the project's persisted Architecture Decision Record from CBM."""
        if not self.is_available():
            return {"ok": False, "available": False, "exists": False, "content": "", "sections": {}}
        proj = self.resolve_project(project_name=project_name, cwd=cwd)
        if not proj:
            return {"ok": False, "available": True, "indexed": False, "exists": False, "content": "", "sections": {}}

        res = self._run_cli(
            "manage_adr",
            {"project": proj["cbm_project"], "mode": "get", "format": "json"},
            timeout=10.0,
        )
        if not res.get("ok"):
            return {
                "ok": False,
                "available": True,
                "indexed": True,
                "exists": False,
                "error": res.get("error", ""),
                "content": "",
                "sections": {},
            }
        data = res.get("data") or {}
        content = str(data.get("content") or "").strip()
        return {
            "ok": True,
            "available": True,
            "indexed": True,
            "exists": bool(content),
            "project_name": proj["display_name"],
            "cbm_project": proj["cbm_project"],
            "root_path": proj["root_path"],
            "content": content,
            "sections": parse_adr_sections(content),
        }

    def set_adr_sections(
        self,
        section_updates: dict[str, str],
        *,
        project_name: str = "",
        cwd: str = "",
    ) -> dict[str, Any]:
        """Idempotently update named ADR sections via `manage_adr(mode='set_sections')`."""
        clean_updates = {
            str(k).strip(): str(v).strip()
            for k, v in (section_updates or {}).items()
            if str(k).strip() and str(v).strip()
        }
        if not clean_updates:
            return {"ok": False, "error": "section_updates 不能为空"}
        if not self.is_available():
            return {"ok": False, "error": "本机未启用或未检测到 codebase-memory-mcp"}
        proj = self.resolve_project(project_name=project_name, cwd=cwd)
        if not proj:
            return {"ok": False, "error": f"项目「{project_name or cwd}」尚未建立代码图谱索引"}

        res = self._run_cli(
            "manage_adr",
            {
                "project": proj["cbm_project"],
                "mode": "set_sections",
                "section_updates": clean_updates,
                "format": "json",
            },
            timeout=12.0,
        )
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error", "manage_adr 写入失败")}
        data = res.get("data") or {}
        return {
            "ok": True,
            "project_name": proj["display_name"],
            "cbm_project": proj["cbm_project"],
            "sections_written": int(data.get("sections_written") or len(clean_updates)),
            "section_names": list(clean_updates.keys()),
            "status": str(data.get("status") or "sections_updated"),
        }

    def get_project_brief(self, *, project_name: str = "", cwd: str = "") -> dict[str, Any]:
        """Return combined live code graph architecture + ADR brief for `memory_get_project_context`."""
        if not self.is_available():
            return {"available": False, "indexed": False}
        proj = self.resolve_project(project_name=project_name, cwd=cwd)
        if not proj:
            return {"available": True, "indexed": False}

        arch = self.get_architecture(project_name=proj["display_name"], cwd=proj["root_path"])
        adr = self.get_adr(project_name=proj["display_name"], cwd=proj["root_path"])
        return {
            "available": True,
            "indexed": True,
            "project_name": proj["display_name"],
            "cbm_project": proj["cbm_project"],
            "root_path": proj["root_path"],
            "nodes": proj["nodes"],
            "edges": proj["edges"],
            "architecture": arch if arch.get("ok") else None,
            "adr": adr if adr.get("ok") else None,
        }


def build_adr_sections_from_context(
    project_name: str,
    ctx: dict[str, Any],
    arch: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Synthesize idempotent `PURPOSE / STACK / ARCHITECTURE / PATTERNS / TRADEOFFS` ADR sections
    by fusing live code-graph architecture facts with L3/L2/WorkMemory decision records.
    """
    sections: dict[str, str] = {}
    world_models = ctx.get("world_models") or []
    policies = ctx.get("policies") or []
    work_memories = ctx.get("work_memories") or []
    recent_traces = ctx.get("recent_traces") or []

    primary_wm = world_models[0] if world_models else None
    wm_meta = (primary_wm.get("metadata") or {}) if primary_wm else {}

    # 1. PURPOSE
    purpose_lines: list[str] = []
    if wm_meta.get("project_contract"):
        purpose_lines.append(str(wm_meta["project_contract"]).strip())
    elif primary_wm and primary_wm.get("summary"):
        purpose_lines.append(str(primary_wm["summary"]).strip())
    if wm_meta.get("domain_knowledge"):
        purpose_lines.append(f"领域上下文：{str(wm_meta['domain_knowledge']).strip()}")
    if not purpose_lines and recent_traces:
        purpose_lines.append(f"{project_name}（近期跨 AI 工作记忆共 {len(recent_traces)} 条轨迹）。")
    if purpose_lines:
        sections["PURPOSE"] = "\n".join(purpose_lines)[:1200]

    # 2. STACK (grounded in CBM live language counts + L3 contract)
    stack_lines: list[str] = []
    if arch and arch.get("ok"):
        langs = arch.get("languages") or []
        if langs:
            lang_desc = ", ".join(f"{l['language']} ({l['files']} files)" for l in langs[:6] if l.get("language"))
            if lang_desc:
                stack_lines.append(f"- 代码语言分布（代码图谱实测）：{lang_desc}")
        pkgs = arch.get("packages") or []
        if pkgs:
            pkg_desc = ", ".join(f"{p['name']} ({p['nodes']} nodes)" for p in pkgs[:8] if p.get("name"))
            if pkg_desc:
                stack_lines.append(f"- 核心包/模块：{pkg_desc}")
    if stack_lines:
        sections["STACK"] = "\n".join(stack_lines)[:1200]

    # 3. ARCHITECTURE (code hotspots + routes + entry points + L3 structure)
    arch_lines: list[str] = []
    if arch and arch.get("ok"):
        arch_lines.append(
            f"- 图谱规模：{arch.get('total_nodes', 0)} 个代码节点，{arch.get('total_edges', 0)} 条依赖/调用边。"
        )
        hotspots = arch.get("hotspots") or []
        if hotspots:
            hs_str = ", ".join(f"`{h['symbol']}` (fan_in={h['fan_in']})" for h in hotspots[:6])
            arch_lines.append(f"- 核心调用热点：{hs_str}")
        routes = arch.get("routes") or []
        if routes:
            rt_str = ", ".join(f"`{r['path']}`" for r in routes[:10] if r.get("path"))
            if rt_str:
                arch_lines.append(f"- 主要接口路由：{rt_str}")
        entries = arch.get("entry_points") or []
        if entries:
            ep_str = ", ".join(f"`{e['file']}`" for e in entries[:6] if e.get("file"))
            if ep_str:
                arch_lines.append(f"- 入口文件：{ep_str}")
    if arch_lines:
        sections["ARCHITECTURE"] = "\n".join(arch_lines)[:1600]

    # 4. PATTERNS (L2 policies & Skill workflows & L3 general_rules)
    pat_lines: list[str] = []
    if wm_meta.get("general_rules"):
        pat_lines.append(f"- 规范约定：{str(wm_meta['general_rules']).strip()}")
    for pol in policies[:5]:
        pat_lines.append(f"- **{pol['title']}**：{pol['summary'][:220]}")
    if pat_lines:
        sections["PATTERNS"] = "\n".join(pat_lines)[:1500]

    # 5. TRADEOFFS (Work Memories & recorded decision rationales)
    tr_lines: list[str] = []
    for wm in work_memories[:5]:
        tr_lines.append(f"- **{wm['title']}**：{wm['content'][:260]}")
    if tr_lines:
        sections["TRADEOFFS"] = "\n".join(tr_lines)[:1500]

    return sections
