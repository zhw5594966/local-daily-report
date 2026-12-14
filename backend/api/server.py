"""Local ThreadingHTTPServer providing REST/SSE APIs and static SPA hosting."""

from __future__ import annotations

import datetime as dt
import json
import mimetypes
import os
import re
import socket
import sys
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from backend.ai.llm_client import test_connection
from backend.ai.report_generator import (
    ai_generate_template,
    export_report_to_dir,
    generate_report_sync,
    stream_generate_report,
)
from backend.ai.summarizer import (
    backfill_fallback_segments,
    extract_todos_from_day,
    refresh_daily_digest,
    stream_timeline_chat,
)
from backend.config import APP_SLUG, default_frontend_dist, project_root
from backend.db.repository import Repository
from backend.memory import (
    CodeGraphEngine,
    MemoryStore,
    MemorySyncService,
    connect_agent_bridge,
    detect_local_sources,
    disconnect_agent_bridge,
    import_legacy_memmy_db,
    ingest_external_turn,
    list_agent_bridges,
    run_full_evolution_cycle,
    sync_l3_and_adr,
)
from backend.memory.mcp_server import handle_mcp_request


def set_windows_autostart(enabled: bool) -> dict[str, Any]:
    if os.name != "nt":
        return {"ok": False, "error": "仅支持 Windows 平台"}
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    launcher = Path(sys.executable) if getattr(sys, "frozen", False) else project_root() / "启动日报助手.bat"
    cmd = f'"{launcher}" --minimized'
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_SLUG, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_SLUG)
                except FileNotFoundError:
                    pass
        return {"ok": True, "enabled": enabled}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _format_clipboard_logs(segments: list[dict[str, Any]], range_key: str) -> str:
    now = time.time()
    cutoff = 0.0
    if range_key == "30m":
        cutoff = now - 1800
    elif range_key == "1h":
        cutoff = now - 3600
    elif range_key == "2h":
        cutoff = now - 7200

    filtered = [s for s in reversed(segments) if float(s["end_ts"]) >= cutoff]
    if not filtered:
        return "该时间段暂无活动记录。"
    lines = []
    for s in filtered:
        t1 = dt.datetime.fromtimestamp(float(s["start_ts"])).strftime("%H:%M")
        t2 = dt.datetime.fromtimestamp(float(s["end_ts"])).strftime("%H:%M")
        lines.append(f"[{t1}-{t2}] ({s['category']} · {s['primary_app']}) {s['summary']}")
    return "\n".join(lines)


def _format_timeline_markdown(date_key: str, data: dict[str, Any]) -> str:
    lines = [
        f"# {date_key} 记忆时间线",
        "",
        f"- 记录条数：{data['record_count']}",
        f"- 专注时长：{data['focus_hours']} 小时",
        f"- 活跃时段：{data['active_span']}",
        "",
        "## 活动明细",
        "",
    ]
    for s in reversed(data["segments"]):
        t1 = dt.datetime.fromtimestamp(float(s["start_ts"])).strftime("%H:%M:%S")
        t2 = dt.datetime.fromtimestamp(float(s["end_ts"])).strftime("%H:%M:%S")
        lines.append(f"- **{t1} — {t2}** `[{s['category']}]` `{s['primary_app']}`：{s['summary']}")
    return "\n".join(lines) + "\n"


def _compute_period_dates(period: str, start_q: str, end_q: str) -> tuple[str, str]:
    today = dt.date.today()
    if period == "custom" and start_q and end_q:
        return start_q[:10], end_q[:10]
    if period == "week":
        monday = today - dt.timedelta(days=today.weekday())
        return monday.strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")
    if period == "month":
        first = today.replace(day=1)
        return first.strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")
    t_str = today.strftime("%Y-%m-%d")
    return t_str, t_str


class ApiContext:
    def __init__(
        self,
        repo: Repository,
        collector,
        scheduler,
        ocr_client,
        frontend_dist: Path | None = None,
        pick_folder_callback: Callable[[str], str] | None = None,
        memory_store: MemoryStore | None = None,
        memory_sync: MemorySyncService | None = None,
        code_graph: CodeGraphEngine | None = None,
    ):
        self.repo = repo
        self.collector = collector
        self.scheduler = scheduler
        self.ocr_client = ocr_client
        self.frontend_dist = frontend_dist or default_frontend_dist()
        self.pick_folder_callback = pick_folder_callback
        self.memory_store = memory_store or MemoryStore(repo)
        self.memory_sync = memory_sync or MemorySyncService(repo, self.memory_store)
        self.code_graph = code_graph or CodeGraphEngine(repo)


class LocalApiServer:
    """Embedded local HTTP API + SPA file server."""

    def __init__(self, ctx: ApiContext, host: str = "127.0.0.1", port: int = 18765):
        self.ctx = ctx
        self.host = host
        self.port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> int:
        chosen_port = self.port
        for cand in range(self.port, self.port + 20):
            try:
                httpd = _make_http_server(self.host, cand, self.ctx)
                self._httpd = httpd
                chosen_port = int(httpd.server_address[1])
                break
            except OSError:
                continue
        if self._httpd is None:
            raise RuntimeError(f"无法在端口范围 {self.port}-{self.port + 19} 启动本地服务")
        self.port = chosen_port
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="LocalApiServer", daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


def _make_http_server(host: str, port: int, ctx: ApiContext) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args) -> None:
            # Suppress noisy default stderr request logs
            return

        def _cors_headers(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

        def _send_json(self, status: int, data: Any) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, status: int, body: bytes, content_type: str, download_name: str = "") -> None:
            self.send_response(status)
            self._cors_headers()
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if download_name:
                quoted = urllib.parse.quote(download_name)
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quoted}")
            self.end_headers()
            self.wfile.write(body)

        def _start_sse(self) -> None:
            self.send_response(HTTPStatus.OK)
            self._cors_headers()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

        def _sse_send(self, payload: dict[str, Any]) -> None:
            msg = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
            self.wfile.write(msg)
            self.wfile.flush()

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self._cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def do_PATCH(self) -> None:
            self._dispatch("PATCH")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

        def _serve_static(self, path: str) -> None:
            dist = ctx.frontend_dist
            if not dist.is_dir():
                html = (
                    "<html><body style='font-family:sans-serif;padding:40px'>"
                    "<h2>本地日报助手后端运行正常</h2>"
                    "<p>前端尚未构建，请运行前端构建脚本或在开发模式访问 Vite 地址。</p>"
                    "</body></html>"
                ).encode("utf-8")
                self._send_bytes(200, html, "text/html; charset=utf-8")
                return

            rel = path.lstrip("/") or "index.html"
            candidate = (dist / rel).resolve()
            if not str(candidate).startswith(str(dist.resolve())) or not candidate.is_file():
                candidate = dist / "index.html"
            if not candidate.is_file():
                self._send_json(404, {"error": "前端文件不存在"})
                return

            ctype, _ = mimetypes.guess_type(str(candidate))
            if not ctype:
                ctype = "application/octet-stream"
            elif ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self._send_bytes(200, candidate.read_bytes(), ctype)

        def _dispatch(self, method: str) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}

            if not path.startswith("/api/"):
                if method == "GET":
                    self._serve_static(path)
                else:
                    self._send_json(404, {"error": "Not found"})
                return

            try:
                self._handle_api(method, path, qs)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def _handle_api(self, method: str, path: str, qs: dict[str, str]) -> None:
            repo = ctx.repo

            # ---- Status & Collector ----
            if method == "GET" and path == "/api/status":
                self._send_json(200, ctx.collector.get_status())
                return
            if method == "POST" and path == "/api/capture/toggle":
                body = self._read_json()
                paused = body.get("paused")
                if paused is None:
                    paused = not ctx.collector.is_paused()
                ctx.collector.set_paused(bool(paused))
                self._send_json(200, {"paused": ctx.collector.is_paused()})
                return
            if method == "POST" and path == "/api/capture/trigger-now":
                res = ctx.collector.trigger_ocr_now(force=True)
                self._send_json(200, res)
                return
            if method == "POST" and path == "/api/capture/flush-segment":
                seg = ctx.collector.flush_segment_now()
                self._send_json(200, {"ok": True, "segment": seg})
                return

            # ---- Dashboard (Today) ----
            if method == "GET" and path == "/api/dashboard/today":
                self._send_json(200, repo.get_today_dashboard(qs.get("date")))
                return
            if method == "POST" and path == "/api/dashboard/today/refresh-summary":
                body = self._read_json()
                date_key = body.get("date") or dt.date.today().strftime("%Y-%m-%d")
                digest = refresh_daily_digest(repo, date_key)
                self._send_json(200, {"ok": True, "digest": digest, "dashboard": repo.get_today_dashboard(date_key)})
                return

            # ---- Timeline ----
            if method == "GET" and path == "/api/timeline":
                date_key = qs.get("date") or dt.date.today().strftime("%Y-%m-%d")
                data = repo.get_timeline_summary(date_key, query=qs.get("q", ""), category=qs.get("category", ""))
                digest = repo.get_daily_digest(date_key)
                if digest and digest.get("word_cloud"):
                    data["word_cloud"] = digest["word_cloud"]
                self._send_json(200, data)
                return
            if method == "POST" and path == "/api/timeline/segments":
                body = self._read_json()
                summary = str(body.get("summary", "")).strip()
                if not summary:
                    raise ValueError("记录内容不能为空")
                date_key = str(body.get("date_key") or dt.date.today().strftime("%Y-%m-%d"))
                start_str = str(body.get("start_time") or dt.datetime.now().strftime("%H:%M"))
                end_str = str(body.get("end_time") or start_str)
                s_dt = dt.datetime.strptime(f"{date_key} {start_str[:5]}", "%Y-%m-%d %H:%M")
                e_dt = dt.datetime.strptime(f"{date_key} {end_str[:5]}", "%Y-%m-%d %H:%M")
                if e_dt <= s_dt:
                    e_dt = s_dt + dt.timedelta(minutes=15)
                seg = repo.create_activity_segment(
                    start_ts=s_dt.timestamp(),
                    end_ts=e_dt.timestamp(),
                    primary_app=str(body.get("primary_app") or "手动记录"),
                    category=str(body.get("category") or "开发"),
                    summary=summary,
                    keywords=body.get("keywords") or [],
                    source="manual",
                    summary_status="edited",
                )
                self._send_json(201, seg)
                return
            m_seg = re.fullmatch(r"/api/timeline/segments/(\d+)", path)
            if m_seg:
                seg_id = int(m_seg.group(1))
                if method == "PATCH":
                    body = self._read_json()
                    if "summary" in body:
                        body.setdefault("summary_status", "edited")
                    updated = repo.update_segment(seg_id, body)
                    if not updated:
                        self._send_json(404, {"error": "记录不存在"})
                        return
                    self._send_json(200, updated)
                    return
                if method == "DELETE":
                    ok = repo.delete_segment(seg_id)
                    self._send_json(200, {"ok": ok})
                    return
            if method == "POST" and path == "/api/timeline/backfill":
                body = self._read_json()
                self._send_json(200, backfill_fallback_segments(repo, body.get("date")))
                return
            if method == "POST" and path == "/api/timeline/replace":
                body = self._read_json()
                count = repo.replace_text_in_segments(
                    find_text=str(body.get("find_text", "")),
                    replace_with=str(body.get("replace_with", "")),
                    date_key=body.get("date") or None,
                    save_rule=bool(body.get("save_rule", False)),
                )
                self._send_json(200, {"ok": True, "updated_count": count})
                return
            if method == "GET" and path == "/api/timeline/clipboard":
                date_key = qs.get("date") or dt.date.today().strftime("%Y-%m-%d")
                rng = qs.get("range", "today")
                segs = repo.list_segments_by_date(date_key)
                self._send_json(200, {"text": _format_clipboard_logs(segs, rng)})
                return
            if method == "GET" and path == "/api/timeline/wordcloud":
                date_key = qs.get("date") or dt.date.today().strftime("%Y-%m-%d")
                if qs.get("refresh") == "1":
                    digest = refresh_daily_digest(repo, date_key)
                    self._send_json(200, {"word_cloud": digest.get("word_cloud", [])})
                    return
                digest = repo.get_daily_digest(date_key)
                if digest and digest.get("word_cloud"):
                    self._send_json(200, {"word_cloud": digest["word_cloud"]})
                else:
                    tl = repo.get_timeline_summary(date_key)
                    self._send_json(200, {"word_cloud": tl["word_cloud"]})
                return
            if method == "POST" and path == "/api/timeline/chat":
                body = self._read_json()
                date_key = str(body.get("date") or dt.date.today().strftime("%Y-%m-%d"))
                question = str(body.get("question") or "").strip()
                if not question:
                    raise ValueError("提问内容不能为空")
                history = body.get("history") or []
                self._start_sse()
                try:
                    for piece in stream_timeline_chat(repo, date_key, question, history):
                        self._sse_send({"event": "chunk", "content": piece})
                    self._sse_send({"event": "done"})
                except Exception as exc:
                    self._sse_send({"event": "error", "error": str(exc)})
                return
            if method == "GET" and path == "/api/timeline/export":
                date_key = qs.get("date") or dt.date.today().strftime("%Y-%m-%d")
                fmt = qs.get("format", "md")
                tl = repo.get_timeline_summary(date_key)
                if fmt == "json":
                    raw = json.dumps(tl, ensure_ascii=False, indent=2).encode("utf-8")
                    self._send_bytes(200, raw, "application/json; charset=utf-8", f"时间线_{date_key}.json")
                else:
                    md = _format_timeline_markdown(date_key, tl).encode("utf-8")
                    self._send_bytes(200, md, "text/markdown; charset=utf-8", f"时间线_{date_key}.md")
                return

            # ---- Templates ----
            if method == "GET" and path == "/api/templates":
                self._send_json(200, {"items": repo.list_templates()})
                return
            if method == "POST" and path == "/api/templates":
                body = self._read_json()
                name = str(body.get("name", "")).strip()
                prompt = str(body.get("system_prompt", "")).strip()
                if not name or not prompt:
                    raise ValueError("模板名称与提示词不能为空")
                tpl = repo.create_template(
                    name=name,
                    description=str(body.get("description", "")).strip(),
                    report_type=str(body.get("report_type", "all")),
                    preview_outline=str(body.get("preview_outline", "")).strip(),
                    system_prompt=prompt,
                )
                self._send_json(201, tpl)
                return
            if method == "POST" and path == "/api/templates/ai-generate":
                body = self._read_json()
                tpl = ai_generate_template(repo, str(body.get("requirement", "")))
                self._send_json(201, tpl)
                return
            m_tpl = re.fullmatch(r"/api/templates/(\d+)", path)
            if m_tpl:
                tpl_id = int(m_tpl.group(1))
                if method == "PATCH":
                    updated = repo.update_template(tpl_id, self._read_json())
                    if not updated:
                        self._send_json(404, {"error": "模板不存在"})
                        return
                    self._send_json(200, updated)
                    return
                if method == "DELETE":
                    ok = repo.delete_template(tpl_id)
                    if not ok:
                        self._send_json(400, {"error": "内置模板不可删除或模板不存在"})
                        return
                    self._send_json(200, {"ok": True})
                    return

            # ---- Reports ----
            if method == "POST" and path == "/api/reports/generate":
                body = self._read_json()
                report_type = str(body.get("report_type", "daily"))
                today_s = dt.date.today().strftime("%Y-%m-%d")
                range_start = str(body.get("range_start") or f"{today_s} 00:00")
                range_end = str(body.get("range_end") or f"{today_s} 23:59")
                template_id = body.get("template_id")
                custom_instruction = str(body.get("custom_instruction", ""))
                include_todos = bool(body.get("include_todos", True))
                include_memories = bool(body.get("include_memories", True))
                want_stream = bool(body.get("stream", True))

                if not want_stream:
                    rep = generate_report_sync(
                        repo, report_type, range_start, range_end,
                        int(template_id) if template_id else None,
                        custom_instruction, include_todos, "manual",
                        include_memories=include_memories,
                    )
                    self._send_json(200, rep)
                    return

                self._start_sse()
                try:
                    for evt in stream_generate_report(
                        repo, report_type, range_start, range_end,
                        int(template_id) if template_id else None,
                        custom_instruction, include_todos, "manual",
                        include_memories=include_memories,
                    ):
                        self._sse_send(evt)
                except Exception as exc:
                    self._sse_send({"event": "error", "error": str(exc)})
                return

            if method == "GET" and path == "/api/reports":
                items = repo.list_reports(
                    report_type=qs.get("type", ""),
                    query=qs.get("q", ""),
                    trigger_source=qs.get("trigger", ""),
                )
                self._send_json(200, {"items": items})
                return
            m_rep_exp = re.fullmatch(r"/api/reports/(\d+)/export", path)
            if m_rep_exp and method == "POST":
                rep = repo.get_report(int(m_rep_exp.group(1)))
                if not rep:
                    self._send_json(404, {"error": "报告不存在"})
                    return
                body = self._read_json()
                out_dir = str(body.get("output_dir") or repo.get_setting("default_report_output_dir"))
                pattern = str(body.get("filename_pattern") or "{type}_{date}.md")
                out_path = export_report_to_dir(
                    content_md=rep["content_md"],
                    output_dir=out_dir,
                    filename_pattern=pattern,
                    report_type=rep["report_type"],
                    template_name=rep["template_name"],
                    overwrite_existing=bool(body.get("overwrite_existing", False)),
                )
                repo.update_report(int(rep["id"]), {"exported_path": str(out_path)})
                self._send_json(200, {"ok": True, "path": str(out_path)})
                return
            m_rep = re.fullmatch(r"/api/reports/(\d+)", path)
            if m_rep:
                rep_id = int(m_rep.group(1))
                if method == "GET":
                    rep = repo.get_report(rep_id)
                    if not rep:
                        self._send_json(404, {"error": "报告不存在"})
                        return
                    self._send_json(200, rep)
                    return
                if method == "PATCH":
                    updated = repo.update_report(rep_id, self._read_json())
                    self._send_json(200, updated or {})
                    return
                if method == "DELETE":
                    self._send_json(200, {"ok": repo.delete_report(rep_id)})
                    return

            # ---- Schedules ----
            if method == "GET" and path == "/api/schedules":
                self._send_json(200, {"items": repo.list_scheduled_jobs()})
                return
            if method == "POST" and path == "/api/schedules":
                job = repo.create_scheduled_job(self._read_json())
                self._send_json(201, job)
                return
            m_sch_run = re.fullmatch(r"/api/schedules/(\d+)/run-now", path)
            if m_sch_run and method == "POST":
                res = ctx.scheduler.execute_job(int(m_sch_run.group(1)))
                self._send_json(200, res)
                return
            m_sch = re.fullmatch(r"/api/schedules/(\d+)", path)
            if m_sch:
                job_id = int(m_sch.group(1))
                if method == "PATCH":
                    self._send_json(200, repo.update_scheduled_job(job_id, self._read_json()) or {})
                    return
                if method == "DELETE":
                    self._send_json(200, {"ok": repo.delete_scheduled_job(job_id)})
                    return

            # ---- Todos ----
            if method == "GET" and path == "/api/todos":
                self._send_json(200, {"items": repo.list_todos(qs.get("status", ""))})
                return
            if method == "POST" and path == "/api/todos":
                body = self._read_json()
                if not str(body.get("title", "")).strip():
                    raise ValueError("待办标题不能为空")
                item = repo.create_todo(
                    title=str(body["title"]),
                    notes=str(body.get("notes", "")),
                    priority=str(body.get("priority", "medium")),
                    category=str(body.get("category", "工作")),
                    due_date=body.get("due_date"),
                    source=str(body.get("source", "manual")),
                )
                self._send_json(201, item)
                return
            if method == "POST" and path == "/api/todos/extract-from-day":
                body = self._read_json()
                date_key = str(body.get("date") or dt.date.today().strftime("%Y-%m-%d"))
                self._send_json(200, extract_todos_from_day(repo, date_key))
                return
            m_todo = re.fullmatch(r"/api/todos/(\d+)", path)
            if m_todo:
                tid = int(m_todo.group(1))
                if method == "PATCH":
                    self._send_json(200, repo.update_todo(tid, self._read_json()) or {})
                    return
                if method == "DELETE":
                    self._send_json(200, {"ok": repo.delete_todo(tid)})
                    return

            # ---- Heatmap & Apps Analytics ----
            if method == "GET" and path == "/api/heatmap":
                year = int(qs.get("year") or dt.date.today().year)
                self._send_json(200, repo.get_heatmap_data(year))
                return
            if method == "GET" and path == "/api/apps/analytics":
                period = qs.get("period", "today")
                start_d, end_d = _compute_period_dates(period, qs.get("start", ""), qs.get("end", ""))
                top_n = int(qs.get("top", "20"))
                self._send_json(200, repo.get_apps_analytics(start_d, end_d, top_n=top_n))
                return

            # ---- Layered Long-Term Memory (Dual-Core: Code Graph + Cross-Agent Decision Memory) ----
            if method == "POST" and path == "/api/mcp":
                body = self._read_json()
                resp = handle_mcp_request(repo, ctx.memory_store, body, code_graph=ctx.code_graph)
                if resp is None:
                    self._send_json(204, {})
                else:
                    self._send_json(200, resp)
                return
            if method == "GET" and path == "/api/memory/overview":
                self._send_json(
                    200,
                    {
                        "stats": ctx.memory_store.get_stats(),
                        "sync": ctx.memory_sync.get_status(),
                        "sources": detect_local_sources(repo, ctx.memory_store),
                        "bridges": list_agent_bridges(repo),
                        "code_graph": ctx.code_graph.get_status(),
                        "settings": repo.get_setting("memory", {}),
                    },
                )
                return
            if method == "GET" and path == "/api/memory/code-graph/status":
                self._send_json(200, ctx.code_graph.get_status(force_refresh=True))
                return
            if method == "POST" and path == "/api/memory/code-graph/index":
                body = self._read_json()
                repo_path = str(body.get("repo_path") or "").strip()
                if not repo_path:
                    raise ValueError("repo_path 不能为空")
                res = ctx.code_graph.index_repository(
                    repo_path,
                    mode=str(body.get("mode") or ""),
                    project_name=str(body.get("project_name") or ""),
                )
                if res.get("ok") and bool(body.get("sync_adr", True)):
                    res["adr_sync"] = sync_l3_and_adr(
                        repo,
                        ctx.memory_store,
                        project_name=res["project_name"],
                        cwd=res["repo_path"],
                        code_graph=ctx.code_graph,
                        direction="bidirectional",
                    )
                res["status_info"] = ctx.code_graph.get_status(force_refresh=True)
                self._send_json(200 if res.get("ok") else 400, res)
                return
            if method == "GET" and path == "/api/memory/code-graph/adr":
                res = ctx.code_graph.get_adr(
                    project_name=qs.get("project", ""),
                    cwd=qs.get("cwd", ""),
                )
                self._send_json(200, res)
                return
            if method == "POST" and path == "/api/memory/code-graph/adr":
                body = self._read_json()
                updates = body.get("section_updates")
                if not isinstance(updates, dict) or not updates:
                    raise ValueError("section_updates 必须为非空对象")
                res = ctx.code_graph.set_adr_sections(
                    updates,
                    project_name=str(body.get("project_name") or ""),
                    cwd=str(body.get("cwd") or ""),
                )
                if res.get("ok"):
                    res["l3_sync"] = sync_l3_and_adr(
                        repo,
                        ctx.memory_store,
                        project_name=res["project_name"],
                        cwd=str(body.get("cwd") or ""),
                        code_graph=ctx.code_graph,
                        direction="adr_to_l3",
                    )
                self._send_json(200 if res.get("ok") else 400, res)
                return
            if method == "POST" and path == "/api/memory/code-graph/sync-adr":
                body = self._read_json()
                res = sync_l3_and_adr(
                    repo,
                    ctx.memory_store,
                    project_name=str(body.get("project_name") or ""),
                    cwd=str(body.get("cwd") or ""),
                    code_graph=ctx.code_graph,
                    direction=str(body.get("direction") or "bidirectional"),
                )
                self._send_json(200 if res.get("ok") else 400, res)
                return
            if method == "POST" and path == "/api/memory/code-graph/trace":
                body = self._read_json()
                res = ctx.code_graph.trace_path(
                    str(body.get("function_name") or ""),
                    project_name=str(body.get("project_name") or ""),
                    cwd=str(body.get("cwd") or ""),
                    direction=str(body.get("direction") or "both"),
                    depth=int(body.get("depth") or 3),
                    mode=str(body.get("mode") or "calls"),
                )
                self._send_json(200 if res.get("ok") else 400, res)
                return
            if method == "GET" and path == "/api/memory/bridges":
                self._send_json(200, list_agent_bridges(repo))
                return
            if method == "POST" and path == "/api/memory/bridges/connect":
                body = self._read_json()
                target_id = str(body.get("target_id") or "all")
                self._send_json(200, connect_agent_bridge(target_id, repo=repo))
                return
            if method == "POST" and path == "/api/memory/bridges/disconnect":
                body = self._read_json()
                target_id = str(body.get("target_id") or "")
                self._send_json(200, disconnect_agent_bridge(target_id, repo=repo))
                return
            if method == "GET" and path == "/api/memory/project-context":
                proj = qs.get("project", "")
                cwd = qs.get("cwd", "")
                limit_traces = int(qs.get("limit", "8"))
                include_cg = qs.get("include_code_graph", "1") != "0"
                proj_ctx = ctx.memory_store.get_project_context(proj, limit_traces=limit_traces)
                if include_cg and ctx.code_graph.is_available():
                    proj_ctx["code_graph"] = ctx.code_graph.get_project_brief(project_name=proj, cwd=cwd)
                else:
                    proj_ctx["code_graph"] = {"available": False, "indexed": False}
                self._send_json(200, proj_ctx)
                return
            if method == "POST" and path == "/api/memory/purge-desktop":
                deleted = ctx.memory_store.delete_by_source("desktop_ocr")
                self._send_json(200, {"ok": True, "deleted": deleted, "stats": ctx.memory_store.get_stats()})
                return
            if method == "GET" and path == "/api/memory/sources":
                self._send_json(200, {"items": detect_local_sources(repo, ctx.memory_store)})
                return
            if method == "POST" and path == "/api/memory/sync-sources":
                body = self._read_json()
                raw_sources = body.get("sources")
                source_ids = [str(s) for s in raw_sources] if isinstance(raw_sources, list) else None
                res = ctx.memory_sync.sync_now(source_ids=source_ids, force=bool(body.get("force", False)))
                res["stats"] = ctx.memory_store.get_stats()
                res["sources_info"] = detect_local_sources(repo, ctx.memory_store)
                self._send_json(200, res)
                return
            if method == "POST" and path == "/api/memory/evolve":
                body = self._read_json()
                res = run_full_evolution_cycle(
                    repo,
                    ctx.memory_store,
                    scan_sources=bool(body.get("scan_sources", True)),
                    date_key=str(body.get("date") or "") or None,
                    include_desktop_observations=False,
                )
                self._send_json(200, res)
                return
            if method == "POST" and path == "/api/memory/recall":
                body = self._read_json()
                layers = body.get("layers") if isinstance(body.get("layers"), list) else None
                sources = body.get("sources") if isinstance(body.get("sources"), list) else None
                q_str = str(body.get("query") or "")
                proj_str = str(body.get("project_name") or "")
                cwd_str = str(body.get("cwd") or "")
                items = ctx.memory_store.recall(
                    q_str,
                    layers=[str(x) for x in layers] if layers else None,
                    sources=[str(x) for x in sources] if sources else None,
                    project_name=proj_str,
                    start_date=str(body.get("start_date") or ""),
                    end_date=str(body.get("end_date") or ""),
                    limit=int(body.get("limit") or 10),
                )
                code_hits: list[dict[str, Any]] = []
                cg_info: dict[str, Any] = {"available": False, "projects_searched": []}
                if bool(body.get("include_code_graph", True)) and q_str.strip() and ctx.code_graph.is_available():
                    cg_res = ctx.code_graph.search_graph(
                        q_str,
                        project_name=proj_str,
                        cwd=cwd_str,
                        limit=int(body.get("code_limit") or 6),
                    )
                    code_hits = cg_res.get("items") or []
                    cg_info = {
                        "available": bool(cg_res.get("available")),
                        "projects_searched": cg_res.get("projects_searched") or [],
                    }
                self._send_json(
                    200,
                    {
                        "items": items,
                        "count": len(items),
                        "code_hits": code_hits,
                        "code_count": len(code_hits),
                        "code_graph": cg_info,
                    },
                )
                return
            if method == "POST" and path == "/api/memory/ingest":
                body = self._read_json()
                res = ingest_external_turn(repo, ctx.memory_store, body)
                self._send_json(201 if res.get("created") else 200, res)
                return

            # ---------------------------------------------------- deep retrieval
            if method == "GET" and path == "/api/memory/deep-stats":
                from backend.memory.deep_retrieve import DeepRetriever

                try:
                    self._send_json(200, DeepRetriever(repo).stats())
                except Exception as exc:  # pragma: no cover - defensive
                    self._send_json(500, {"error": f"读取深度层统计失败：{exc}"})
                return

            if method == "POST" and path == "/api/memory/deep-search":
                from backend.memory.deep_retrieve import DeepRetriever

                body = self._read_json()
                q_str = str(body.get("query") or "").strip()
                if not q_str:
                    self._send_json(400, {"error": "query 不能为空"})
                    return
                memory_ids = body.get("memory_ids") if isinstance(body.get("memory_ids"), list) else None
                try:
                    dr = DeepRetriever(repo)
                    hits = dr.deep_search(
                        q_str,
                        memory_ids=[str(x) for x in memory_ids] if memory_ids else None,
                        project_name=str(body.get("project_name") or ""),
                        limit=max(1, min(30, int(body.get("limit") or 8))),
                        min_score=float(body.get("min_score") or 0.05),
                    )
                except Exception as exc:  # pragma: no cover - defensive
                    self._send_json(500, {"error": f"深度检索失败：{exc}"})
                    return
                self._send_json(200, {"hits": hits, "count": len(hits), "query": q_str})
                return

            if method == "GET" and path == "/api/memory/full-text":
                from backend.memory.deep_retrieve import DeepRetriever

                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                memory_id = str((qs.get("memory_id") or [""])[0]).strip()
                if not memory_id:
                    self._send_json(400, {"error": "memory_id 不能为空"})
                    return
                try:
                    text = DeepRetriever(repo).get_full_text(memory_id)
                except Exception as exc:  # pragma: no cover - defensive
                    self._send_json(500, {"error": f"读取完整原文失败：{exc}"})
                    return
                if not text:
                    self._send_json(
                        200,
                        {
                            "memory_id": memory_id,
                            "full_text": "",
                            "length": 0,
                            "note": "该记忆没有原文切片层（可能未回填，或原始会话已删除）",
                        },
                    )
                    return
                self._send_json(
                    200, {"memory_id": memory_id, "full_text": text, "length": len(text)}
                )
                return

            if method == "POST" and path == "/api/memory/deep-backfill":
                from backend.memory.deep_retrieve import DeepRetriever
                from backend.memory.deep_source import recover_full_text

                body = self._read_json()
                limit = max(0, int(body.get("limit") or 0))
                dr = DeepRetriever(repo)
                conn = repo._connect()
                try:
                    sql = (
                        "SELECT * FROM memories WHERE status='active' AND source_ref != '' "
                        "ORDER BY updated_at DESC"
                    )
                    if limit > 0:
                        sql += f" LIMIT {limit}"
                    rows = conn.execute(sql).fetchall()
                finally:
                    conn.close()
                ok = 0
                skipped = 0
                for r in rows:
                    mem = dict(r)
                    try:
                        full = recover_full_text(
                            mem.get("source", ""), mem.get("source_ref", ""), repo
                        )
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
                try:
                    vec_info = dr.build_vectors(refit=bool(body.get("refit")) or not dr.embedder.fitted)
                except Exception as exc:  # pragma: no cover - defensive
                    self._send_json(500, {"error": f"向量化失败：{exc}"})
                    return
                self._send_json(
                    200,
                    {
                        "memories_scanned": len(rows),
                        "memories_chunked": ok,
                        "skipped": skipped,
                        "vectors": vec_info,
                        "stats": dr.stats(),
                    },
                )
                return
            if method == "POST" and path == "/api/memory/import-legacy-memmy":
                body = self._read_json()
                res = import_legacy_memmy_db(
                    repo,
                    ctx.memory_store,
                    sqlite_path=str(body.get("sqlite_path") or "") or None,
                    limit=int(body.get("limit") or 800),
                )
                self._send_json(200, res)
                return
            if method == "GET" and path == "/api/memory/items":
                res = ctx.memory_store.list_memories(
                    layer=qs.get("layer", ""),
                    kind=qs.get("kind", ""),
                    source=qs.get("source", ""),
                    project_name=qs.get("project", ""),
                    status=qs.get("status", "active"),
                    query=qs.get("q", ""),
                    start_date=qs.get("start_date", ""),
                    end_date=qs.get("end_date", ""),
                    limit=int(qs.get("limit") or 80),
                    offset=int(qs.get("offset") or 0),
                )
                self._send_json(200, res)
                return
            if method == "POST" and path == "/api/memory/items":
                body = self._read_json()
                item, created = ctx.memory_store.upsert_memory(
                    layer=str(body.get("layer") or "L1"),
                    kind=str(body.get("kind") or "manual_note"),
                    source=str(body.get("source") or "manual"),
                    project_name=str(body.get("project_name") or ""),
                    title=str(body.get("title") or ""),
                    content=str(body.get("content") or ""),
                    summary=str(body.get("summary") or ""),
                    tags=body.get("tags") if isinstance(body.get("tags"), list) else [],
                    importance=float(body.get("importance", 0.7)),
                    evidence_quote=str(body.get("evidence_quote") or ""),
                    date_key=str(body.get("date_key") or "") or None,
                )
                self._send_json(201 if created else 200, {"ok": True, "created": created, "item": item})
                return
            m_mem = re.fullmatch(r"/api/memory/items/([A-Za-z0-9_-]+)", path)
            if m_mem:
                mid = m_mem.group(1)
                if method == "GET":
                    item = ctx.memory_store.get_memory(mid)
                    if not item:
                        self._send_json(404, {"error": "记忆不存在"})
                        return
                    self._send_json(200, item)
                    return
                if method == "PATCH":
                    updated = ctx.memory_store.update_memory(mid, self._read_json())
                    if not updated:
                        self._send_json(404, {"error": "记忆不存在"})
                        return
                    self._send_json(200, updated)
                    return
                if method == "DELETE":
                    self._send_json(200, {"ok": ctx.memory_store.delete_memory(mid)})
                    return

            # ---- Privacy ----
            if method == "GET" and path == "/api/privacy/rules":
                self._send_json(200, {"items": repo.list_privacy_rules()})
                return
            if method == "POST" and path == "/api/privacy/rules":
                body = self._read_json()
                rule = repo.create_privacy_rule(
                    rule_type=str(body.get("rule_type", "app_blacklist")),
                    pattern=str(body.get("pattern", "")),
                    replacement=str(body.get("replacement", "[已脱敏]")),
                    enabled=bool(body.get("enabled", True)),
                )
                self._send_json(201, rule)
                return
            m_priv = re.fullmatch(r"/api/privacy/rules/(\d+)", path)
            if m_priv:
                rid = int(m_priv.group(1))
                if method == "PATCH":
                    self._send_json(200, repo.update_privacy_rule(rid, self._read_json()) or {})
                    return
                if method == "DELETE":
                    self._send_json(200, {"ok": repo.delete_privacy_rule(rid)})
                    return
            if method == "POST" and path == "/api/privacy/purge":
                body = self._read_json()
                counts = repo.purge_data(
                    scope=str(body.get("scope", "ocr")),
                    start_date=str(body.get("start_date", "")),
                    end_date=str(body.get("end_date", "")),
                )
                self._send_json(200, {"ok": True, "deleted": counts})
                return

            # ---- Settings & System Helpers ----
            if method == "GET" and path == "/api/settings":
                self._send_json(200, repo.get_all_settings())
                return
            if method == "PUT" and path == "/api/settings":
                patch = self._read_json()
                updated = repo.update_settings(patch)
                ocr_cfg = updated.get("ocr", {})
                ctx.ocr_client.configure(
                    str(ocr_cfg.get("python_exe", r"D:\indra-ocr-tool\runtime\python.exe")),
                    str(ocr_cfg.get("model_dir", r"D:\indra-ocr-tool\models")),
                )
                self._send_json(200, updated)
                return
            if method == "POST" and path == "/api/settings/test-llm":
                self._send_json(200, test_connection(self._read_json()))
                return
            if method == "POST" and path == "/api/settings/test-ocr":
                body = self._read_json()
                if body.get("python_exe") and body.get("model_dir"):
                    ctx.ocr_client.configure(str(body["python_exe"]), str(body["model_dir"]))
                env = ctx.ocr_client.check_environment()
                ping_res = ctx.ocr_client.ping() if env["ready"] else None
                self._send_json(
                    200,
                    {
                        "env": env,
                        "ok": bool(ping_res and ping_res.ok),
                        "error": (ping_res.error if ping_res else env.get("last_error", "环境未就绪")),
                    },
                )
                return
            if method == "POST" and path == "/api/settings/autostart":
                body = self._read_json()
                enabled = bool(body.get("enabled", False))
                res = set_windows_autostart(enabled)
                if res.get("ok"):
                    repo.update_settings({"capture": {"autostart": enabled}})
                self._send_json(200, res)
                return
            if method == "POST" and path == "/api/system/open-folder":
                body = self._read_json()
                raw_path = str(body.get("path") or repo.get_setting("default_report_output_dir"))
                p = Path(raw_path).expanduser()
                target_dir = p.parent if p.is_file() else p
                target_dir.mkdir(parents=True, exist_ok=True)
                if os.name == "nt":
                    os.startfile(str(target_dir))  # type: ignore[attr-defined]
                self._send_json(200, {"ok": True, "path": str(target_dir)})
                return
            if method == "POST" and path == "/api/system/pick-folder":
                body = self._read_json()
                initial = str(body.get("initial_dir") or "")
                chosen = ""
                if ctx.pick_folder_callback:
                    chosen = ctx.pick_folder_callback(initial) or ""
                self._send_json(200, {"ok": True, "path": chosen})
                return

            self._send_json(404, {"error": f"未知接口: {method} {path}"})

    class ReusableThreadingHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    return ReusableThreadingHTTPServer((host, port), Handler)
