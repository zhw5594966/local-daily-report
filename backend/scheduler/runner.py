"""Background scheduler for automatic daily/weekly/monthly report generation to a fixed folder."""

from __future__ import annotations

import calendar
import datetime as dt
import logging
import threading
import time
from typing import Any, Callable

from backend.ai.report_generator import export_report_to_dir, generate_report_sync
from backend.db.repository import Repository

logger = logging.getLogger(__name__)


def compute_job_period(job: dict[str, Any], now: dt.datetime) -> tuple[bool, str, str, str]:
    """Return (is_due, run_key, range_start, range_end) for a scheduled job at `now`."""
    kind = str(job.get("schedule_kind") or job.get("report_type") or "daily")
    run_time_str = str(job.get("run_time") or "18:00")
    try:
        hh, mm = map(int, run_time_str.split(":")[:2])
    except Exception:
        hh, mm = 18, 0

    target_clock = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    catch_up = bool(job.get("catch_up_missed", 1))

    if kind == "daily":
        run_key = now.strftime("%Y-%m-%d")
        is_time = now >= target_clock if catch_up else (0 <= (now - target_clock).total_seconds() < 120)
        d_str = now.strftime("%Y-%m-%d")
        return is_time, run_key, f"{d_str} 00:00", f"{d_str} 23:59"

    if kind == "weekly":
        target_wd = int(job.get("weekday") or 5)  # 1=Mon..7=Sun, default Friday
        iso_year, iso_week, iso_wd = now.isocalendar()
        run_key = f"{iso_year}-W{iso_week:02d}"
        if catch_up:
            is_time = (iso_wd > target_wd) or (iso_wd == target_wd and now >= target_clock)
        else:
            is_time = iso_wd == target_wd and (0 <= (now - target_clock).total_seconds() < 120)
        monday = (now - dt.timedelta(days=now.weekday())).date()
        end_day = now.date()
        return is_time, run_key, f"{monday:%Y-%m-%d} 00:00", f"{end_day:%Y-%m-%d} 23:59"

    # monthly
    last_dom = calendar.monthrange(now.year, now.month)[1]
    raw_dom = int(job.get("month_day") or -1)
    target_dom = last_dom if raw_dom <= 0 or raw_dom > last_dom else raw_dom
    run_key = now.strftime("%Y-%m")
    if catch_up:
        is_time = (now.day > target_dom) or (now.day == target_dom and now >= target_clock)
    else:
        is_time = now.day == target_dom and (0 <= (now - target_clock).total_seconds() < 120)
    first_day = now.date().replace(day=1)
    end_day = now.date()
    return is_time, run_key, f"{first_day:%Y-%m-%d} 00:00", f"{end_day:%Y-%m-%d} 23:59"


class ReportScheduler:
    """Checks scheduled report jobs every 30s and exports generated Markdown atomically."""

    def __init__(
        self,
        repo: Repository,
        on_notify: Callable[[str, str], None] | None = None,
    ):
        self.repo = repo
        self.on_notify = on_notify
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._run_lock = threading.Lock()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="ReportScheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    def check_due_jobs(self, now: dt.datetime | None = None) -> list[dict[str, Any]]:
        cur = now or dt.datetime.now()
        results: list[dict[str, Any]] = []
        for job in self.repo.list_scheduled_jobs():
            if not job.get("enabled"):
                continue
            is_due, run_key, r_start, r_end = compute_job_period(job, cur)
            if not is_due or job.get("last_run_key") == run_key:
                continue
            results.append(self.execute_job(int(job["id"]), run_key=run_key, range_start=r_start, range_end=r_end, now=cur))
        return results

    def execute_job(
        self,
        job_id: int,
        run_key: str | None = None,
        range_start: str | None = None,
        range_end: str | None = None,
        now: dt.datetime | None = None,
    ) -> dict[str, Any]:
        with self._run_lock:
            job = self.repo.get_scheduled_job(job_id)
            if not job:
                return {"ok": False, "error": "定时任务不存在"}
            cur = now or dt.datetime.now()
            _, calc_key, calc_start, calc_end = compute_job_period(job, cur)
            rk = run_key or calc_key
            rs = range_start or calc_start
            re_ = range_end or calc_end

            try:
                report = generate_report_sync(
                    repo=self.repo,
                    report_type=str(job.get("report_type") or "daily"),
                    range_start=rs,
                    range_end=re_,
                    template_id=job.get("template_id"),
                    custom_instruction=str(job.get("custom_instruction") or ""),
                    include_todos=bool(job.get("include_todos", 1)),
                    trigger_source="scheduled",
                )
                out_dir = str(job.get("output_dir") or self.repo.get_setting("default_report_output_dir"))
                out_path = export_report_to_dir(
                    content_md=report["content_md"],
                    output_dir=out_dir,
                    filename_pattern=str(job.get("filename_pattern") or "{type}_{date}.md"),
                    report_type=str(job.get("report_type") or "daily"),
                    template_name=str(report.get("template_name") or "默认模板"),
                    overwrite_existing=bool(job.get("overwrite_existing", 1)),
                    now=cur,
                )
                self.repo.update_report(int(report["id"]), {"exported_path": str(out_path)})
                self.repo.update_scheduled_job(
                    job_id,
                    {
                        "last_run_key": rk,
                        "last_run_at": time.time(),
                        "last_status": "success",
                        "last_output_path": str(out_path),
                    },
                )
                if self.on_notify:
                    self.on_notify("定时报告已生成", f"{job['name']} 已保存至 {out_path}")
                return {"ok": True, "report_id": report["id"], "output_path": str(out_path)}
            except Exception as exc:
                logger.exception("Scheduled job %s failed: %s", job_id, exc)
                self.repo.update_scheduled_job(
                    job_id,
                    {
                        "last_run_at": time.time(),
                        "last_status": f"error: {exc}",
                    },
                )
                return {"ok": False, "error": str(exc)}

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.check_due_jobs()
            except Exception as exc:
                logger.exception("Scheduler loop error: %s", exc)
            self._stop_event.wait(30.0)
