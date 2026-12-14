"""Zero-dependency standard Dual-Core MCP Server for Cross-Agent Project Memory + Code Knowledge Graph.

Fuses two complementary engines:
1. Conversational & Decision Memory (`daily_report.db` SQLite WAL + FTS5 + TF-IDF/RRF/MMR):
   cross-AI traces, Work Memory rationales, L2 policies, L3 Project World Models, UserMemory.
2. Live Structural Code Knowledge Graph (`codebase-memory-mcp cli`, `persistence: false`):
   AST + Hybrid LSP symbols, call graphs, routes, hotspots, and idempotent section-based ADRs.

Supports:
- stdio transport (`python backend/memory/mcp_server.py` or `python -m backend.memory.mcp_server`)
- HTTP JSON-RPC handler (`handle_mcp_request`) mounted at `POST /api/mcp`.
Zero OpenClaw / Memmy dependency.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# Ensure project root is importable even under embeddable Python (`python312._pth` ignores PYTHONPATH).
_PROJECT_ROOT = str(Path(__file__).resolve().parents[2])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backend.config import default_db_path
from backend.db.repository import Repository
from backend.memory.agent_scanners import _project_from_path, scan_enabled_sources
from backend.memory.code_graph import CodeGraphEngine
from backend.memory.pipelines import ingest_external_turn, sync_l3_and_adr
from backend.memory.store import MemoryStore

SERVER_INFO = {
    "name": "local-project-memory",
    "version": "2.0.0",
}
PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "memory_search",
        "description": (
            "双核混合检索（对话决策记忆 + 实时代码知识图谱）：同时合并查询 "
            "(1) daily_report.db 中的跨 AI 决策、L2 避坑经验、Work Memory 与个人偏好（FTS5 + TF-IDF + RRF + MMR）；"
            "(2) codebase-memory-mcp 代码图谱中的实时符号、类/函数定义、文件路径与行号、接口路由。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词、函数/符号名或自然语言问题"},
                "project_name": {"type": "string", "description": "可选：按项目名过滤"},
                "cwd": {"type": "string", "description": "可选：当前工作目录，用于精准定位对应项目的代码图谱"},
                "layers": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["L1", "L2", "L3", "UserMemory", "Skill"]},
                    "description": "可选：指定记忆检索层级（L3项目模型/L2经验/L1轨迹与工作需求/UserMemory偏好/Skill技能）",
                },
                "include_code_graph": {
                    "type": "boolean",
                    "description": "是否同时检索实时代码知识图谱（默认 true）",
                },
                "limit": {"type": "integer", "description": "记忆返回条数，默认 8，最大 20"},
                "code_limit": {"type": "integer", "description": "代码图谱返回符号数，默认 6，最大 15"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "memory_get_project_context",
        "description": (
            "获取指定项目的双核完整上下文：合并 L3 项目世界模型、L2 历史经验与避坑指南、Work Memory 需求决策、"
            "近期各 AI 工具进展、个人偏好，以及代码知识图谱的实时架构概览（语言/模块/调用热点/路由）与 ADR 架构决策文档。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_name": {"type": "string", "description": "项目名称（如 本地日报软件 / SSV）"},
                "cwd": {"type": "string", "description": "可选：当前工作目录绝对路径，用于推断项目名并定位代码图谱"},
                "limit_traces": {"type": "integer", "description": "近期轨迹条数，默认 8"},
                "include_code_graph": {
                    "type": "boolean",
                    "description": "是否附带实时代码架构热点与 ADR 文档（默认 true）",
                },
            },
        },
    },
    {
        "name": "memory_add",
        "description": (
            "将重要的项目决策、架构约定、需求变更、排障经验或个人偏好写入跨 AI 共享记忆库，"
            "写入后立即可被 Cursor / Claude Code / Codex / DSH / WorkBuddy 等所有 AI 工具检索到。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "记忆正文内容"},
                "title": {"type": "string", "description": "可选：简短标题"},
                "layer": {
                    "type": "string",
                    "enum": ["L1", "L2", "L3", "UserMemory", "Skill"],
                    "description": "记忆层级：L1(项目进展/需求)、L2(经验策略)、L3(项目世界模型)、UserMemory(个人偏好/事实)、Skill(流程技能)",
                },
                "project_name": {"type": "string", "description": "所属项目名"},
                "source": {"type": "string", "description": "来源 AI 工具标识，如 cursor / claude_code / codex / deepseek_harness"},
                "tags": {"type": "array", "items": {"type": "string"}, "description": "可选标签列表"},
            },
            "required": ["content"],
        },
    },
    {
        "name": "memory_list_projects",
        "description": "列出当前共享记忆库中所有已追踪项目（对话记忆统计 + 代码知识图谱索引节点/边数）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "memory_sync_agents",
        "description": "立即增量同步本机已安装的各个 AI 工具（DSH / Claude Code / Codex / Cursor / WorkBuddy / OpenCode）的最新项目对话记录。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sources": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：仅同步指定 AI 工具 ID 列表；留空则同步所有已启用的本地 AI 源",
                },
            },
        },
    },
    {
        "name": "memory_index_codebase",
        "description": (
            "为指定本地代码仓库建立或刷新代码知识图谱索引（严格保持 persistence=false，索引只落本机缓存目录，"
            "绝不在业务仓库生成 .codebase-memory 文件）。索引完成后自动支持代码符号检索、调用链追踪与 L3⇄ADR 双向同步。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "本地代码仓库绝对路径"},
                "project_name": {"type": "string", "description": "可选：对应记忆库中的项目名，默认取目录名"},
                "mode": {
                    "type": "string",
                    "enum": ["full", "moderate", "fast"],
                    "description": "索引模式：full(全量+语义向量) / moderate(过滤+语义，推荐) / fast(仅结构)",
                },
                "sync_adr": {
                    "type": "boolean",
                    "description": "索引完成后是否立即执行 L3 世界模型 ⇄ ADR 双向同步（默认 true）",
                },
            },
            "required": ["repo_path"],
        },
    },
    {
        "name": "memory_code_trace",
        "description": "基于代码知识图谱追踪指定函数/方法的调用链（谁调用了它 / 它调用了谁 / 数据流 / 影响面）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "function_name": {"type": "string", "description": "函数或方法名称（可先用 memory_search 查精确名）"},
                "project_name": {"type": "string", "description": "项目名"},
                "cwd": {"type": "string", "description": "可选：当前工作目录"},
                "direction": {
                    "type": "string",
                    "enum": ["inbound", "outbound", "both"],
                    "description": "追踪方向：inbound(谁调用我) / outbound(我调用谁) / both(双向，默认)",
                },
                "depth": {"type": "integer", "description": "追踪深度（1-10，默认 3）"},
                "mode": {
                    "type": "string",
                    "enum": ["calls", "data_flow", "cross_service", "topology", "deploy", "run"],
                    "description": "追踪模式，默认 calls",
                },
            },
            "required": ["function_name"],
        },
    },
    {
        "name": "memory_deep_search",
        "description": (
            "深度检索（第二层 RAG）：在已入库记忆的【完整原文切片】上做向量 + 词法混合检索。"
            "主记忆表 content 为压缩摘要（抓取时截断），本工具可检索到被截断丢失的段落原文。"
            "典型用法：先用 memory_search 命中某条记忆，再把它的 memory_id 传入 memory_ids 做深挖；"
            "或直接用自然语言提问，跨记忆检索段落级原文。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词或自然语言问题"},
                "memory_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：仅在指定记忆的原文切片中检索（memory_search 返回的 id）",
                },
                "project_name": {"type": "string", "description": "可选：按项目名过滤"},
                "limit": {"type": "integer", "description": "返回切片条数，默认 6，最大 20"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "memory_get_full_text",
        "description": (
            "获取某条记忆的完整未截断原文（从原文切片层重组）。"
            "当 memory_search / memory_deep_search 命中的记忆内容显示不全、被截断时，"
            "用本工具取回完整原文。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "description": "记忆 id（如 mem_xxxxxxxx）"},
            },
            "required": ["memory_id"],
        },
    },
    {
        "name": "memory_manage_adr",
        "description": (
            "按章节幂等读写项目架构决策文档（ADR）并与 L3 项目世界模型双向同步。"
            "支持 mode=get（读取）/ set_sections（按 PURPOSE/STACK/ARCHITECTURE/PATTERNS/TRADEOFFS 等章节幂等更新，其余内容逐字节保留）/ sync（执行 L3⇄ADR 双向同步）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["get", "set_sections", "sync"],
                    "description": "操作模式：get / set_sections / sync",
                },
                "project_name": {"type": "string", "description": "项目名"},
                "cwd": {"type": "string", "description": "可选：当前工作目录"},
                "section_updates": {
                    "type": "object",
                    "description": "mode=set_sections 时传入：{章节名: 正文}，如 PURPOSE / STACK / ARCHITECTURE / PATTERNS / TRADEOFFS",
                },
            },
            "required": ["mode"],
        },
    },
]


def _format_code_graph_context_block(cg_brief: dict[str, Any] | None) -> list[str]:
    if not cg_brief or not cg_brief.get("indexed"):
        return []
    lines: list[str] = []
    arch = cg_brief.get("architecture") or {}
    adr = cg_brief.get("adr") or {}

    lines.append(
        f"\n## 实时代码知识图谱概览（{cg_brief.get('nodes', 0)} 节点 / {cg_brief.get('edges', 0)} 边）"
    )
    if cg_brief.get("root_path"):
        lines.append(f"- 仓库路径：`{cg_brief['root_path']}`")
    langs = arch.get("languages") or []
    if langs:
        lines.append(
            "- 语言分布：" + ", ".join(f"{l['language']}({l['files']})" for l in langs[:6] if l.get("language"))
        )
    pkgs = arch.get("packages") or []
    if pkgs:
        lines.append(
            "- 核心包/模块：" + ", ".join(f"{p['name']}({p['nodes']})" for p in pkgs[:8] if p.get("name"))
        )
    hotspots = arch.get("hotspots") or []
    if hotspots:
        lines.append(
            "- 高频调用热点：" + ", ".join(f"`{h['symbol']}`(fan_in={h['fan_in']})" for h in hotspots[:6])
        )
    routes = arch.get("routes") or []
    if routes:
        lines.append(
            "- 接口路由：" + ", ".join(f"`{r['path']}`" for r in routes[:10] if r.get("path"))
        )

    if adr.get("exists") and adr.get("content"):
        lines.append("\n## 项目架构决策文档 (ADR · manage_adr)")
        lines.append(str(adr["content"])[:2200])

    return lines


def _format_project_context_text(ctx: dict[str, Any]) -> str:
    proj = ctx.get("project_name") or "未指定项目"
    lines = [f"# 项目双核共享记忆上下文：{proj}"]

    wms = ctx.get("world_models") or []
    if wms:
        lines.append("\n## 项目世界模型 (L3)")
        for m in wms:
            lines.append(f"### {m['title']} ({m['date_key']})\n{m['content']}")

    lines.extend(_format_code_graph_context_block(ctx.get("code_graph")))

    pols = ctx.get("policies") or []
    if pols:
        lines.append("\n## 历史经验与避坑规范 (L2 / Skill)")
        for m in pols:
            lines.append(f"- **{m['title']}** [{m['source']}]: {m['content'][:400]}")

    works = ctx.get("work_memories") or []
    if works:
        lines.append("\n## 已确认项目需求与决策 (Work Memory)")
        for m in works:
            lines.append(f"- **{m['title']}** ({m['date_key']}): {m['content'][:320]}")

    traces = ctx.get("recent_traces") or []
    if traces:
        lines.append("\n## 近期各 AI 工具关键进展 (L1)")
        for m in traces:
            lines.append(f"- [{m['date_key']}][{m['source']}] {m['title']}：{m['summary']}")

    um = ctx.get("user_memories") or []
    if um:
        lines.append("\n## 用户长期偏好与画像 (UserMemory)")
        for m in um:
            lines.append(f"- {m['content'][:220]}")

    if len(lines) == 1:
        lines.append(
            "\n（当前记忆库与代码图谱中暂无该项目的记录，可调用 memory_sync_agents 同步 AI 对话，或调用 memory_index_codebase 索引本地代码库。）"
        )
    return "\n".join(lines)


def _format_search_results_text(
    query: str,
    items: list[dict[str, Any]],
    code_hits: list[dict[str, Any]] | None = None,
) -> str:
    code_list = code_hits or []
    if not items and not code_list:
        return f"未检索到与「{query}」相关的跨 AI 项目记忆或代码图谱符号。"

    lines = [f"双核检索「{query}」：对话决策记忆 {len(items)} 条，代码图谱符号 {len(code_list)} 条。"]
    if items:
        lines.append("\n### 一、跨 AI 对话决策与经验记忆")
        for idx, m in enumerate(items, 1):
            proj = m.get("project_name") or "通用"
            lines.append(
                f"\n{idx}. [{m['layer']}][{m['source']}][{proj}][{m['date_key']}] **{m['title']}** (score={m.get('score', 0)})\n"
                f"   {m['content'][:500]}"
            )

    if code_list:
        lines.append("\n### 二、实时代码知识图谱命中（符号 / 路由 / 文件行号）")
        for idx, c in enumerate(code_list, 1):
            loc = f"`{c['file']}`" + (f":{c['lines']}" if c.get("lines") else "") if c.get("file") else "(虚拟路由/节点)"
            lines.append(
                f"{idx}. [{c.get('label', 'Symbol')}][{c.get('project_name', '')}][{c.get('search_mode', 'graph')}] "
                f"**{c.get('symbol') or c.get('qn')}** — {loc}"
            )
    return "\n".join(lines)


def execute_mcp_tool(
    repo: Repository,
    store: MemoryStore,
    name: str,
    arguments: dict[str, Any],
    *,
    code_graph: CodeGraphEngine | None = None,
) -> dict[str, Any]:
    """Execute one MCP tool call and return an MCP CallToolResult dict."""
    args = arguments if isinstance(arguments, dict) else {}
    cg = code_graph or CodeGraphEngine(repo)

    if name == "memory_search":
        query = str(args.get("query") or "").strip()
        layers = args.get("layers") if isinstance(args.get("layers"), list) else None
        limit = max(1, min(20, int(args.get("limit") or 8)))
        code_limit = max(1, min(15, int(args.get("code_limit") or 6)))
        project_name = str(args.get("project_name") or "").strip()
        cwd = str(args.get("cwd") or "").strip()
        if not project_name and cwd:
            inferred = _project_from_path(cwd)
            # Only apply inferred project filter to code graph; keep memory search broad if user didn't filter
            cg_project = inferred
        else:
            cg_project = project_name

        include_code_graph = bool(args.get("include_code_graph", True))

        raw_hits = store.recall(
            query,
            layers=[str(x) for x in layers] if layers else None,
            project_name=project_name,
            limit=limit + 4,
        )
        # Exclude desktop_ocr by default so AI agents receive clean project/agent memories
        hits = [h for h in raw_hits if h.get("source") != "desktop_ocr"][:limit]

        code_hits: list[dict[str, Any]] = []
        cg_meta: dict[str, Any] = {"available": False, "projects_searched": []}
        if include_code_graph and query and cg.is_available():
            cg_res = cg.search_graph(
                query,
                project_name=cg_project,
                cwd=cwd,
                limit=code_limit,
            )
            code_hits = cg_res.get("items") or []
            cg_meta = {
                "available": bool(cg_res.get("available")),
                "projects_searched": cg_res.get("projects_searched") or [],
            }

        return {
            "content": [{"type": "text", "text": _format_search_results_text(query, hits, code_hits)}],
            "structuredContent": {
                "items": hits,
                "count": len(hits),
                "code_hits": code_hits,
                "code_count": len(code_hits),
                "code_graph": cg_meta,
            },
            "isError": False,
        }

    if name == "memory_get_project_context":
        cwd = str(args.get("cwd") or "").strip()
        proj = str(args.get("project_name") or "").strip()
        if not proj and cwd:
            proj = _project_from_path(cwd)
        limit_traces = max(1, min(20, int(args.get("limit_traces") or 8)))
        include_code_graph = bool(args.get("include_code_graph", True))

        ctx = store.get_project_context(proj, limit_traces=limit_traces)
        if include_code_graph and cg.is_available():
            ctx["code_graph"] = cg.get_project_brief(project_name=proj, cwd=cwd)
        else:
            ctx["code_graph"] = {"available": False, "indexed": False}

        return {
            "content": [{"type": "text", "text": _format_project_context_text(ctx)}],
            "structuredContent": ctx,
            "isError": False,
        }

    if name == "memory_add":
        content = str(args.get("content") or "").strip()
        if not content:
            return {
                "content": [{"type": "text", "text": "错误：content 不能为空"}],
                "isError": True,
            }
        payload = {
            "content": content,
            "title": str(args.get("title") or ""),
            "layer": str(args.get("layer") or "L1"),
            "project_name": str(args.get("project_name") or ""),
            "source": str(args.get("source") or "mcp_agent"),
            "tags": args.get("tags") if isinstance(args.get("tags"), list) else ["mcp"],
            "importance": 0.75,
        }
        res = ingest_external_turn(repo, store, payload)
        mem = res["memory"]
        return {
            "content": [
                {
                    "type": "text",
                    "text": f"已写入跨 AI 共享记忆 [{mem['id']}] ({mem['layer']} · {mem['project_name'] or '通用'})：{mem['title']}",
                }
            ],
            "structuredContent": res,
            "isError": False,
        }

    if name == "memory_list_projects":
        stats = store.get_stats()
        projects = stats.get("projects") or []
        by_source = {k: v for k, v in (stats.get("by_source") or {}).items() if k != "desktop_ocr"}
        cg_projects = cg.list_projects() if cg.is_available() else []

        lines = [
            f"共享记忆总数：{stats.get('total', 0)} 条 | 对话记忆项目：{len(projects)} 个 | 代码图谱已索引项目：{len(cg_projects)} 个",
            "各 AI 工具来源分布：" + (", ".join(f"{k}={v}" for k, v in by_source.items()) or "暂无"),
            "\n### 对话决策记忆项目：",
        ]
        for p in projects:
            lines.append(f"- {p['name']} ({p['count']} 条记忆)")
        if not projects:
            lines.append("- （暂无带项目标签的记忆，可调用 memory_sync_agents 同步本地 AI 对话）")

        lines.append("\n### 代码知识图谱已索引项目 (codebase-memory-mcp, persistence=false)：")
        for cp in cg_projects:
            lines.append(
                f"- {cp['display_name']} ({cp['nodes']} 节点 / {cp['edges']} 边) — `{cp['root_path']}`"
            )
        if not cg_projects:
            lines.append("- （尚未索引任何代码仓库，可调用 memory_index_codebase 建立索引）")

        return {
            "content": [{"type": "text", "text": "\n".join(lines)}],
            "structuredContent": {
                "projects": projects,
                "by_source": by_source,
                "total": stats.get("total", 0),
                "code_graph_projects": cg_projects,
            },
            "isError": False,
        }

    if name == "memory_sync_agents":
        raw_sources = args.get("sources")
        source_ids = [str(s) for s in raw_sources] if isinstance(raw_sources, list) else None
        res = scan_enabled_sources(repo, store, source_ids=source_ids)
        return {
            "content": [
                {
                    "type": "text",
                    "text": (
                        f"本地 AI 工具同步完成：扫描 {res['total_files_scanned']} 个更新文件，"
                        f"新增 {res['total_new_memories']} 条跨工具记忆。"
                    ),
                }
            ],
            "structuredContent": res,
            "isError": False,
        }

    if name == "memory_index_codebase":
        repo_path = str(args.get("repo_path") or "").strip()
        if not repo_path:
            return {
                "content": [{"type": "text", "text": "错误：repo_path 不能为空"}],
                "isError": True,
            }
        mode = str(args.get("mode") or "").strip()
        project_name = str(args.get("project_name") or "").strip()
        res = cg.index_repository(repo_path, mode=mode, project_name=project_name)
        if not res.get("ok"):
            return {
                "content": [{"type": "text", "text": f"代码图谱索引失败：{res.get('error', '未知错误')}"}],
                "structuredContent": res,
                "isError": True,
            }
        adr_sync = None
        if bool(args.get("sync_adr", True)):
            adr_sync = sync_l3_and_adr(
                repo,
                store,
                project_name=res["project_name"],
                cwd=res["repo_path"],
                code_graph=cg,
                direction="bidirectional",
            )
            res["adr_sync"] = adr_sync
        text = (
            f"代码知识图谱索引完成（persistence=false，未污染业务仓库）：\n"
            f"- 项目：{res['project_name']} (`{res['repo_path']}`)\n"
            f"- 规模：{res['nodes']} 节点 / {res['edges']} 边 (mode={res['mode']})"
        )
        if adr_sync and adr_sync.get("ok") and adr_sync.get("synced"):
            secs = adr_sync["synced"][0].get("adr_sections_written") or []
            if secs:
                text += f"\n- L3 ⇄ ADR 已同步章节：{', '.join(secs)}"
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": res,
            "isError": False,
        }

    if name == "memory_code_trace":
        fn = str(args.get("function_name") or "").strip()
        proj = str(args.get("project_name") or "").strip()
        cwd = str(args.get("cwd") or "").strip()
        if not proj and cwd:
            proj = _project_from_path(cwd)
        res = cg.trace_path(
            fn,
            project_name=proj,
            cwd=cwd,
            direction=str(args.get("direction") or "both"),
            depth=int(args.get("depth") or 3),
            mode=str(args.get("mode") or "calls"),
        )
        if not res.get("ok"):
            return {
                "content": [{"type": "text", "text": f"代码调用链追踪失败：{res.get('error', '未知错误')}"}],
                "structuredContent": res,
                "isError": True,
            }
        preview = json.dumps(res.get("trace") or {}, ensure_ascii=False, indent=2)[:3600]
        return {
            "content": [
                {
                    "type": "text",
                    "text": f"代码调用链追踪 [{res['project_name']}] `{fn}` ({res['direction']}, depth={res['depth']}):\n```json\n{preview}\n```",
                }
            ],
            "structuredContent": res,
            "isError": False,
        }

    if name == "memory_deep_search":
        from backend.memory.deep_retrieve import DeepRetriever

        query = str(args.get("query") or "").strip()
        if not query:
            return {
                "content": [{"type": "text", "text": "query 不能为空"}],
                "isError": True,
            }
        memory_ids = args.get("memory_ids") if isinstance(args.get("memory_ids"), list) else None
        limit = max(1, min(20, int(args.get("limit") or 6)))
        project_name = str(args.get("project_name") or "").strip()

        try:
            dr = DeepRetriever(repo)
            hits = dr.deep_search(
                query,
                memory_ids=[str(x) for x in memory_ids] if memory_ids else None,
                project_name=project_name,
                limit=limit,
            )
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "content": [{"type": "text", "text": f"深度检索失败：{exc}"}],
                "isError": True,
            }

        if not hits:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "深度检索无命中。可能是原文切片层尚未建立（需先运行回填），"
                            "或该记忆没有可回溯的原始会话。"
                        ),
                    }
                ],
                "structuredContent": {"hits": [], "query": query},
                "isError": False,
            }

        lines = [f"深度检索「{query}」命中 {len(hits)} 个原文切片："]
        for h in hits:
            lines.append(
                f"\n[{h['score']:.4f}] 记忆={h['memory_id']} 切片#{h['chunk_index']} "
                f"来源={h['source']} 路由={'+'.join(h['routes'])}"
            )
            if h.get("memory_title"):
                lines.append(f"  所属记忆：{h['memory_title'][:80]}")
            lines.append(f"  原文：{h['chunk_text']}")
        return {
            "content": [{"type": "text", "text": "\n".join(lines)}],
            "structuredContent": {"hits": hits, "query": query},
            "isError": False,
        }

    if name == "memory_get_full_text":
        from backend.memory.deep_retrieve import DeepRetriever

        memory_id = str(args.get("memory_id") or "").strip()
        if not memory_id:
            return {
                "content": [{"type": "text", "text": "memory_id 不能为空"}],
                "isError": True,
            }
        try:
            dr = DeepRetriever(repo)
            text = dr.get_full_text(memory_id)
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "content": [{"type": "text", "text": f"读取完整原文失败：{exc}"}],
                "isError": True,
            }
        if not text:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"记忆 {memory_id} 没有原文切片层（可能未回填，或原始会话已删除）。",
                    }
                ],
                "structuredContent": {"memory_id": memory_id, "full_text": ""},
                "isError": False,
            }
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": {"memory_id": memory_id, "full_text": text, "length": len(text)},
            "isError": False,
        }

    if name == "memory_manage_adr":
        mode = str(args.get("mode") or "get").strip()
        proj = str(args.get("project_name") or "").strip()
        cwd = str(args.get("cwd") or "").strip()
        if not proj and cwd:
            proj = _project_from_path(cwd)

        if mode == "get":
            res = cg.get_adr(project_name=proj, cwd=cwd)
            if not res.get("ok"):
                return {
                    "content": [{"type": "text", "text": f"读取 ADR 失败：{res.get('error', '项目尚未建立代码图谱索引')}"}],
                    "structuredContent": res,
                    "isError": True,
                }
            text = res["content"] if res.get("exists") else f"项目「{res.get('project_name', proj)}」暂无 ADR 文档，可调用 mode='sync' 或 mode='set_sections' 创建。"
            return {
                "content": [{"type": "text", "text": text}],
                "structuredContent": res,
                "isError": False,
            }

        if mode == "set_sections":
            updates = args.get("section_updates")
            if not isinstance(updates, dict) or not updates:
                return {
                    "content": [{"type": "text", "text": "错误：mode='set_sections' 时必须提供非空对象 section_updates"}],
                    "isError": True,
                }
            res = cg.set_adr_sections(updates, project_name=proj, cwd=cwd)
            if not res.get("ok"):
                return {
                    "content": [{"type": "text", "text": f"写入 ADR 失败：{res.get('error', '未知错误')}"}],
                    "structuredContent": res,
                    "isError": True,
                }
            # Sync updated ADR back into L3 World Model
            l3_sync = sync_l3_and_adr(
                repo,
                store,
                project_name=res["project_name"],
                cwd=cwd,
                code_graph=cg,
                direction="adr_to_l3",
            )
            res["l3_sync"] = l3_sync
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"已按章节幂等更新项目「{res['project_name']}」ADR（章节：{', '.join(res['section_names'])}），并同步至 L3 项目世界模型。",
                    }
                ],
                "structuredContent": res,
                "isError": False,
            }

        if mode == "sync":
            res = sync_l3_and_adr(
                repo,
                store,
                project_name=proj,
                cwd=cwd,
                code_graph=cg,
                direction="bidirectional",
            )
            if not res.get("ok"):
                return {
                    "content": [{"type": "text", "text": f"L3 ⇄ ADR 双向同步失败：{res.get('error', '未知错误')}"}],
                    "structuredContent": res,
                    "isError": True,
                }
            lines = [f"L3 项目世界模型 ⇄ ADR 双向同步完成（共 {res['count']} 个项目）："]
            for s in res.get("synced") or []:
                secs = ", ".join(s.get("adr_sections_written") or []) or "无变更"
                lines.append(f"- {s['project_name']}: ADR 写入章节=[{secs}], L3更新={s['l3_updated']}")
            return {
                "content": [{"type": "text", "text": "\n".join(lines)}],
                "structuredContent": res,
                "isError": False,
            }

        return {
            "content": [{"type": "text", "text": f"不支持的 ADR mode: {mode}"}],
            "isError": True,
        }

    return {
        "content": [{"type": "text", "text": f"未知工具: {name}"}],
        "isError": True,
    }


def handle_mcp_request(
    repo: Repository,
    store: MemoryStore,
    msg: dict[str, Any],
    *,
    code_graph: CodeGraphEngine | None = None,
) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return response dict (or None for notifications)."""
    method = str(msg.get("method") or "")
    req_id = msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    # Notifications have no id and require no response
    if req_id is None and method.startswith("notifications/"):
        return None

    def _ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def _err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        client_proto = str(params.get("protocolVersion") or PROTOCOL_VERSION)
        return _ok(
            {
                "protocolVersion": client_proto or PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": (
                    "这是双核融合本地跨 AI 项目记忆服务（对话决策记忆 + 代码知识图谱）。"
                    "开始处理具体项目、修改核心代码或回答历史决策问题前，建议先调用 memory_get_project_context "
                    "或 memory_search 同时获取跨 AI 决策原因、实时代码符号与 ADR；"
                    "需要分析变更影响面时可调用 memory_code_trace；形成重要架构决策或避坑经验后，可调用 memory_add 或 memory_manage_adr 沉淀共享。"
                ),
            }
        )

    if method == "ping":
        return _ok({})

    if method == "tools/list":
        return _ok({"tools": MCP_TOOLS})

    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            result = execute_mcp_tool(repo, store, tname, targs, code_graph=code_graph)
            return _ok(result)
        except Exception as exc:
            return _ok(
                {
                    "content": [{"type": "text", "text": f"工具执行失败: {exc}"}],
                    "isError": True,
                }
            )

    if req_id is None:
        return None
    return _err(-32601, f"Method not found: {method}")


def _read_stdio_message(stdin_buf) -> tuple[dict[str, Any] | None, str]:
    """Read either newline-delimited JSON or Content-Length framed JSON-RPC from stdin."""
    first = stdin_buf.readline()
    if not first:
        return None, "ndjson"
    stripped = first.strip()
    if not stripped:
        return {}, "ndjson"

    if stripped.lower().startswith(b"content-length:"):
        length = int(stripped.split(b":", 1)[1].strip())
        while True:
            hdr = stdin_buf.readline()
            if not hdr or hdr in (b"\r\n", b"\n"):
                break
        body = stdin_buf.read(length)
        return json.loads(body.decode("utf-8")), "framed"

    return json.loads(stripped.decode("utf-8")), "ndjson"


def _write_stdio_message(stdout_buf, payload: dict[str, Any], framing: str) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if framing == "framed":
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        stdout_buf.write(header + raw)
    else:
        stdout_buf.write(raw + b"\n")
    stdout_buf.flush()


def serve_stdio(db_path: Path | None = None) -> int:
    repo = Repository(db_path or default_db_path())
    store = MemoryStore(repo)
    cg = CodeGraphEngine(repo)
    stdin_buf = sys.stdin.buffer
    stdout_buf = sys.stdout.buffer

    while True:
        try:
            msg, framing = _read_stdio_message(stdin_buf)
        except Exception:
            break
        if msg is None:
            break
        if not msg:
            continue
        resp = handle_mcp_request(repo, store, msg, code_graph=cg)
        if resp is not None:
            _write_stdio_message(stdout_buf, resp, framing)
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio())
