"""Unit and integration tests for Local Daily Report Assistant."""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend.ai.report_generator import export_report_to_dir, generate_report_sync
from backend.ai.summarizer import summarize_window_slice
from backend.db.repository import Repository
from backend.main import AppRuntime
from backend.ocr.client import IndraOcrClient
from backend.scheduler.runner import ReportScheduler, compute_job_period


class MockOpenAIServer:
    """Local mock OpenAI-compatible server for deterministic LLM testing."""

    def __init__(self):
        self.requests: list[dict] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                parent.requests.append(body)
                stream = bool(body.get("stream", False))
                prompt_text = json.dumps(body.get("messages", []), ensure_ascii=False)

                if "严格输出 JSON" in prompt_text:
                    content = json.dumps(
                        {
                            "summary": "正在 VS Code 中开发本地日报助手的采集模块与单元测试。",
                            "category": "开发",
                            "keywords": ["日报助手", "VS Code", "单元测试"],
                        },
                        ensure_ascii=False,
                    )
                else:
                    content = "# 今日工作成果\n\n1. 完成本地日报助手核心模块开发与联调。\n2. 通过自动化测试验证定时导出。\n"

                if not stream:
                    raw = json.dumps(
                        {"choices": [{"message": {"role": "assistant", "content": content}}]},
                        ensure_ascii=False,
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for chunk in (content[:20], content[20:]):
                        evt = f"data: {json.dumps({'choices': [{'delta': {'content': chunk}}]}, ensure_ascii=False)}\n\n"
                        self.wfile.write(evt.encode("utf-8"))
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def start(self):
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class DailyReportTestSuite(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test.db"
        self.repo = Repository(self.db_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_heartbeat_merge_afk_and_analytics(self):
        base = dt.datetime(2026, 11, 30, 10, 0, 0).timestamp()
        # 5 consecutive 1-second heartbeats in VS Code should merge into 1 row
        id1 = self.repo.record_window_heartbeat(base + 1, "Code.exe", "VS Code", "", "server.py", False)
        id2 = self.repo.record_window_heartbeat(base + 2, "Code.exe", "VS Code", "", "server.py", False)
        id3 = self.repo.record_window_heartbeat(base + 3, "Code.exe", "VS Code", "", "server.py", False)
        self.assertEqual(id1, id2)
        self.assertEqual(id2, id3)

        # Switch to Chrome -> new event
        id4 = self.repo.record_window_heartbeat(base + 4, "chrome.exe", "谷歌浏览器", "", "GitHub PR", False)
        self.assertNotEqual(id3, id4)

        # Sleep jump > 15s -> must NOT merge with previous Chrome row
        id5 = self.repo.record_window_heartbeat(base + 60, "chrome.exe", "谷歌浏览器", "", "GitHub PR", False)
        self.assertNotEqual(id4, id5)

        # AFK event
        self.repo.record_window_heartbeat(base + 62, "chrome.exe", "谷歌浏览器", "", "GitHub PR", True)

        analytics = self.repo.get_apps_analytics("2026-11-30", "2026-11-30")
        self.assertEqual(analytics["kpis"]["total_apps"], 2)
        self.assertGreaterEqual(analytics["kpis"]["app_switches"], 1)
        self.assertGreater(len(analytics["period_flow"]["links"]), 0)

    def test_privacy_blacklist_and_redaction(self):
        self.assertTrue(self.repo.is_window_blocked("1password.exe", "Vault"))
        self.assertTrue(self.repo.is_window_blocked("chrome.exe", "Google - InPrivate 无痕窗口"))
        self.assertFalse(self.repo.is_window_blocked("Code.exe", "main.py"))

        raw = "联系 13812345678，密钥 sk-1234567890abcdefghij"
        redacted = self.repo.redact_text(raw)
        self.assertNotIn("13812345678", redacted)
        self.assertNotIn("sk-1234567890abcdefghij", redacted)
        self.assertIn("[手机号已脱敏]", redacted)
        self.assertIn("[API_KEY已脱敏]", redacted)

    def test_llm_summarizer_report_and_scheduler_export(self):
        mock = MockOpenAIServer()
        mock.start()
        try:
            self.repo.update_settings(
                {
                    "llm": {
                        "profiles": [
                            {
                                "id": "mock",
                                "name": "Mock",
                                "base_url": mock.base_url,
                                "api_key": "",
                                "model": "mock-model",
                                "temperature": 0.2,
                                "max_tokens": 512,
                                "timeout_sec": 15,
                            }
                        ],
                        "summary_profile_id": "mock",
                        "report_profile_id": "mock",
                    }
                }
            )
            now_dt = dt.datetime(2026, 11, 30, 18, 5, 0)
            t0 = dt.datetime(2026, 11, 30, 14, 0, 0).timestamp()
            for offset in range(1, 20):
                self.repo.record_window_heartbeat(t0 + offset, "Code.exe", "VS Code", "", "app.py", False)
            self.repo.save_ocr_snapshot(t0 + 10, "Code.exe", "VS Code", "app.py", "def run_server(): pass", "abc123", 120)

            seg = summarize_window_slice(self.repo, t0, t0 + 30)
            self.assertIsNotNone(seg)
            self.assertEqual(seg["summary_status"], "llm")
            self.assertEqual(seg["category"], "开发")

            # Scheduled job check & atomic export
            out_dir = Path(self.tmpdir.name) / "scheduled_out"
            job = self.repo.create_scheduled_job(
                {
                    "name": "测试自动日报",
                    "report_type": "daily",
                    "schedule_kind": "daily",
                    "run_time": "18:00",
                    "output_dir": str(out_dir),
                    "filename_pattern": "{type}_{date}.md",
                }
            )
            is_due, run_key, _, _ = compute_job_period(job, now_dt)
            self.assertTrue(is_due)
            self.assertEqual(run_key, "2026-11-30")

            sched = ReportScheduler(self.repo)
            runs = sched.check_due_jobs(now=now_dt)
            self.assertEqual(len(runs), 1)
            self.assertTrue(runs[0]["ok"])
            exported_file = Path(runs[0]["output_path"])
            self.assertTrue(exported_file.is_file())
            self.assertIn("今日工作成果", exported_file.read_text(encoding="utf-8"))

            # Running check_due_jobs again same day must not duplicate
            runs2 = sched.check_due_jobs(now=now_dt)
            self.assertEqual(len(runs2), 0)
        finally:
            mock.stop()

    def test_indra_ocr_worker_real_inference(self):
        py_exe = Path(r"D:\indra-ocr-tool\runtime\python.exe")
        model_dir = Path(r"D:\indra-ocr-tool\models")
        if not py_exe.is_file() or not model_dir.is_dir():
            self.skipTest("D:\\indra-ocr-tool not present")

        # Render synthetic BGRA image with English/number text using cv2 (available in indra-ocr runtime)
        import cv2
        import numpy as np

        img = np.full((180, 560, 3), 255, dtype=np.uint8)
        cv2.putText(img, "DAILY REPORT 2026", (28, 110), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (20, 20, 20), 3, cv2.LINE_AA)
        bgra = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)

        client = IndraOcrClient(str(py_exe), str(model_dir))
        try:
            res = client.recognize_bgra(560, 180, bgra.tobytes())
            self.assertTrue(res.ok, res.error)
            self.assertIn("2026", res.text)
        finally:
            client.shutdown()

    def test_http_api_smoke(self):
        rt = AppRuntime(db_path=self.db_path, port=19765, enable_collector=False, enable_scheduler=False)
        url = rt.start()
        try:
            with urllib.request.urlopen(f"{url}/api/templates", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(data["items"]), 9)
            with urllib.request.urlopen(f"{url}/api/dashboard/today", timeout=5) as resp:
                dash = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(dash["slot_series"]), 3)
        finally:
            rt.stop()


if __name__ == "__main__":
    unittest.main()
