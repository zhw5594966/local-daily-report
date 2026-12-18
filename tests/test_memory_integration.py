"""End-to-end tests for the de-clawed Memmy memory engine integrated into Local Daily Report Assistant."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from backend.ai.report_generator import generate_report_sync
from backend.db.repository import Repository
from backend.main import AppRuntime
from backend.memory import (
    MemoryStore,
    classify_user_memory,
    connect_agent_bridge,
    disconnect_agent_bridge,
    distill_observations_from_segments,
    evolve_l2_policies,
    evolve_l3_world_models,
    import_legacy_memmy_db,
    ingest_external_turn,
    list_agent_bridges,
    redact_secrets,
    run_full_evolution_cycle,
    scan_enabled_sources,
)
from backend.memory.mcp_server import handle_mcp_request


class TestMemoryIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.db_path = self.tmp_dir / "test_daily_report.db"
        self.repo = Repository(self.db_path)
        self.store = MemoryStore(self.repo)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_secret_redactor(self) -> None:
        raw = (
            "Authorization: Bearer abcdef1234567890XYZ "
            "key=sk-proj-1234567890abcdefghijklmnopqrstuvwxyz1234567890 "
            "password=SuperSecret99!"
        )
        cleaned = redact_secrets(raw)
        self.assertNotIn("abcdef1234567890XYZ", cleaned)
        self.assertNotIn("sk-proj-", cleaned)
        self.assertNotIn("SuperSecret99!", cleaned)
        self.assertIn("[REDACTED:authorization_bearer]", cleaned)
        self.assertIn("[REDACTED:openai_api_key]", cleaned)
        self.assertIn("[REDACTED:secret]", cleaned)

    def test_secret_redactor_preserves_paths_and_urls_while_redacting_base64(self) -> None:
        preserved_samples = [
            "D:/Work/RepoName/data/scenes/year2026/december/acceptance/build.ma",
            "/Game/Environment/Env/Forest/Tree/DemoPC/sm_forest_tree_03_pc_og",
            "/Game/Environment/Env/Forest/Tree/DemoPC/SMForestTree03",
            "/Script/Engine.StaticMesh'/Game/Environment/Env/Forest/Tree/DemoPC/SMForestTree03.SMForestTree03'",
            "模型路径：`D:/Work/RepoName/data/scenes/year2026/december/acceptance/build.ma`",
            "D:/Work/my-project/VeryLongUnrealAssetPackageNameVersion20261214.uasset",
            r"E:\Work\UnrealProjects\MyGame2026\VeryLongAssetFileNamePackageVersion2026121401.uasset",
            "D:/Projects/C++/UnrealEngine/Source/Runtime/Engine/Private/Actor2026.cpp",
            "D:/Work/RepoName/Content/Environment/Region01/SubRegion02/Forest/Trees/Conifer/DemoPC/Assets/Meshes/LOD0/SMForestTree03.uasset",
            "Work/RepoName/data/scenes/year2026/december/acceptance/build.ma",
            "https://cdn.example.com/assets/year2026/december/environment/forest/Tree03.uasset",
            "file:///D:/Work/RepoName/data/scenes/year2026/december/acceptance/build.ma",
        ]
        for sample in preserved_samples:
            with self.subTest(preserved=sample):
                self.assertEqual(redact_secrets(sample), sample)

        secret_samples = [
            "AbCdEf1234567890+/GhIjKlMnOpQrStUvWxYz123456==",
            "/aB3cD4eF5gH6iJ7kL8mN9oP0qR1sT2uV3wX4yZ5aB6c=",
            "/aB3cD4eF5gH6iJ7kL8mN9oP0qR1sT2uV3wX4yZ5aB6cD7eF8",
            "xK9mP2qR7vW4zA8b/cD3eF6gH1jK5nM0/pQ2rS8tU4vW9xY1",
        ]
        for secret in secret_samples:
            with self.subTest(secret=secret):
                cleaned = redact_secrets(f"token: {secret}")
                self.assertNotIn(secret, cleaned)
                self.assertIn("[REDACTED:base64_secret]", cleaned)

        # Base64 secret in URL query parameter must still be redacted.
        url_with_sig = "https://api.example.com/v1/export?sig=aB3cD4eF5gH6iJ7kL8mN9oP0qR1sT2uV3wX4yZ5aB6cD7eF8"
        cleaned_url = redact_secrets(url_with_sig)
        self.assertIn("https://api.example.com/v1/export?sig=[REDACTED:base64_secret]", cleaned_url)

        # Path followed by a space and a base64 secret: preserve path, redact secret.
        mixed = (
            "D:/Work/RepoName/data/scenes/year2026/december/acceptance/build.ma "
            "aB3cD4eF5gH6iJ7kL8mN9oP0qR1sT2uV3wX4yZ5aB6cD7eF8"
        )
        cleaned_mixed = redact_secrets(mixed)
        self.assertIn("D:/Work/RepoName/data/scenes/year2026/december/acceptance/build.ma", cleaned_mixed)
        self.assertIn("[REDACTED:base64_secret]", cleaned_mixed)
        self.assertNotIn("aB3cD4eF5gH6iJ7kL8mN9oP0qR1sT2uV3wX4yZ5aB6cD7eF8", cleaned_mixed)

    def test_user_memory_classifier(self) -> None:
        self.assertIn("User Preference", classify_user_memory("以后写日报请尽量客观简洁，先给结论再列细节"))
        self.assertIn("User Fact", classify_user_memory("我的岗位是客户端技术美术，目前在负责UE5角色管线"))
        self.assertEqual([], classify_user_memory("今天深圳天气怎么样？"))
        self.assertEqual([], classify_user_memory("我喜欢什么颜色？"))

    def test_hybrid_recall_cjk_and_mmr(self) -> None:
        self.store.upsert_memory(
            layer="L1",
            kind="trace",
            source="deepseek_harness",
            project_name="SSV",
            title="UE5 角色骨骼映射改造",
            content="将东方曜角色骨架修改为 UE5 通用 87 根人体骨骼并保留蒙皮权重。",
            tags=["UE5", "骨骼"],
            importance=0.8,
        )
        self.store.upsert_memory(
            layer="L3",
            kind="world_model",
            source="evolution",
            project_name="本地日报软件",
            title="本地日报软件 · 项目世界模型",
            content="纯离线本地隐私日报软件，采用 Python SQLite + indra-ocr + React 前端。",
            tags=["日报", "indra-ocr"],
            importance=0.9,
        )
        hits = self.store.recall("UE5 骨骼 权重", limit=5)
        self.assertGreaterEqual(len(hits), 1)
        self.assertEqual(hits[0]["project_name"], "SSV")
        self.assertGreater(hits[0]["score"], 0)

    def test_markdown_notes_scanner_and_openclaw_exclusion(self) -> None:
        notes_dir = self.tmp_dir / "notes"
        notes_dir.mkdir()
        (notes_dir / "sprint_plan.md").write_text(
            "# 本周迭代计划\n\n完成本地记忆引擎去 OpenClaw 化并接入日报生成流程。\n",
            encoding="utf-8",
        )
        self.repo.update_settings({"memory": {"markdown_notes_dir": str(notes_dir)}})
        res = scan_enabled_sources(self.repo, self.store, source_ids=["markdown_notes", "openclaw"])
        self.assertTrue(res["ok"])
        self.assertNotIn("openclaw", res["sources"])
        self.assertEqual(res["sources"]["markdown_notes"]["new_memories"], 1)

    def test_observation_l2_l3_evolution_and_report_injection(self) -> None:
        now = time.time()
        self.repo.create_activity_segment(
            start_ts=now - 600,
            end_ts=now - 300,
            primary_app="Cursor",
            category="开发",
            summary="在本地日报软件中完成了 SQLite FTS5 长期记忆引擎与去 OpenClaw 替代方案设计",
            keywords=["FTS5", "记忆引擎"],
            raw_context={"titles": ["store.py - 本地日报软件 - Cursor"]},
            source="auto",
            summary_status="llm",
        )
        obs = distill_observations_from_segments(self.repo, self.store)
        self.assertGreaterEqual(obs["created"], 1)

        # Ingest webhook turn (open alternative to OpenClaw)
        wh = ingest_external_turn(
            self.repo,
            self.store,
            {
                "source": "webhook",
                "project_name": "本地日报软件",
                "user_text": "以后汇报时请优先突出已完成交付项，不要写切窗流水账。",
                "assistant_text": "已记住你的偏好，并在日报模板与记忆模块中生效。",
            },
        )
        self.assertTrue(wh["ok"])
        self.assertEqual(wh["user_memories_created"], 1)

        # Add one more project trace so L2 & L3 induction have >= 2 evidences
        self.store.upsert_memory(
            layer="L1",
            kind="trace",
            source="claude_code",
            project_name="本地日报软件",
            title="修复日报生成记忆注入",
            content="为 report_generator.py 新增 include_memories 参数，将周期内 Agent 轨迹写入日报上下文。",
            tags=["日报", "记忆"],
        )
        l2 = evolve_l2_policies(self.repo, self.store)
        l3 = evolve_l3_world_models(self.repo, self.store)
        self.assertTrue(l2["ok"])
        self.assertIn("本地日报软件", l3["updated_projects"])

        today = time.strftime("%Y-%m-%d")
        rep = generate_report_sync(
            repo=self.repo,
            report_type="daily",
            range_start=f"{today} 00:00",
            range_end=f"{today} 23:59",
            template_id=None,
            include_todos=True,
            include_memories=True,
        )
        self.assertIn("关联 AI 助手与笔记记忆", rep["content_md"])

    def test_legacy_memmy_migration_filters_openclaw(self) -> None:
        legacy_db = self.tmp_dir / "legacy_memory.sqlite"
        conn = sqlite3.connect(str(legacy_db))
        conn.executescript(
            """
            CREATE TABLE memories (
                id TEXT PRIMARY KEY,
                agent_id TEXT,
                app_id TEXT,
                memory_type TEXT,
                memory_layer TEXT,
                memory_key TEXT,
                memory_value TEXT,
                tags_json TEXT,
                info_json TEXT,
                status TEXT,
                created_at TEXT,
                updated_at TEXT,
                deleted_at TEXT
            );
            """
        )
        conn.execute(
            """
            INSERT INTO memories VALUES
            ('m1', 'deepseek_harness', 'dsh', 'LongTermMemory', 'L1', 'k1', '完成了 UE5 渲染管线优化', '["UE5"]', '{"title":"UE5优化"}', 'activated', '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z', NULL),
            ('m2', 'openclaw', 'openclaw', 'LongTermMemory', 'L1', 'k2', '应被剔除的 OpenClaw 记忆', '["openclaw"]', '{"title":"Claw测试"}', 'activated', '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z', NULL)
            """
        )
        conn.commit()
        conn.close()

        res = import_legacy_memmy_db(self.repo, self.store, sqlite_path=str(legacy_db))
        self.assertTrue(res["ok"])
        self.assertEqual(res["imported"], 1)
        self.assertEqual(res["skipped_claw"], 1)

    def test_http_api_memory_endpoints(self) -> None:
        rt = AppRuntime(
            db_path=self.db_path,
            host="127.0.0.1",
            port=0,
            enable_collector=False,
            enable_scheduler=False,
        )
        url = rt.start()
        try:
            req = urllib.request.Request(
                f"{url}/api/memory/ingest",
                data=json.dumps(
                    {
                        "source": "webhook",
                        "project_name": "DemoProj",
                        "user_text": "帮我重构登录鉴权模块",
                        "assistant_text": "已完成 JWT 校验重构并通过测试",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertIn(resp.status, (200, 201))
                data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])

            with urllib.request.urlopen(f"{url}/api/memory/overview", timeout=5) as resp:
                ov = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(ov["stats"]["total"], 1)
                self.assertTrue(all("claw" not in s["id"] for s in ov["sources"]))
                self.assertIn("bridges", ov)

            # Verify HTTP MCP endpoint (/api/mcp)
            mcp_req = urllib.request.Request(
                f"{url}/api/mcp",
                data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(mcp_req, timeout=5) as resp:
                mcp_data = json.loads(resp.read().decode("utf-8"))
                tool_names = [t["name"] for t in mcp_data["result"]["tools"]]
                self.assertIn("memory_search", tool_names)
                self.assertIn("memory_get_project_context", tool_names)
                self.assertIn("memory_add", tool_names)
        finally:
            rt.stop()

    def test_desktop_excluded_and_mcp_project_context(self) -> None:
        now = time.time()
        self.repo.create_activity_segment(
            start_ts=now - 120,
            end_ts=now - 60,
            primary_app="Chrome",
            category="调研",
            summary="浏览普通网页新闻",
            keywords=["新闻"],
        )
        evo = run_full_evolution_cycle(self.repo, self.store, scan_sources=False)
        self.assertTrue(evo["observations"]["skipped"])
        self.assertEqual(self.store.get_stats()["by_source"].get("desktop_ocr", 0), 0)

        # Write project memory via MCP tool call from Cursor, then read from Claude Code
        add_resp = handle_mcp_request(
            self.repo,
            self.store,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "memory_add",
                    "arguments": {
                        "project_name": "SSV",
                        "layer": "L2",
                        "title": "UE5 打包前必须关闭 Live Coding",
                        "content": "编译 SSVEditor Win64 Development 前需关闭 UnrealEditor 避免 WaitMutex 锁死。",
                        "source": "cursor",
                    },
                },
            },
        )
        self.assertIsNotNone(add_resp)
        self.assertFalse(add_resp["result"]["isError"])

        ctx_resp = handle_mcp_request(
            self.repo,
            self.store,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "memory_get_project_context",
                    "arguments": {"project_name": "SSV"},
                },
            },
        )
        self.assertIn("WaitMutex", ctx_resp["result"]["content"][0]["text"])

    def test_cross_agent_bridge_connect_and_disconnect(self) -> None:
        fake_home = self.tmp_dir / "fake_home"
        (fake_home / ".cursor").mkdir(parents=True)
        (fake_home / ".cursor" / "mcp.json").write_text(
            json.dumps({"mcpServers": {"blender": {"command": "uvx", "args": ["mcp-for-blender"]}}}),
            encoding="utf-8",
        )
        (fake_home / ".claude").mkdir(parents=True)
        (fake_home / ".claude.json").write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
        (fake_home / ".codex").mkdir(parents=True)
        (fake_home / ".codex" / "config.toml").write_text('model = "gpt-5"\n', encoding="utf-8")
        (fake_home / ".dsh").mkdir(parents=True)
        (fake_home / ".workbuddy").mkdir(parents=True)

        conn_res = connect_agent_bridge("all", repo=self.repo, home=fake_home)
        self.assertTrue(conn_res["ok"])
        by_id = {x["id"]: x for x in conn_res["bridges"]["items"]}
        for tid in ("cursor", "claude_code", "codex", "deepseek_harness", "workbuddy"):
            self.assertTrue(by_id[tid]["connected"], f"{tid} should be connected")

        # Existing Cursor MCP entry must remain intact
        cursor_cfg = json.loads((fake_home / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
        self.assertIn("blender", cursor_cfg["mcpServers"])
        self.assertIn("local-project-memory", cursor_cfg["mcpServers"])

        # Disconnect cleanly and confirm original files intact
        disc_res = disconnect_agent_bridge("all", repo=self.repo, home=fake_home)
        self.assertTrue(disc_res["ok"])
        after_by_id = {x["id"]: x for x in list_agent_bridges(repo=self.repo, home=fake_home)["items"]}
        for tid in ("cursor", "claude_code", "codex", "deepseek_harness", "workbuddy"):
            self.assertFalse(after_by_id[tid]["connected"], f"{tid} should be disconnected")
        cursor_after = json.loads((fake_home / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
        self.assertIn("blender", cursor_after["mcpServers"])
        self.assertNotIn("local-project-memory", cursor_after["mcpServers"])
        self.assertIn('model = "gpt-5"', (fake_home / ".codex" / "config.toml").read_text(encoding="utf-8"))

    def test_cursor_bubble_fallback_workbuddy_cleaning_and_skill_evolution(self) -> None:
        from backend.memory import evolve_skills
        from backend.memory.agent_scanners import _clean_user_prompt, _parse_cursor_vscdb, _project_from_path

        # 1. WorkBuddy & Codex prompt cleaning + timestamp/claw filtering
        wb_raw = (
            '<system-reminder data-role="user-context"><user_info>OS</user_info></system-reminder>\n'
            '<user_query>关闭ollama的开机自启</user_query>'
        )
        self.assertEqual(_clean_user_prompt(wb_raw), "关闭ollama的开机自启")
        codex_raw = "<environment_context><cwd>E:\\AI</cwd></environment_context>\n请排查打包脚本"
        self.assertEqual(_clean_user_prompt(codex_raw), "请排查打包脚本")
        self.assertEqual(_project_from_path(r"C:\Users\admin\WorkBuddy\2026-11-30-17-37-44"), "")
        self.assertEqual(_project_from_path("c-Users-admin-WorkBuddy-2026-11-03-11-33-28"), "")
        self.assertEqual(_project_from_path(r"C:\Users\admin\WorkBuddy\Claw"), "")
        self.assertEqual(_project_from_path(r"E:\UGit\SSV_AI_NPC_Demo\SSV"), "SSV")

        # 2. Cursor state.vscdb with empty fullConversationHeadersOnly and direct bubbleId:* rows
        vscdb = self.tmp_dir / "state.vscdb"
        conn = sqlite3.connect(str(vscdb))
        conn.execute(
            "CREATE TABLE composerHeaders (composerId TEXT PRIMARY KEY, workspaceId TEXT, createdAt INTEGER, lastUpdatedAt INTEGER, isArchived INTEGER, isSubagent INTEGER, recency INTEGER, checkpointAt INTEGER, subagentTypeName TEXT, value TEXT)"
        )
        conn.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value TEXT)")
        cid = "comp-123"
        hdr_val = json.dumps({
            "composerId": cid,
            "workspaceIdentifier": {"uri": {"fsPath": r"E:\UGit\SSV_AI_NPC_Demo\SSV"}},
        })
        conn.execute(
            "INSERT INTO composerHeaders VALUES (?, 'ws1', 1700000000000, 1700000005000, 0, 0, 1, 1, '', ?)",
            (cid, hdr_val),
        )
        conn.execute(
            "INSERT INTO cursorDiskKV VALUES (?, ?)",
            (f"composerData:{cid}", json.dumps({"composerId": cid, "name": "Chat", "fullConversationHeadersOnly": []})),
        )
        conn.execute(
            "INSERT INTO cursorDiskKV VALUES (?, ?)",
            (f"bubbleId:{cid}:b1", json.dumps({"type": 1, "text": "修复角色导出脚本", "createdAt": "2026-12-01T10:00:00Z"})),
        )
        conn.execute(
            "INSERT INTO cursorDiskKV VALUES (?, ?)",
            (f"bubbleId:{cid}:b2", json.dumps({"type": 2, "text": "已检查 FBX 骨骼导出", "toolFormerData": {"name": "edit_file"}, "createdAt": "2026-12-01T10:00:05Z"})),
        )
        conn.commit()
        conn.close()

        turns = _parse_cursor_vscdb(vscdb)
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["project_name"], "SSV")
        self.assertEqual(turns[0]["query"], "修复角色导出脚本")
        self.assertIn("edit_file", turns[0]["tools"])

        # 3. Skill distillation (offline fallback) + query rewrite recall + Claw purge
        for i in range(2):
            self.store.upsert_memory(
                layer="L1",
                kind="trace",
                source="cursor",
                project_name="SSV",
                title=f"UE5 编译步骤 {i}",
                content="关闭 UnrealEditor 后运行 Build.bat 编译 SSVEditor Win64 Development。",
                metadata={"tools": ["run_command", "edit_file"]},
                importance=0.7,
            )
        sk_res = evolve_skills(self.repo, self.store)
        self.assertTrue(sk_res["ok"])
        self.assertGreaterEqual(self.store.get_stats()["by_layer"]["Skill"], 1)

        hits = self.store.recall("请问之前 UE5 编译怎么处理？", limit=5)
        self.assertGreaterEqual(len(hits), 1)

        self.store.upsert_memory(layer="L1", kind="trace", source="workbuddy", project_name="Claw", content="claw test")
        self.assertEqual(self.store.delete_claw_memories(), 1)

    def test_dual_core_code_graph_fusion_and_bidirectional_l3_adr_sync(self) -> None:
        from backend.memory import CodeGraphEngine, parse_adr_sections, sync_l3_and_adr

        # Deterministic fake CBM engine to validate dual-core fusion without mutating host cache
        class _FakeCodeGraph(CodeGraphEngine):
            def __init__(self, repo):
                super().__init__(repo, binary_path="fake-cbm.exe")
                self.indexed: list[dict] = []
                self.adr_sections: dict[str, str] = {
                    "CUSTOM_NOTE": "保留手写自定义章节，不可被 set_sections 覆盖",
                }
                self.last_index_payload: dict | None = None

            def is_available(self) -> bool:
                return True

            def get_version(self) -> str:
                return "codebase-memory-mcp 0.12.1-test"

            def _run_cli(self, tool_name: str, payload=None, timeout=None, cli_args=None):
                p = payload or {}
                if tool_name == "index_repository":
                    self.last_index_payload = dict(p)
                    assert p.get("persistence") is False, "persistence must always be False"
                    entry = {
                        "name": "demo-repo",
                        "root_path": str(p["repo_path"]).replace("\\", "/"),
                        "nodes": 120,
                        "edges": 410,
                        "size_bytes": 102400,
                    }
                    self.indexed = [entry]
                    return {
                        "ok": True,
                        "data": {
                            "project": "demo-repo",
                            "nodes": 120,
                            "edges": 410,
                            "artifact_present": False,
                            "adr_present": True,
                            "status": "indexed",
                        },
                    }
                if tool_name == "list_projects":
                    return {"ok": True, "data": {"projects": list(self.indexed)}}
                if tool_name == "search_graph":
                    return {
                        "ok": True,
                        "data": {
                            "search_mode": "bm25",
                            "cols": ["qn", "label", "file", "lines", "rank"],
                            "rows": [
                                [
                                    "demo-repo.backend.memory.store.MemoryStore.recall",
                                    "Method",
                                    "backend/memory/store.py",
                                    "569-755",
                                    -42.0,
                                ]
                            ],
                        },
                    }
                if tool_name == "get_architecture":
                    return {
                        "ok": True,
                        "data": {
                            "total_nodes": 120,
                            "total_edges": 410,
                            "languages": {"cols": ["language", "files"], "rows": [["Python", 18], ["TypeScript", 9]]},
                            "packages": {"cols": ["name", "nodes", "fan_in", "fan_out"], "rows": [["memory", 45, 2, 5]]},
                            "entry_points": {"cols": ["qn", "file"], "rows": [["demo-repo.backend.main.main", "backend/main.py"]]},
                            "hotspots": {"cols": ["qn", "fan_in"], "rows": [["demo-repo.backend.memory.store.MemoryStore.recall", 12]]},
                            "routes": {"cols": ["method", "path", "handler"], "rows": [["POST", "/api/memory/recall", "recall"]]},
                        },
                    }
                if tool_name == "manage_adr":
                    mode = p.get("mode")
                    if mode == "get":
                        content = "\n\n".join(f"## {k}\n{v}" for k, v in self.adr_sections.items())
                        return {"ok": True, "data": {"content": content}}
                    if mode == "set_sections":
                        updates = p.get("section_updates") or {}
                        for k, v in updates.items():
                            self.adr_sections[k] = v
                        return {
                            "ok": True,
                            "data": {"status": "sections_updated", "sections_written": len(updates)},
                        }
                if tool_name == "trace_path":
                    return {
                        "ok": True,
                        "data": {"start": p.get("function_name"), "inbound": ["handle_mcp_request"], "outbound": ["_build_fts_query"]},
                    }
                return {"ok": False, "error": f"unexpected tool {tool_name}"}

        demo_repo_dir = self.tmp_dir / "DemoDualCore"
        demo_repo_dir.mkdir()
        cg = _FakeCodeGraph(self.repo)

        # Seed conversational decision memories in daily_report.db
        self.store.upsert_memory(
            layer="L1",
            kind="work_memory",
            source="cursor",
            project_name="DemoDualCore",
            title="工作需求：双核召回架构",
            content="采用 codebase-memory-mcp 图谱与 SQLite 决策记忆双路召回，原因：互补 AST 与对话上下文。",
            tags=["双核", "recall"],
            importance=0.8,
        )
        self.store.upsert_memory(
            layer="L2",
            kind="policy",
            source="claude_code",
            project_name="DemoDualCore",
            title="禁止全局 install 与仓库落盘图谱",
            content="始终保持 persistence=false，避免在业务仓库生成 .codebase-memory/graph.db.zst。",
            tags=["避坑", "ADR"],
            importance=0.85,
        )

        # 1. Index repo via MCP tool -> enforces persistence=false and syncs L3 <-> ADR
        idx_resp = handle_mcp_request(
            self.repo,
            self.store,
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "memory_index_codebase",
                    "arguments": {"repo_path": str(demo_repo_dir), "mode": "moderate"},
                },
            },
            code_graph=cg,
        )
        self.assertIsNotNone(idx_resp)
        self.assertFalse(idx_resp["result"]["isError"])
        self.assertFalse(cg.last_index_payload["persistence"])
        self.assertIn("STACK", cg.adr_sections)
        self.assertIn("ARCHITECTURE", cg.adr_sections)
        self.assertIn("PATTERNS", cg.adr_sections)
        self.assertIn("TRADEOFFS", cg.adr_sections)
        # Custom ADR section must remain untouched (set_sections preservation)
        self.assertEqual(cg.adr_sections["CUSTOM_NOTE"], "保留手写自定义章节，不可被 set_sections 覆盖")

        # 2. Dual-route memory_search returns BOTH dialogue memories AND live code graph symbols
        search_resp = handle_mcp_request(
            self.repo,
            self.store,
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "memory_search",
                    "arguments": {"query": "recall 双核", "project_name": "DemoDualCore"},
                },
            },
            code_graph=cg,
        )
        sc = search_resp["result"]["structuredContent"]
        self.assertGreaterEqual(sc["count"], 1)
        self.assertEqual(sc["code_count"], 1)
        self.assertEqual(sc["code_hits"][0]["symbol"], "MemoryStore.recall")
        self.assertIn("实时代码知识图谱命中", search_resp["result"]["content"][0]["text"])

        # 3. memory_get_project_context merges L3/L2/WorkMemory + live code hotspots/routes + ADR
        ctx_resp = handle_mcp_request(
            self.repo,
            self.store,
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {
                    "name": "memory_get_project_context",
                    "arguments": {"project_name": "DemoDualCore", "cwd": str(demo_repo_dir)},
                },
            },
            code_graph=cg,
        )
        ctx_text = ctx_resp["result"]["content"][0]["text"]
        self.assertIn("实时代码知识图谱概览", ctx_text)
        self.assertIn("MemoryStore.recall", ctx_text)
        self.assertIn("ADR", ctx_text)

        # 4. Evolve L3 with code_graph fuses code facts into L3 and pushes back to ADR idempotently
        evo_l3 = evolve_l3_world_models(self.repo, self.store, code_graph=cg)
        self.assertIn("DemoDualCore", evo_l3["updated_projects"])
        self.assertIn("DemoDualCore", evo_l3["adr_synced_projects"])

        # 5. memory_manage_adr set_sections + parse_adr_sections + memory_code_trace
        adr_resp = handle_mcp_request(
            self.repo,
            self.store,
            {
                "jsonrpc": "2.0",
                "id": 13,
                "method": "tools/call",
                "params": {
                    "name": "memory_manage_adr",
                    "arguments": {
                        "mode": "set_sections",
                        "project_name": "DemoDualCore",
                        "section_updates": {"PURPOSE": "双核代码与决策记忆统一底座"},
                    },
                },
            },
            code_graph=cg,
        )
        self.assertFalse(adr_resp["result"]["isError"])
        parsed = parse_adr_sections(cg.get_adr(project_name="DemoDualCore")["content"])
        self.assertEqual(parsed["PURPOSE"], "双核代码与决策记忆统一底座")
        self.assertEqual(parsed["CUSTOM_NOTE"], "保留手写自定义章节，不可被 set_sections 覆盖")

        trace_resp = handle_mcp_request(
            self.repo,
            self.store,
            {
                "jsonrpc": "2.0",
                "id": 14,
                "method": "tools/call",
                "params": {
                    "name": "memory_code_trace",
                    "arguments": {"function_name": "recall", "project_name": "DemoDualCore"},
                },
            },
            code_graph=cg,
        )
        self.assertFalse(trace_resp["result"]["isError"])
        self.assertIn("handle_mcp_request", trace_resp["result"]["content"][0]["text"])

        # 6. Verify tools/list advertises all 8 dual-core tools
        tools_resp = handle_mcp_request(
            self.repo,
            self.store,
            {"jsonrpc": "2.0", "id": 15, "method": "tools/list", "params": {}},
            code_graph=cg,
        )
        names = [t["name"] for t in tools_resp["result"]["tools"]]
        for expected in (
            "memory_search",
            "memory_get_project_context",
            "memory_add",
            "memory_list_projects",
            "memory_sync_agents",
            "memory_index_codebase",
            "memory_code_trace",
            "memory_manage_adr",
        ):
            self.assertIn(expected, names)

        # 7. Verify bidirectional sync helper returns clean summary
        sync_res = sync_l3_and_adr(self.repo, self.store, project_name="DemoDualCore", code_graph=cg)
        self.assertTrue(sync_res["ok"])
        self.assertEqual(sync_res["count"], 1)

    def test_cursor_ordering_wal_and_other_scanner_fixes(self) -> None:
        from backend.memory.agent_scanners import (
            _clean_user_prompt,
            _file_change_signature,
            _parse_claude_code_file,
            _parse_codex_file,
            _parse_cursor_vscdb,
            _parse_opencode_db,
            _parse_workbuddy_file,
        )

        # 1. Cursor: newest composer must NOT be truncated by older composers, and >120 bubbles must keep latest
        vscdb = self.tmp_dir / "cursor_order.vscdb"
        conn = sqlite3.connect(str(vscdb))
        conn.execute(
            "CREATE TABLE composerHeaders (composerId TEXT PRIMARY KEY, workspaceId TEXT, createdAt INTEGER, lastUpdatedAt INTEGER, isArchived INTEGER, isSubagent INTEGER, recency INTEGER, checkpointAt INTEGER, subagentTypeName TEXT, value TEXT)"
        )
        conn.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value TEXT)")

        # Older composer with 35 turns (70 bubbles)
        old_cid = "comp-old"
        conn.execute(
            "INSERT INTO composerHeaders VALUES (?, 'ws1', 1700000000000, 1700000100000, 0, 0, 1, 1, '', ?)",
            (old_cid, json.dumps({"composerId": old_cid, "workspaceIdentifier": {"uri": {"fsPath": r"E:\Proj\OldProj"}}})),
        )
        conn.execute(
            "INSERT INTO cursorDiskKV VALUES (?, ?)",
            (f"composerData:{old_cid}", json.dumps({"composerId": old_cid, "fullConversationHeadersOnly": []})),
        )
        for i in range(35):
            conn.execute(
                "INSERT INTO cursorDiskKV VALUES (?, ?)",
                (f"bubbleId:{old_cid}:u{i:03d}", json.dumps({"type": 1, "text": f"旧会话问题 {i}", "createdAt": 1700000000000 + i * 2000})),
            )
            conn.execute(
                "INSERT INTO cursorDiskKV VALUES (?, ?)",
                (f"bubbleId:{old_cid}:a{i:03d}", json.dumps({"type": 2, "text": f"旧会话回答 {i}", "createdAt": 1700000000000 + i * 2000 + 1000})),
            )

        # Newest composer with 130 bubbles (>120) so DESC LIMIT 300 keeps the newest turn
        new_cid = "comp-new"
        conn.execute(
            "INSERT INTO composerHeaders VALUES (?, 'ws1', 1796600000000, 1796630000000, 0, 0, 2, 1, '', ?)",
            (new_cid, json.dumps({"composerId": new_cid, "workspaceIdentifier": {"uri": {"fsPath": r"E:\Proj\NewProj"}}})),
        )
        conn.execute(
            "INSERT INTO cursorDiskKV VALUES (?, ?)",
            (f"composerData:{new_cid}", json.dumps({"composerId": new_cid, "fullConversationHeadersOnly": []})),
        )
        for i in range(65):
            conn.execute(
                "INSERT INTO cursorDiskKV VALUES (?, ?)",
                (f"bubbleId:{new_cid}:u{i:03d}", json.dumps({"type": 1, "text": f"最新会话问题 {i}", "createdAt": 1796600000000 + i * 2000})),
            )
            conn.execute(
                "INSERT INTO cursorDiskKV VALUES (?, ?)",
                (f"bubbleId:{new_cid}:a{i:03d}", json.dumps({"type": 2, "text": f"最新会话回答 {i}", "createdAt": 1796600000000 + i * 2000 + 1000})),
            )
        conn.commit()
        conn.close()

        turns = _parse_cursor_vscdb(vscdb, max_turns=30)
        self.assertEqual(len(turns), 30)
        self.assertEqual(turns[-1]["project_name"], "NewProj")
        self.assertEqual(turns[-1]["query"], "最新会话问题 64")
        self.assertTrue(all(turns[i]["ts"] <= turns[i + 1]["ts"] for i in range(len(turns) - 1)))

        # 2. WAL change signature must detect -wal writes even when main DB stat is unchanged
        sig_before = _file_change_signature(vscdb)
        wal_path = vscdb.with_name(f"{vscdb.name}-wal")
        wal_path.write_bytes(b"fake-wal-delta-payload" * 16)
        sig_after = _file_change_signature(vscdb)
        self.assertGreater(sig_after[1], sig_before[1])

        # 3. Prompt cleaning: Codex approval prompt, AGENTS.md header, WorkBuddy stop hook & runtime_context
        self.assertEqual(
            _clean_user_prompt("The following is the Codex agent history whose request action you are assessing.\n>>> DATA"),
            "",
        )
        self.assertEqual(
            _clean_user_prompt("# AGENTS.md instructions\n\n<INSTRUCTIONS>rules</INSTRUCTIONS>\n修复图片预览"),
            "修复图片预览",
        )
        self.assertEqual(_clean_user_prompt("Ran 1 stop hook\nStop hook failed\nno"), "")
        self.assertEqual(
            _clean_user_prompt("<runtime_context>ctx</runtime_context>\n<conversation_history_summary>sum</conversation_history_summary>\n真实问题"),
            "真实问题",
        )

        # 4. Codex multi-turn split without task_complete + tool extraction
        codex_file = self.tmp_dir / "codex_rollout.jsonl"
        codex_rows = [
            {"type": "session_meta", "timestamp": "2026-12-07T03:00:00Z", "payload": {"session_id": "s1", "cwd": r"E:\AI\DemoApp"}},
            {"type": "response_item", "timestamp": "2026-12-07T03:00:01Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "第一轮真实提问"}]}},
            {"type": "response_item", "timestamp": "2026-12-07T03:00:02Z", "payload": {"type": "function_call", "name": "exec_command"}},
            {"type": "response_item", "timestamp": "2026-12-07T03:00:03Z", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "第一轮回答完成"}]}},
            {"type": "response_item", "timestamp": "2026-12-07T03:00:10Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "第二轮真实提问"}]}},
            {"type": "response_item", "timestamp": "2026-12-07T03:00:12Z", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "第二轮回答完成"}]}},
        ]
        codex_file.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in codex_rows), encoding="utf-8")
        c_turns = _parse_codex_file(codex_file)
        self.assertEqual(len(c_turns), 2)
        self.assertEqual(c_turns[0]["tools"], ["exec_command"])
        self.assertEqual(c_turns[1]["query"], "第二轮真实提问")

        # 5. Claude Code isMeta filtering and cwd project backfill
        cc_dir = self.tmp_dir / "E--AI-my-cool-app"
        cc_dir.mkdir()
        cc_file = cc_dir / "cc.jsonl"
        cc_rows = [
            {"type": "user", "isMeta": True, "uuid": "m0", "timestamp": "2026-12-07T03:00:00Z", "message": {"content": "meta instruction"}},
            {"type": "user", "uuid": "u1", "timestamp": "2026-12-07T03:00:01Z", "message": {"content": "修复导入路径"}},
            {"type": "assistant", "cwd": r"E:\AI\my-cool-app", "timestamp": "2026-12-07T03:00:05Z", "message": {"content": [{"type": "text", "text": "已修复"}]}},
        ]
        cc_file.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in cc_rows), encoding="utf-8")
        cc_turns = _parse_claude_code_file(cc_file)
        self.assertEqual(len(cc_turns), 1)
        self.assertEqual(cc_turns[0]["project_name"], "my-cool-app")
        self.assertEqual(cc_turns[0]["query"], "修复导入路径")

        # 6. WorkBuddy filters stop hook noise and extracts tool_use
        wb_file = self.tmp_dir / "wb.jsonl"
        wb_rows = [
            {"role": "user", "timestamp": "2026-12-07T03:00:00Z", "content": "Ran 1 stop hook\nStop hook failed"},
            {"role": "user", "timestamp": "2026-12-07T03:00:01Z", "content": "排查后台内存占用"},
            {"role": "assistant", "timestamp": "2026-12-07T03:00:05Z", "content": [{"type": "tool_use", "name": "read_file"}, {"type": "text", "text": "已定位泄漏点"}]},
        ]
        wb_file.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in wb_rows), encoding="utf-8")
        wb_turns = _parse_workbuddy_file(wb_file)
        self.assertEqual(len(wb_turns), 1)
        self.assertEqual(wb_turns[0]["query"], "排查后台内存占用")
        self.assertEqual(wb_turns[0]["tools"], ["read_file"])

        # 7. OpenCode interleaved sessions sorted by timestamp + session directory + part fallback
        oc_db = self.tmp_dir / "opencode.db"
        oc = sqlite3.connect(str(oc_db))
        oc.execute("CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT)")
        oc.execute("CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, data TEXT, time_created INTEGER)")
        oc.execute("CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT, data TEXT)")
        oc.execute("INSERT INTO session VALUES ('sa', ?)", (r"E:\AI\ProjA",))
        oc.execute("INSERT INTO session VALUES ('sb', ?)", (r"E:\AI\ProjB",))
        # sa starts earlier, sb has a turn in middle, sa gets newest turn
        oc.execute("INSERT INTO message VALUES ('m1', 'sa', ?, 1700000001000)", (json.dumps({"role": "user"}),))
        oc.execute("INSERT INTO part VALUES ('p1', 'm1', ?)", (json.dumps({"type": "text", "text": "ProjA 第一问"}),))
        oc.execute("INSERT INTO message VALUES ('m2', 'sa', ?, 1700000002000)", (json.dumps({"role": "assistant", "text": "ProjA 第一答"}),))
        oc.execute("INSERT INTO message VALUES ('m3', 'sb', ?, 1700000003000)", (json.dumps({"role": "user", "text": "ProjB 问题"}),))
        oc.execute("INSERT INTO message VALUES ('m4', 'sb', ?, 1700000004000)", (json.dumps({"role": "assistant", "text": "ProjB 回答"}),))
        oc.execute("INSERT INTO message VALUES ('m5', 'sa', ?, 1700000005000)", (json.dumps({"role": "user", "text": "ProjA 最新问题"}),))
        oc.execute("INSERT INTO message VALUES ('m6', 'sa', ?, 1700000006000)", (json.dumps({"role": "assistant", "text": "ProjA 最新回答"}),))
        oc.commit()
        oc.close()
        oc_turns = _parse_opencode_db(oc_db, max_turns=2)
        self.assertEqual(len(oc_turns), 2)
        self.assertEqual(oc_turns[-1]["project_name"], "ProjA")
        self.assertEqual(oc_turns[-1]["query"], "ProjA 最新问题")


if __name__ == "__main__":
    unittest.main()
