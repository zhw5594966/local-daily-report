"""One-click Cross-Agent Memory Bridge Manager (MCP + Skill integration, zero OpenClaw/Memmy).

Enables Cursor, Claude Code, Codex, DeepSeek Harness, WorkBuddy, and OpenCode to both
query and write shared project memories directly against `daily_report.db`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from backend.config import DEFAULT_HOST, DEFAULT_PORT, default_db_path, project_root

MCP_SERVER_NAME = "local-project-memory"
SKILL_DIR_NAME = "local-project-memory"
TOML_START_MARKER = "# local-project-memory:start"
TOML_END_MARKER = "# local-project-memory:end"


def resolve_bridge_python(repo=None) -> str:
    """Resolve a reliable Python executable that can run `python -m backend.memory.mcp_server`."""
    candidates: list[str] = []
    if repo is not None:
        ocr_cfg = repo.get_setting("ocr", {}) or {}
        if ocr_cfg.get("python_exe"):
            candidates.append(str(ocr_cfg["python_exe"]))
    if sys.executable:
        candidates.append(sys.executable)
    candidates.extend([
        r"D:\indra-ocr-tool\runtime\python.exe",
        str(Path.home() / ".dsh" / "dsh-runtimes" / "dsh-primary-runtime" / "dependencies" / "python" / "python.exe"),
    ])
    for cand in candidates:
        p = Path(cand)
        if p.is_file() and p.name.lower() in ("python.exe", "python3.exe", "python"):
            return str(p)
    found = shutil.which("python") or shutil.which("python3")
    return found or sys.executable or "python"


def build_mcp_stdio_entry(python_exe: str | None = None, repo=None) -> dict[str, Any]:
    py = python_exe or resolve_bridge_python(repo)
    root = project_root()
    mcp_script = str(root / "backend" / "memory" / "mcp_server.py")
    db = str(default_db_path())
    return {
        "command": py,
        "args": [mcp_script],
        "env": {
            "PYTHONPATH": str(root),
            "DAILY_REPORT_DATA_DIR": str(Path(db).parent),
            "PYTHONUTF8": "1",
        },
    }


def build_mcp_http_url(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> str:
    return f"http://{host}:{port}/api/mcp"


def _render_skill_markdown(python_exe: str) -> str:
    root = project_root()
    cli_script = str(root / "backend" / "memory" / "cli.py")
    db_dir = str(default_db_path().parent)
    return f"""---
name: {SKILL_DIR_NAME}
description: 跨 AI 工具双核共享项目长期记忆与代码知识图谱入口。当用户询问某项目之前做过什么、为什么这样设计、踩过什么坑、谁调用了某函数、改某接口影响哪些文件，或需要把当前项目关键决策/ADR 沉淀给 Cursor/Claude Code/Codex/DSH/WorkBuddy 共享时，使用本技能检索或写入。
---

# 本地双核跨 AI 项目长期记忆（代码图谱 + 对话决策记忆合一 · 无 Memmy / 无 OpenClaw）

所有本机 AI 工具（Cursor / Claude Code / Codex / DeepSeek Harness / WorkBuddy / OpenCode）共用同一份本地 SQLite WAL 记忆库与本机 `codebase-memory-mcp` 代码图谱缓存（`persistence: false`，绝不污染业务仓库），即使日报软件桌面端未打开也可直接读写。

## 1. 获取当前项目双核完整上下文（L3 世界模型 + 实时代码架构热点 + ADR + L2 经验 + 近期进展）

```powershell
$env:DAILY_REPORT_DATA_DIR="{db_dir}"; $env:PYTHONUTF8="1"
& "{python_exe}" "{cli_script}" project --cwd (Get-Location).Path
```

## 2. 双核混合检索（跨 AI 对话决策 FTS5/TF-IDF/MMR + 代码图谱符号/路由）

```powershell
$env:DAILY_REPORT_DATA_DIR="{db_dir}"; $env:PYTHONUTF8="1"
& "{python_exe}" "{cli_script}" search "你的查询关键词或函数名" --cwd (Get-Location).Path --limit 8
```

## 3. 索引本地代码仓库到图谱缓存（强制 persistence=false，不写入业务仓库）

```powershell
$env:DAILY_REPORT_DATA_DIR="{db_dir}"; $env:PYTHONUTF8="1"
& "{python_exe}" "{cli_script}" index (Get-Location).Path --mode moderate
```

## 4. 追踪函数调用链 / 影响面，或读写并同步项目 ADR (L3 ⇄ ADR)

```powershell
$env:DAILY_REPORT_DATA_DIR="{db_dir}"; $env:PYTHONUTF8="1"
& "{python_exe}" "{cli_script}" trace "函数名" --cwd (Get-Location).Path --direction both --depth 3
& "{python_exe}" "{cli_script}" adr sync --cwd (Get-Location).Path
```

## 5. 立即同步其他 AI 工具对话 / 沉淀新决策经验

```powershell
$env:DAILY_REPORT_DATA_DIR="{db_dir}"; $env:PYTHONUTF8="1"
& "{python_exe}" "{cli_script}" sync
& "{python_exe}" "{cli_script}" add "具体项目决策或避坑经验" --layer L2 --project "项目名" --source "agent"
```

> 若本地日报软件正在运行，也可直接调用 HTTP 接口：`POST http://127.0.0.1:18765/api/memory/recall`、`POST http://127.0.0.1:18765/api/memory/ingest`、`POST http://127.0.0.1:18765/api/memory/code-graph/index` 或标准 MCP HTTP `POST http://127.0.0.1:18765/api/mcp`。
"""


def _read_json_safe(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _toml_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _build_codex_toml_block(entry: dict[str, Any]) -> str:
    cmd = _toml_escape(entry["command"])
    args_str = ", ".join(f'"{_toml_escape(a)}"' for a in entry["args"])
    lines = [
        TOML_START_MARKER,
        f"[mcp_servers.{MCP_SERVER_NAME}]",
        f'command = "{cmd}"',
        f"args = [{args_str}]",
        f"[mcp_servers.{MCP_SERVER_NAME}.env]",
    ]
    for k, v in entry.get("env", {}).items():
        lines.append(f'{k} = "{_toml_escape(str(v))}"')
    lines.append(TOML_END_MARKER)
    return "\n".join(lines) + "\n"


def _strip_codex_toml_block(raw: str) -> str:
    pattern = re.compile(
        rf"(?s)\r?\n?{re.escape(TOML_START_MARKER)}.*?{re.escape(TOML_END_MARKER)}\r?\n?"
    )
    return pattern.sub("\n", raw).rstrip() + "\n"


def _bridge_specs(home: Path | None = None) -> list[dict[str, Any]]:
    h = home or Path.home()
    xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (h / ".config"))
    return [
        {
            "id": "cursor",
            "name": "Cursor IDE",
            "mode": "mcp_json",
            "detect_path": h / ".cursor",
            "config_path": h / ".cursor" / "mcp.json",
            "description": "向 ~/.cursor/mcp.json 注入标准 MCP stdio 服务，Cursor 对话可直接检索与写入项目记忆",
        },
        {
            "id": "claude_code",
            "name": "Claude Code",
            "mode": "mcp_json",
            "detect_path": h / ".claude",
            "config_path": h / ".claude.json",
            "description": "向 ~/.claude.json 注入标准 MCP stdio 服务，Claude Code 可直接调用 8 个双核记忆与代码图谱工具",
        },
        {
            "id": "codex",
            "name": "Codex CLI / App",
            "mode": "codex_toml",
            "detect_path": h / ".codex",
            "config_path": h / ".codex" / "config.toml",
            "description": "向 ~/.codex/config.toml 注入独立标记块 [mcp_servers.local-project-memory]，可随时无痕断开",
        },
        {
            "id": "deepseek_harness",
            "name": "DeepSeek Harness (DSH)",
            "mode": "skill_md",
            "detect_path": h / ".dsh",
            "config_path": h / ".dsh" / "skills" / SKILL_DIR_NAME / "SKILL.md",
            "description": "向 ~/.dsh/skills 写入标准记忆 Skill，免修改 cordis 插件即可跨软件查询与写入项目记忆",
        },
        {
            "id": "workbuddy",
            "name": "WorkBuddy",
            "mode": "skill_md",
            "detect_path": h / ".workbuddy",
            "config_path": h / ".workbuddy" / "skills" / SKILL_DIR_NAME / "SKILL.md",
            "description": "向 ~/.workbuddy/skills 写入标准记忆 Skill，自动打通跨 AI 项目上下文检索",
        },
        {
            "id": "opencode",
            "name": "OpenCode",
            "mode": "opencode_json",
            "detect_path": xdg_cfg / "opencode",
            "config_path": xdg_cfg / "opencode" / "opencode.json",
            "description": "向 ~/.config/opencode/opencode.json 注册标准本地 MCP 记忆服务",
        },
    ]


def _is_connected(spec: dict[str, Any]) -> bool:
    mode = spec["mode"]
    cfg_path: Path = spec["config_path"]
    if not cfg_path.is_file():
        return False
    if mode == "mcp_json":
        data = _read_json_safe(cfg_path)
        return MCP_SERVER_NAME in (data.get("mcpServers") or {})
    if mode == "opencode_json":
        data = _read_json_safe(cfg_path)
        return MCP_SERVER_NAME in (data.get("mcp") or {})
    if mode == "codex_toml":
        try:
            raw = cfg_path.read_text(encoding="utf-8", errors="replace")
            return f"[mcp_servers.{MCP_SERVER_NAME}]" in raw
        except OSError:
            return False
    if mode == "skill_md":
        return cfg_path.is_file()
    return False


def list_agent_bridges(repo=None, home: Path | None = None) -> dict[str, Any]:
    """Return status of all supported cross-AI memory bridges plus copyable universal MCP configs."""
    py = resolve_bridge_python(repo)
    stdio_entry = build_mcp_stdio_entry(py, repo)
    http_url = build_mcp_http_url()

    items: list[dict[str, Any]] = []
    for spec in _bridge_specs(home):
        detected = spec["detect_path"].exists()
        connected = _is_connected(spec)
        items.append(
            {
                "id": spec["id"],
                "name": spec["name"],
                "mode": spec["mode"],
                "description": spec["description"],
                "config_path": str(spec["config_path"]),
                "detected": detected,
                "connected": connected,
            }
        )

    return {
        "server_name": MCP_SERVER_NAME,
        "python_exe": py,
        "http_mcp_url": http_url,
        "stdio_config_snippet": json.dumps(
            {"mcpServers": {MCP_SERVER_NAME: stdio_entry}}, ensure_ascii=False, indent=2
        ),
        "http_config_snippet": json.dumps(
            {"mcpServers": {MCP_SERVER_NAME: {"url": http_url}}}, ensure_ascii=False, indent=2
        ),
        "items": items,
    }


def connect_agent_bridge(target_id: str, repo=None, home: Path | None = None) -> dict[str, Any]:
    """Connect one or all detected local AI tools to the shared local project memory server."""
    py = resolve_bridge_python(repo)
    stdio_entry = build_mcp_stdio_entry(py, repo)
    specs = _bridge_specs(home)

    if target_id == "all":
        targets = [s for s in specs if s["detect_path"].exists()]
    else:
        targets = [s for s in specs if s["id"] == target_id]
        if not targets:
            raise ValueError(f"未知的 AI 工具目标: {target_id}")

    results: list[dict[str, Any]] = []
    for spec in targets:
        mode = spec["mode"]
        cfg_path: Path = spec["config_path"]
        if mode == "mcp_json":
            data = _read_json_safe(cfg_path)
            servers = data.get("mcpServers")
            if not isinstance(servers, dict):
                servers = {}
            servers[MCP_SERVER_NAME] = stdio_entry
            data["mcpServers"] = servers
            _write_json_atomic(cfg_path, data)
        elif mode == "opencode_json":
            data = _read_json_safe(cfg_path)
            mcp = data.get("mcp")
            if not isinstance(mcp, dict):
                mcp = {}
            mcp[MCP_SERVER_NAME] = {
                "type": "local",
                "command": [stdio_entry["command"], *stdio_entry["args"]],
                "environment": stdio_entry["env"],
                "enabled": True,
            }
            data["mcp"] = mcp
            _write_json_atomic(cfg_path, data)
        elif mode == "codex_toml":
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            raw = cfg_path.read_text(encoding="utf-8", errors="replace") if cfg_path.is_file() else ""
            cleaned = _strip_codex_toml_block(raw) if TOML_START_MARKER in raw else (raw.rstrip() + "\n")
            new_text = cleaned + "\n" + _build_codex_toml_block(stdio_entry)
            tmp = cfg_path.with_suffix(".toml.tmp")
            tmp.write_text(new_text, encoding="utf-8")
            os.replace(tmp, cfg_path)
        elif mode == "skill_md":
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(_render_skill_markdown(py), encoding="utf-8")

        results.append({"id": spec["id"], "name": spec["name"], "connected": True, "config_path": str(cfg_path)})

    return {"ok": True, "updated": results, "bridges": list_agent_bridges(repo, home)}


def disconnect_agent_bridge(target_id: str, repo=None, home: Path | None = None) -> dict[str, Any]:
    """Cleanly remove our MCP/Skill bridge entry from one or all local AI tools."""
    specs = _bridge_specs(home)
    targets = specs if target_id == "all" else [s for s in specs if s["id"] == target_id]
    if not targets:
        raise ValueError(f"未知的 AI 工具目标: {target_id}")

    results: list[dict[str, Any]] = []
    for spec in targets:
        mode = spec["mode"]
        cfg_path: Path = spec["config_path"]
        if not cfg_path.exists():
            continue
        if mode == "mcp_json":
            data = _read_json_safe(cfg_path)
            servers = data.get("mcpServers")
            if isinstance(servers, dict) and MCP_SERVER_NAME in servers:
                del servers[MCP_SERVER_NAME]
                _write_json_atomic(cfg_path, data)
        elif mode == "opencode_json":
            data = _read_json_safe(cfg_path)
            mcp = data.get("mcp")
            if isinstance(mcp, dict) and MCP_SERVER_NAME in mcp:
                del mcp[MCP_SERVER_NAME]
                _write_json_atomic(cfg_path, data)
        elif mode == "codex_toml":
            raw = cfg_path.read_text(encoding="utf-8", errors="replace")
            if TOML_START_MARKER in raw:
                cleaned = _strip_codex_toml_block(raw)
                tmp = cfg_path.with_suffix(".toml.tmp")
                tmp.write_text(cleaned, encoding="utf-8")
                os.replace(tmp, cfg_path)
        elif mode == "skill_md":
            shutil.rmtree(cfg_path.parent, ignore_errors=True)
        results.append({"id": spec["id"], "name": spec["name"], "connected": False})

    return {"ok": True, "updated": results, "bridges": list_agent_bridges(repo, home)}
