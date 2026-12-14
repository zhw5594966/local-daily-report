"""Command-line interface for Dual-Core cross-agent project memory + code knowledge graph.

Used by DeepSeek Harness (DSH), WorkBuddy, and any shell-capable AI agent.
Works reliably even under Windows embeddable Python (`python312._pth`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parents[2])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backend.config import default_db_path
from backend.db.repository import Repository
from backend.memory.agent_scanners import _project_from_path, scan_enabled_sources
from backend.memory.code_graph import CodeGraphEngine
from backend.memory.mcp_server import (
    _format_project_context_text,
    _format_search_results_text,
    execute_mcp_tool,
)
from backend.memory.pipelines import ingest_external_turn
from backend.memory.store import MemoryStore


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="本地双核跨 AI 共享项目记忆与代码图谱 CLI")
    parser.add_argument("--db", default="", help="可选 SQLite 数据库路径")
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser("search", help="双核混合检索（对话决策记忆 + 代码知识图谱）")
    p_search.add_argument("query", help="搜索词、符号名或自然语言问题")
    p_search.add_argument("--project", default="")
    p_search.add_argument("--cwd", default="")
    p_search.add_argument("--layer", default="")
    p_search.add_argument("--limit", type=int, default=8)
    p_search.add_argument("--code-limit", type=int, default=6)
    p_search.add_argument("--no-code-graph", action="store_true", help="仅检索对话记忆，跳过代码图谱")

    p_proj = sub.add_parser("project", help="获取指定项目的双核上下文（L3/L2/WorkMemory + 代码架构热点 + ADR）")
    p_proj.add_argument("project_name", nargs="?", default="")
    p_proj.add_argument("--cwd", default="")
    p_proj.add_argument("--no-code-graph", action="store_true")

    p_add = sub.add_parser("add", help="写入共享项目记忆")
    p_add.add_argument("content", help="记忆内容")
    p_add.add_argument("--title", default="")
    p_add.add_argument("--layer", default="L1", choices=["L1", "L2", "L3", "UserMemory", "Skill"])
    p_add.add_argument("--project", default="")
    p_add.add_argument("--source", default="cli_agent")
    p_add.add_argument("--tags", default="")

    sub.add_parser("projects", help="列出所有已追踪项目（对话记忆 + 代码图谱索引）")

    p_sync = sub.add_parser("sync", help="立即同步本机各 AI 工具对话")
    p_sync.add_argument("--sources", default="", help="逗号分隔来源 ID，留空同步全部")

    p_index = sub.add_parser("index", help="为本地仓库建立代码知识图谱索引（persistence=false，不污染仓库）")
    p_index.add_argument("repo_path", help="本地代码仓库绝对路径")
    p_index.add_argument("--project", default="")
    p_index.add_argument("--mode", default="moderate", choices=["full", "moderate", "fast"])
    p_index.add_argument("--no-sync-adr", action="store_true")

    p_trace = sub.add_parser("trace", help="追踪函数/方法的调用链与影响面")
    p_trace.add_argument("function_name", help="函数或方法名")
    p_trace.add_argument("--project", default="")
    p_trace.add_argument("--cwd", default="")
    p_trace.add_argument("--direction", default="both", choices=["inbound", "outbound", "both"])
    p_trace.add_argument("--depth", type=int, default=3)
    p_trace.add_argument("--mode", default="calls")

    p_adr = sub.add_parser("adr", help="读写项目 ADR 架构决策文档并与 L3 世界模型双向同步")
    p_adr.add_argument("action", choices=["get", "sync", "set"])
    p_adr.add_argument("--project", default="")
    p_adr.add_argument("--cwd", default="")
    p_adr.add_argument(
        "--section",
        action="append",
        default=[],
        help="action=set 时按 KEY=VALUE 传入章节，如 PURPOSE=... STACK=...",
    )

    p_deep = sub.add_parser(
        "deep-search",
        help="深度检索：在完整原文切片上做向量+词法混合检索（可找回被截断丢失的段落）",
    )
    p_deep.add_argument("query", help="搜索词或自然语言问题")
    p_deep.add_argument("--memory-ids", default="", help="逗号分隔的记忆 id，限定深挖范围")
    p_deep.add_argument("--project", default="")
    p_deep.add_argument("--limit", type=int, default=6)

    p_full = sub.add_parser("full-text", help="取回某条记忆的完整未截断原文")
    p_full.add_argument("memory_id", help="记忆 id（如 mem_xxxxxxxx）")

    p_backfill = sub.add_parser(
        "deep-backfill",
        help="为已入库记忆回填完整原文切片并建立向量索引",
    )
    p_backfill.add_argument("--limit", type=int, default=0, help="最多处理条数，0=全部")
    p_backfill.add_argument("--refit", action="store_true", help="重新训练向量模型")
    p_backfill.add_argument("--stats", action="store_true", help="仅显示当前深度层统计")

    args = parser.parse_args(argv)
    repo = Repository(Path(args.db) if args.db else default_db_path())
    store = MemoryStore(repo)
    cg = CodeGraphEngine(repo)

    if args.cmd == "search":
        res = execute_mcp_tool(
            repo,
            store,
            "memory_search",
            {
                "query": args.query,
                "project_name": args.project,
                "cwd": args.cwd,
                "layers": [args.layer] if args.layer else None,
                "limit": args.limit,
                "code_limit": args.code_limit,
                "include_code_graph": not args.no_code_graph,
            },
            code_graph=cg,
        )
        if args.json:
            print(json.dumps(res.get("structuredContent") or {}, ensure_ascii=False, indent=2))
        else:
            print(res["content"][0]["text"])
        return 0

    if args.cmd == "project":
        proj = args.project_name.strip() or (_project_from_path(args.cwd) if args.cwd else "")
        res = execute_mcp_tool(
            repo,
            store,
            "memory_get_project_context",
            {
                "project_name": proj,
                "cwd": args.cwd,
                "include_code_graph": not args.no_code_graph,
            },
            code_graph=cg,
        )
        if args.json:
            print(json.dumps(res.get("structuredContent") or {}, ensure_ascii=False, indent=2))
        else:
            print(res["content"][0]["text"])
        return 0

    if args.cmd == "add":
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
        res = ingest_external_turn(
            repo,
            store,
            {
                "content": args.content,
                "title": args.title,
                "layer": args.layer,
                "project_name": args.project,
                "source": args.source,
                "tags": tags or [args.source],
            },
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            m = res["memory"]
            print(f"已写入 [{m['id']}] ({m['layer']} · {m['project_name'] or '通用'}) {m['title']}")
        return 0

    if args.cmd == "projects":
        res = execute_mcp_tool(repo, store, "memory_list_projects", {}, code_graph=cg)
        if args.json:
            print(json.dumps(res.get("structuredContent") or {}, ensure_ascii=False, indent=2))
        else:
            print(res["content"][0]["text"])
        return 0

    if args.cmd == "sync":
        srcs = [s.strip() for s in args.sources.split(",") if s.strip()] or None
        res = scan_enabled_sources(repo, store, source_ids=srcs)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"同步完成：扫描 {res['total_files_scanned']} 个文件，新增 {res['total_new_memories']} 条记忆。")
        return 0

    if args.cmd == "index":
        res = execute_mcp_tool(
            repo,
            store,
            "memory_index_codebase",
            {
                "repo_path": args.repo_path,
                "project_name": args.project,
                "mode": args.mode,
                "sync_adr": not args.no_sync_adr,
            },
            code_graph=cg,
        )
        if args.json:
            print(json.dumps(res.get("structuredContent") or res, ensure_ascii=False, indent=2))
        else:
            print(res["content"][0]["text"])
        return 1 if res.get("isError") else 0

    if args.cmd == "trace":
        res = execute_mcp_tool(
            repo,
            store,
            "memory_code_trace",
            {
                "function_name": args.function_name,
                "project_name": args.project,
                "cwd": args.cwd,
                "direction": args.direction,
                "depth": args.depth,
                "mode": args.mode,
            },
            code_graph=cg,
        )
        if args.json:
            print(json.dumps(res.get("structuredContent") or res, ensure_ascii=False, indent=2))
        else:
            print(res["content"][0]["text"])
        return 1 if res.get("isError") else 0

    if args.cmd == "adr":
        if args.action == "set":
            updates: dict[str, str] = {}
            for pair in args.section:
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    if k.strip() and v.strip():
                        updates[k.strip()] = v.strip()
            mcp_args = {
                "mode": "set_sections",
                "project_name": args.project,
                "cwd": args.cwd,
                "section_updates": updates,
            }
        else:
            mcp_args = {
                "mode": args.action,
                "project_name": args.project,
                "cwd": args.cwd,
            }
        res = execute_mcp_tool(repo, store, "memory_manage_adr", mcp_args, code_graph=cg)
        if args.json:
            print(json.dumps(res.get("structuredContent") or res, ensure_ascii=False, indent=2))
        else:
            print(res["content"][0]["text"])
        return 1 if res.get("isError") else 0

    if args.cmd == "deep-search":
        ids = [s.strip() for s in (args.memory_ids or "").split(",") if s.strip()]
        res = execute_mcp_tool(
            repo,
            store,
            "memory_deep_search",
            {
                "query": args.query,
                "memory_ids": ids or None,
                "project_name": args.project,
                "limit": args.limit,
            },
            code_graph=cg,
        )
        if args.json:
            print(json.dumps(res.get("structuredContent") or res, ensure_ascii=False, indent=2))
        else:
            print(res["content"][0]["text"])
        return 1 if res.get("isError") else 0

    if args.cmd == "full-text":
        res = execute_mcp_tool(
            repo, store, "memory_get_full_text", {"memory_id": args.memory_id}, code_graph=cg
        )
        if args.json:
            print(json.dumps(res.get("structuredContent") or res, ensure_ascii=False, indent=2))
        else:
            print(res["content"][0]["text"])
        return 1 if res.get("isError") else 0

    if args.cmd == "deep-backfill":
        from backend.memory.deep_retrieve import DeepRetriever
        from backend.memory.deep_source import recover_full_text

        dr = DeepRetriever(repo)
        if args.stats:
            print(json.dumps(dr.stats(), ensure_ascii=False, indent=2))
            return 0

        conn = repo._connect()
        try:
            sql = (
                "SELECT * FROM memories WHERE status='active' AND source_ref != '' "
                "ORDER BY updated_at DESC"
            )
            if args.limit and args.limit > 0:
                sql += f" LIMIT {int(args.limit)}"
            rows = conn.execute(sql).fetchall()
        finally:
            conn.close()

        ok = 0
        skipped = 0
        for r in rows:
            mem = dict(r)
            try:
                full = recover_full_text(mem.get("source", ""), mem.get("source_ref", ""), repo)
            except Exception:
                full = ""
            if not full or len(full) < 40:
                skipped += 1
                continue
            try:
                if dr.ingest_memory(mem, full) > 0:
                    ok += 1
            except Exception:
                skipped += 1

        vec_info = dr.build_vectors(refit=args.refit or not dr.embedder.fitted)
        result = {
            "memories_scanned": len(rows),
            "memories_chunked": ok,
            "skipped": skipped,
            "vectors": vec_info,
            "stats": dr.stats(),
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(
                f"回填完成：扫描 {len(rows)} 条，切片入库 {ok} 条，跳过 {skipped} 条\n"
                f"向量化：{vec_info['chunks']} 个 chunk，维度 {vec_info['dim']}"
            )
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
