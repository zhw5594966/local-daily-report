"""Background collector service orchestrating heartbeat tracking, event-driven OCR, and segment summarization."""

from __future__ import annotations

import difflib
import hashlib
import logging
import threading
import time
from typing import Any, Callable

from backend.collectors.screen_capture import FrameDiffChecker, capture_region_bgra
from backend.collectors.win32_tracker import WindowSample, enable_dpi_awareness, sample_foreground_window
from backend.db.repository import Repository
from backend.ocr.client import IndraOcrClient

logger = logging.getLogger(__name__)


class CollectorService:
    """Runs silent background tracking and event-driven in-memory OCR."""

    def __init__(
        self,
        repo: Repository,
        ocr_client: IndraOcrClient,
        segment_summarizer: Callable[[float, float], dict[str, Any] | None],
    ):
        self.repo = repo
        self.ocr_client = ocr_client
        self.segment_summarizer = segment_summarizer

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._ocr_lock = threading.Lock()
        self._diff_checker = FrameDiffChecker()

        self._paused = False
        self._current_window: WindowSample | None = None
        self._last_window_key = ""
        self._window_stable_since = 0.0
        self._last_ocr_ts = 0.0
        self._last_ocr_for_window: dict[str, str] = {}
        self._last_segment_end_ts = self.repo.get_last_auto_segment_end_ts() or time.time()
        self._last_cleanup_ts = 0.0
        self._stats: dict[str, Any] = {
            "heartbeats": 0,
            "ocr_runs": 0,
            "ocr_skipped_static": 0,
            "ocr_skipped_privacy": 0,
            "segments_created": 0,
            "last_ocr_ms": 0,
            "last_ocr_at": None,
            "last_error": "",
        }

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        enable_dpi_awareness()
        cfg = self.repo.get_setting("capture", {})
        self._paused = not bool(cfg.get("enabled", True))
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="CollectorService", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=4.0)
        self.ocr_client.shutdown()

    def set_paused(self, paused: bool) -> bool:
        self._paused = paused
        self.repo.update_settings({"capture": {"enabled": not paused}})
        return self._paused

    def is_paused(self) -> bool:
        return self._paused

    def get_status(self) -> dict[str, Any]:
        win = self._current_window
        return {
            "running": self._thread is not None and self._thread.is_alive(),
            "paused": self._paused,
            "current_window": {
                "process_name": win.process_name if win else "",
                "app_display_name": win.app_display_name if win else "",
                "window_title": self.repo.redact_text(win.window_title) if win else "",
                "idle_seconds": round(win.idle_seconds, 1) if win else 0.0,
                "is_locked": win.is_locked if win else False,
            },
            "ocr": self.ocr_client.check_environment(),
            "stats": dict(self._stats),
        }

    def trigger_ocr_now(self, force: bool = True) -> dict[str, Any]:
        """Run one immediate in-memory screenshot + OCR cycle (used for testing/manual trigger)."""
        sample = sample_foreground_window()
        return self._run_ocr_for_sample(sample, time.time(), force=force)

    def flush_segment_now(self) -> dict[str, Any] | None:
        now = time.time()
        if now - self._last_segment_end_ts < 5.0:
            return None
        seg = self.segment_summarizer(self._last_segment_end_ts, now)
        self._last_segment_end_ts = now
        if seg:
            self._stats["segments_created"] += 1
        return seg

    def _run_ocr_for_sample(self, sample: WindowSample, now: float, force: bool = False) -> dict[str, Any]:
        ocr_cfg = self.repo.get_setting("ocr", {})
        if not force and not ocr_cfg.get("enabled", True):
            return {"ok": False, "skipped": "ocr_disabled"}

        if self.repo.is_window_blocked(sample.process_name, sample.window_title):
            self._stats["ocr_skipped_privacy"] += 1
            return {"ok": False, "skipped": "privacy_blacklist"}

        self.ocr_client.configure(
            str(ocr_cfg.get("python_exe", r"D:\indra-ocr-tool\runtime\python.exe")),
            str(ocr_cfg.get("model_dir", r"D:\indra-ocr-tool\models")),
        )

        mode = str(ocr_cfg.get("capture_mode", "active_window"))
        rect = sample.rect if (mode == "active_window" and sample.rect[2] > sample.rect[0]) else None

        with self._ocr_lock:
            frame = capture_region_bgra(rect)
            if frame is None:
                return {"ok": False, "skipped": "empty_frame"}

            win_key = f"{sample.process_name}|{sample.window_title}"
            threshold = float(ocr_cfg.get("change_threshold", 0.025))
            diff_ratio = self._diff_checker.change_ratio(win_key, frame)
            if not force and diff_ratio < threshold:
                self._stats["ocr_skipped_static"] += 1
                del frame
                return {"ok": False, "skipped": "static_screen", "diff_ratio": round(diff_ratio, 4)}

            # Recognize directly from RAM buffer and drop frame immediately afterward
            try:
                res = self.ocr_client.recognize_bgra(frame.width, frame.height, frame.bgra)
            finally:
                del frame

            self._last_ocr_ts = now
            if not res.ok:
                self._stats["last_error"] = res.error
                return {"ok": False, "error": res.error}

            self._stats["ocr_runs"] += 1
            self._stats["last_ocr_ms"] = res.elapsed_ms
            self._stats["last_ocr_at"] = now
            self._stats["last_error"] = ""

            text = res.text.strip()
            if not text:
                return {"ok": True, "text": "", "elapsed_ms": res.elapsed_ms, "saved": False}

            prev_text = self._last_ocr_for_window.get(win_key, "")
            if not force and prev_text:
                sim = difflib.SequenceMatcher(None, prev_text[:800], text[:800]).ratio()
                if sim >= 0.90:
                    return {"ok": True, "text": text, "elapsed_ms": res.elapsed_ms, "saved": False, "reason": "duplicate_text"}

            self._last_ocr_for_window[win_key] = text
            text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
            snap_id = self.repo.save_ocr_snapshot(
                captured_ts=now,
                process_name=sample.process_name,
                app_display_name=sample.app_display_name,
                window_title=sample.window_title,
                ocr_text=text,
                text_hash=text_hash,
                ocr_ms=res.elapsed_ms,
            )
            return {
                "ok": True,
                "snapshot_id": snap_id,
                "text": self.repo.redact_text(text),
                "line_count": res.line_count,
                "elapsed_ms": res.elapsed_ms,
                "saved": True,
            }

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            tick_start = time.time()
            try:
                settings = self.repo.get_all_settings()
                cap_cfg = settings.get("capture", {})
                ocr_cfg = settings.get("ocr", {})
                poll_sec = max(0.5, float(cap_cfg.get("poll_interval_sec", 1.0)))

                if not self._paused:
                    sample = sample_foreground_window()
                    self._current_window = sample

                    afk_threshold = float(cap_cfg.get("afk_threshold_sec", 180))
                    pause_on_lock = bool(cap_cfg.get("pause_on_lock", True))
                    is_afk = (sample.idle_seconds >= afk_threshold) or (pause_on_lock and sample.is_locked)

                    blocked = self.repo.is_window_blocked(sample.process_name, sample.window_title)
                    if not blocked or is_afk:
                        self.repo.record_window_heartbeat(
                            ts=tick_start,
                            process_name=sample.process_name,
                            app_display_name=sample.app_display_name,
                            exe_path=sample.exe_path,
                            window_title=sample.window_title,
                            is_afk=is_afk,
                            pulsetime_sec=float(cap_cfg.get("heartbeat_pulsetime_sec", 5.0)),
                            sample_interval_sec=poll_sec,
                        )
                        self._stats["heartbeats"] += 1

                    # Event-driven OCR trigger: settle after window switch OR periodic interval
                    if not is_afk and not blocked and ocr_cfg.get("enabled", True):
                        win_key = f"{sample.process_name}|{sample.window_title}"
                        settle_sec = max(1.0, float(ocr_cfg.get("window_settle_sec", 4)))
                        interval_sec = max(5.0, float(ocr_cfg.get("capture_interval_sec", 30)))

                        if win_key != self._last_window_key:
                            self._last_window_key = win_key
                            self._window_stable_since = tick_start

                        settled_new_win = (
                            self._window_stable_since > 0
                            and (tick_start - self._window_stable_since) >= settle_sec
                            and self._last_ocr_ts < self._window_stable_since
                        )
                        periodic_due = (tick_start - self._last_ocr_ts) >= interval_sec

                        if settled_new_win or periodic_due:
                            # Run OCR asynchronously so 1s heartbeat never stalls
                            threading.Thread(
                                target=self._run_ocr_for_sample,
                                args=(sample, tick_start, False),
                                daemon=True,
                            ).start()

                    # Periodic activity segmentation
                    seg_interval = max(30.0, min(3600.0, float(cap_cfg.get("segment_interval_sec", 180))))
                    if (tick_start - self._last_segment_end_ts) >= seg_interval:
                        start_w = self._last_segment_end_ts
                        self._last_segment_end_ts = tick_start
                        threading.Thread(
                            target=self._run_segment_summary_safe,
                            args=(start_w, tick_start),
                            daemon=True,
                        ).start()

                # Periodic retention cleanup once per hour
                if tick_start - self._last_cleanup_ts > 3600:
                    self._last_cleanup_ts = tick_start
                    days = int(ocr_cfg.get("max_ocr_retention_days", 30))
                    self.repo.cleanup_old_ocr_snapshots(days)

            except Exception as exc:
                logger.exception("Collector tick error: %s", exc)
                self._stats["last_error"] = str(exc)

            elapsed = time.time() - tick_start
            wait_sec = max(0.1, 1.0 - elapsed)
            self._stop_event.wait(wait_sec)

    def _run_segment_summary_safe(self, start_ts: float, end_ts: float) -> None:
        try:
            seg = self.segment_summarizer(start_ts, end_ts)
            if seg:
                self._stats["segments_created"] += 1
        except Exception as exc:
            logger.exception("Segment summarizer failed: %s", exc)
            self._stats["last_error"] = str(exc)
