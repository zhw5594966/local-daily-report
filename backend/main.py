"""Runtime orchestrator and headless CLI entrypoint for Local Daily Report Assistant."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import time
import webbrowser
from pathlib import Path
from typing import Callable

from backend.ai.summarizer import summarize_window_slice
from backend.api.server import ApiContext, LocalApiServer
from backend.collectors.pipeline import CollectorService
from backend.config import DEFAULT_HOST, DEFAULT_PORT, default_db_path, default_frontend_dist
from backend.db.repository import Repository
from backend.memory import CodeGraphEngine, MemoryStore, MemorySyncService
from backend.ocr.client import IndraOcrClient
from backend.scheduler.runner import ReportScheduler


class AppRuntime:
    """Owns all background services (DB, OCR worker, Collector, Scheduler, HTTP API)."""

    def __init__(
        self,
        db_path: Path | None = None,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        enable_collector: bool = True,
        enable_scheduler: bool = True,
        frontend_dist: Path | None = None,
        on_notify: Callable[[str, str], None] | None = None,
        pick_folder_callback: Callable[[str], str] | None = None,
    ):
        self.repo = Repository(db_path or default_db_path())
        ocr_cfg = self.repo.get_setting("ocr", {})
        self.ocr_client = IndraOcrClient(
            python_exe=str(ocr_cfg.get("python_exe", r"D:\indra-ocr-tool\runtime\python.exe")),
            model_dir=str(ocr_cfg.get("model_dir", r"D:\indra-ocr-tool\models")),
        )
        self.collector = CollectorService(
            repo=self.repo,
            ocr_client=self.ocr_client,
            segment_summarizer=lambda s, e: summarize_window_slice(self.repo, s, e),
        )
        self.scheduler = ReportScheduler(repo=self.repo, on_notify=on_notify)
        self.memory_store = MemoryStore(self.repo)
        self.memory_sync = MemorySyncService(self.repo, self.memory_store)
        self.code_graph = CodeGraphEngine(self.repo)
        self.api_ctx = ApiContext(
            repo=self.repo,
            collector=self.collector,
            scheduler=self.scheduler,
            ocr_client=self.ocr_client,
            frontend_dist=frontend_dist or default_frontend_dist(),
            pick_folder_callback=pick_folder_callback,
            memory_store=self.memory_store,
            memory_sync=self.memory_sync,
            code_graph=self.code_graph,
        )
        self.server = LocalApiServer(self.api_ctx, host=host, port=port)
        self.enable_collector = enable_collector
        self.enable_scheduler = enable_scheduler
        self.actual_port = port

    @property
    def url(self) -> str:
        return f"http://{self.server.host}:{self.actual_port}"

    def start(self) -> str:
        self.actual_port = self.server.start()
        if self.enable_collector:
            self.collector.start()
        if self.enable_scheduler:
            self.scheduler.start()
        self.memory_sync.start()
        return self.url

    def stop(self) -> None:
        self.memory_sync.stop()
        self.scheduler.stop()
        self.collector.stop()
        self.server.stop()


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="本地日报助手后端服务")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--db", default="")
    parser.add_argument("--no-collector", action="store_true")
    parser.add_argument("--open-browser", action="store_true")
    args = parser.parse_args()

    rt = AppRuntime(
        db_path=Path(args.db) if args.db else None,
        host=args.host,
        port=args.port,
        enable_collector=not args.no_collector,
    )
    url = rt.start()
    print(f"本地日报助手服务已启动: {url}", flush=True)
    if args.open_browser:
        webbrowser.open(url)

    stopping = False

    def _handle_sig(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)
    try:
        while not stopping:
            time.sleep(0.5)
    finally:
        rt.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
