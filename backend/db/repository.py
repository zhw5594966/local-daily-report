"""SQLite data repository with ActivityWatch-style heartbeat merging and analytics."""

from __future__ import annotations

import copy
import datetime as dt
import json
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from backend.config import DEFAULT_SETTINGS
from backend.db.schema import init_database


def date_key_from_ts(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Repository:
    """Thread-safe SQLite repository."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        init_database(self.db_path)
        self._write_lock = threading.RLock()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA busy_timeout = 10000;")
        return conn

    # ---------------------------------------------------------------- Settings

    def get_all_settings(self) -> dict[str, Any]:
        result = copy.deepcopy(DEFAULT_SETTINGS)
        conn = self._connect()
        try:
            rows = conn.execute("SELECT key, value_json FROM app_settings").fetchall()
            for row in rows:
                try:
                    val = json.loads(row["value_json"])
                except Exception:
                    continue
                if isinstance(val, dict) and isinstance(result.get(row["key"]), dict):
                    result[row["key"]] = deep_merge(result[row["key"]], val)
                else:
                    result[row["key"]] = val
            return result
        finally:
            conn.close()

    def get_setting(self, key: str, default: Any = None) -> Any:
        all_cfg = self.get_all_settings()
        return all_cfg.get(key, default)

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        current = self.get_all_settings()
        with self._write_lock:
            conn = self._connect()
            try:
                for key, val in patch.items():
                    if isinstance(val, dict) and isinstance(current.get(key), dict):
                        merged = deep_merge(current[key], val)
                    else:
                        merged = val
                    conn.execute(
                        """
                        INSERT INTO app_settings (key, value_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET
                            value_json = excluded.value_json,
                            updated_at = excluded.updated_at
                        """,
                        (key, json.dumps(merged, ensure_ascii=False), now),
                    )
                conn.commit()
            finally:
                conn.close()
        return self.get_all_settings()

    # ------------------------------------------------------------ Privacy Rules

    def list_privacy_rules(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            q = "SELECT * FROM privacy_rules"
            if enabled_only:
                q += " WHERE enabled = 1"
            q += " ORDER BY id ASC"
            return [dict(r) for r in conn.execute(q).fetchall()]
        finally:
            conn.close()

    def create_privacy_rule(
        self, rule_type: str, pattern: str, replacement: str = "[已脱敏]", enabled: bool = True
    ) -> dict[str, Any]:
        now = time.time()
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO privacy_rules (rule_type, pattern, replacement, enabled, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (rule_type, pattern.strip(), replacement, 1 if enabled else 0, now),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM privacy_rules WHERE id = ?", (cur.lastrowid,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    def update_privacy_rule(self, rule_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"rule_type", "pattern", "replacement", "enabled"}
        fields = {k: v for k, v in patch.items() if k in allowed}
        if not fields:
            return None
        if "enabled" in fields:
            fields["enabled"] = 1 if fields["enabled"] else 0
        sets = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [rule_id]
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE privacy_rules SET {sets} WHERE id = ?", vals)
                conn.commit()
                row = conn.execute("SELECT * FROM privacy_rules WHERE id = ?", (rule_id,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def delete_privacy_rule(self, rule_id: int) -> bool:
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM privacy_rules WHERE id = ?", (rule_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def is_window_blocked(self, process_name: str, window_title: str) -> bool:
        proc_low = (process_name or "").lower()
        title = window_title or ""
        for rule in self.list_privacy_rules(enabled_only=True):
            rtype = rule["rule_type"]
            pat = rule["pattern"]
            if not pat:
                continue
            if rtype == "app_blacklist":
                if proc_low == pat.lower() or proc_low.endswith("\\" + pat.lower()):
                    return True
            elif rtype == "title_regex":
                try:
                    if re.search(pat, title):
                        return True
                except re.error:
                    if pat.lower() in title.lower():
                        return True
        return False

    def redact_text(self, text: str) -> str:
        if not text:
            return ""
        out = text
        for rule in self.list_privacy_rules(enabled_only=True):
            rtype = rule["rule_type"]
            pat = rule["pattern"]
            rep = rule["replacement"] if rule["replacement"] is not None else "[已脱敏]"
            if not pat:
                continue
            if rtype == "text_redact":
                try:
                    out = re.sub(pat, rep, out)
                except re.error:
                    out = out.replace(pat, rep)
            elif rtype == "text_replace":
                out = out.replace(pat, rep)
        return out

    def classify_activity(self, process_name: str, window_title: str) -> str:
        rules = self.get_setting("category_rules", DEFAULT_SETTINGS["category_rules"])
        proc_low = (process_name or "").lower()
        title_low = (window_title or "").lower()
        # Title keyword match takes priority for browser-hosted tools (e.g. Figma/Docs/GitHub)
        for rule in rules:
            for kw in rule.get("title_keywords", []):
                if kw and kw.lower() in title_low:
                    return str(rule["category"])
        for rule in rules:
            for app in rule.get("apps", []):
                if app and proc_low == app.lower():
                    return str(rule["category"])
        return "其他"

    # ---------------------------------------------------- Window Heartbeat API

    def record_window_heartbeat(
        self,
        ts: float,
        process_name: str,
        app_display_name: str,
        exe_path: str,
        window_title: str,
        is_afk: bool,
        pulsetime_sec: float = 5.0,
        sleep_gap_sec: float = 15.0,
        sample_interval_sec: float = 1.0,
    ) -> int:
        """ActivityWatch-style heartbeat merge with cross-midnight & sleep gap splitting."""
        dkey = date_key_from_ts(ts)
        afk_int = 1 if is_afk else 0
        category = "空闲" if is_afk else self.classify_activity(process_name, window_title)
        safe_title = self.redact_text(window_title)

        with self._write_lock:
            conn = self._connect()
            try:
                last = conn.execute(
                    "SELECT * FROM window_events ORDER BY id DESC LIMIT 1"
                ).fetchone()

                if last is not None:
                    gap = ts - float(last["end_ts"])
                    # Handle sleep/suspend jump: record intervening gap as AFK on last's day if reasonable
                    if gap > sleep_gap_sec:
                        # Do not merge across sleep gap; insert fresh event below
                        pass
                    elif (
                        gap >= 0
                        and gap <= pulsetime_sec
                        and last["date_key"] == dkey
                        and last["process_name"] == process_name
                        and last["window_title"] == safe_title
                        and int(last["is_afk"]) == afk_int
                    ):
                        new_end = ts
                        new_dur = max(float(last["duration_sec"]), new_end - float(last["start_ts"]))
                        conn.execute(
                            "UPDATE window_events SET end_ts = ?, duration_sec = ? WHERE id = ?",
                            (new_end, new_dur, last["id"]),
                        )
                        conn.commit()
                        return int(last["id"])

                start_ts = max(0.0, ts - sample_interval_sec)
                cur = conn.execute(
                    """
                    INSERT INTO window_events
                        (start_ts, end_ts, duration_sec, process_name, app_display_name,
                         exe_path, window_title, category, is_afk, date_key)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        start_ts,
                        ts,
                        sample_interval_sec,
                        process_name,
                        app_display_name or process_name,
                        exe_path,
                        safe_title,
                        category,
                        afk_int,
                        dkey,
                    ),
                )
                conn.commit()
                return int(cur.lastrowid)
            finally:
                conn.close()

    def list_window_events(
        self, start_ts: float, end_ts: float, include_afk: bool = True
    ) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            q = "SELECT * FROM window_events WHERE end_ts >= ? AND start_ts <= ?"
            if not include_afk:
                q += " AND is_afk = 0"
            q += " ORDER BY start_ts ASC"
            return [dict(r) for r in conn.execute(q, (start_ts, end_ts)).fetchall()]
        finally:
            conn.close()

    # ----------------------------------------------------------- OCR Snapshots

    def save_ocr_snapshot(
        self,
        captured_ts: float,
        process_name: str,
        app_display_name: str,
        window_title: str,
        ocr_text: str,
        text_hash: str,
        ocr_ms: int,
    ) -> int:
        safe_title = self.redact_text(window_title)
        safe_text = self.redact_text(ocr_text)
        dkey = date_key_from_ts(captured_ts)
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO ocr_snapshots
                        (captured_ts, date_key, process_name, app_display_name,
                         window_title, ocr_text, text_hash, char_count, ocr_ms, segment_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        captured_ts,
                        dkey,
                        process_name,
                        app_display_name,
                        safe_title,
                        safe_text,
                        text_hash,
                        len(safe_text),
                        int(ocr_ms),
                    ),
                )
                conn.commit()
                return int(cur.lastrowid)
            finally:
                conn.close()

    def get_unassigned_ocr_snapshots(self, start_ts: float, end_ts: float) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT * FROM ocr_snapshots
                WHERE segment_id IS NULL AND captured_ts >= ? AND captured_ts <= ?
                ORDER BY captured_ts ASC
                """,
                (start_ts, end_ts),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def attach_ocr_to_segment(self, snapshot_ids: list[int], segment_id: int) -> None:
        if not snapshot_ids:
            return
        placeholders = ",".join("?" for _ in snapshot_ids)
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute(
                    f"UPDATE ocr_snapshots SET segment_id = ? WHERE id IN ({placeholders})",
                    [segment_id] + snapshot_ids,
                )
                conn.commit()
            finally:
                conn.close()

    def cleanup_old_ocr_snapshots(self, retention_days: int) -> int:
        if retention_days <= 0:
            return 0
        cutoff = time.time() - retention_days * 86400
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM ocr_snapshots WHERE captured_ts < ?", (cutoff,))
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    # ------------------------------------------------------- Activity Segments

    def create_activity_segment(
        self,
        start_ts: float,
        end_ts: float,
        primary_app: str,
        category: str,
        summary: str,
        keywords: list[str] | None = None,
        raw_context: dict[str, Any] | None = None,
        source: str = "auto",
        summary_status: str = "fallback",
    ) -> dict[str, Any]:
        now = time.time()
        dkey = date_key_from_ts(start_ts)
        dur = max(1.0, end_ts - start_ts)
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO activity_segments
                        (start_ts, end_ts, duration_sec, date_key, primary_app, category,
                         summary, keywords_json, raw_context_json, source, summary_status,
                         created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        start_ts,
                        end_ts,
                        dur,
                        dkey,
                        primary_app,
                        category,
                        self.redact_text(summary),
                        json.dumps(keywords or [], ensure_ascii=False),
                        json.dumps(raw_context or {}, ensure_ascii=False),
                        source,
                        summary_status,
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM activity_segments WHERE id = ?", (cur.lastrowid,)
                ).fetchone()
                return self._hydrate_segment(dict(row))
            finally:
                conn.close()

    def _hydrate_segment(self, row: dict[str, Any]) -> dict[str, Any]:
        try:
            row["keywords"] = json.loads(row.get("keywords_json") or "[]")
        except Exception:
            row["keywords"] = []
        try:
            row["raw_context"] = json.loads(row.get("raw_context_json") or "{}")
        except Exception:
            row["raw_context"] = {}
        return row

    def get_last_auto_segment_end_ts(self) -> float | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT MAX(end_ts) AS m FROM activity_segments WHERE source = 'auto'"
            ).fetchone()
            return float(row["m"]) if row and row["m"] is not None else None
        finally:
            conn.close()

    def list_segments_by_date(
        self, date_key: str, query: str = "", category: str = ""
    ) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            q = "SELECT * FROM activity_segments WHERE date_key = ?"
            params: list[Any] = [date_key]
            if category and category != "全部标签":
                q += " AND category = ?"
                params.append(category)
            if query:
                q += " AND (summary LIKE ? OR primary_app LIKE ? OR raw_context_json LIKE ?)"
                like = f"%{query}%"
                params.extend([like, like, like])
            q += " ORDER BY start_ts DESC"
            rows = conn.execute(q, params).fetchall()
            return [self._hydrate_segment(dict(r)) for r in rows]
        finally:
            conn.close()

    def list_segments_in_range(self, start_ts: float, end_ts: float) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT * FROM activity_segments
                WHERE end_ts >= ? AND start_ts <= ?
                ORDER BY start_ts ASC
                """,
                (start_ts, end_ts),
            ).fetchall()
            return [self._hydrate_segment(dict(r)) for r in rows]
        finally:
            conn.close()

    def list_fallback_segments(self, date_key: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            q = "SELECT * FROM activity_segments WHERE summary_status = 'fallback' AND source = 'auto'"
            params: list[Any] = []
            if date_key:
                q += " AND date_key = ?"
                params.append(date_key)
            q += " ORDER BY start_ts DESC LIMIT ?"
            params.append(limit)
            return [self._hydrate_segment(dict(r)) for r in conn.execute(q, params).fetchall()]
        finally:
            conn.close()

    def update_segment(self, seg_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        now = time.time()
        allowed = {"summary", "category", "primary_app", "summary_status", "start_ts", "end_ts"}
        fields = {k: v for k, v in patch.items() if k in allowed}
        if "keywords" in patch:
            fields["keywords_json"] = json.dumps(patch["keywords"], ensure_ascii=False)
        if "start_ts" in fields and "end_ts" in fields:
            fields["duration_sec"] = max(1.0, float(fields["end_ts"]) - float(fields["start_ts"]))
            fields["date_key"] = date_key_from_ts(float(fields["start_ts"]))
        if not fields:
            return None
        fields["updated_at"] = now
        sets = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [seg_id]
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE activity_segments SET {sets} WHERE id = ?", vals)
                conn.commit()
                row = conn.execute("SELECT * FROM activity_segments WHERE id = ?", (seg_id,)).fetchone()
                return self._hydrate_segment(dict(row)) if row else None
            finally:
                conn.close()

    def delete_segment(self, seg_id: int) -> bool:
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM activity_segments WHERE id = ?", (seg_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def replace_text_in_segments(
        self, find_text: str, replace_with: str, date_key: str | None = None, save_rule: bool = False
    ) -> int:
        if not find_text:
            return 0
        now = time.time()
        updated = 0
        with self._write_lock:
            conn = self._connect()
            try:
                q = "SELECT id, summary FROM activity_segments WHERE summary LIKE ?"
                params: list[Any] = [f"%{find_text}%"]
                if date_key:
                    q += " AND date_key = ?"
                    params.append(date_key)
                rows = conn.execute(q, params).fetchall()
                for r in rows:
                    new_summary = r["summary"].replace(find_text, replace_with)
                    if new_summary != r["summary"]:
                        conn.execute(
                            "UPDATE activity_segments SET summary = ?, updated_at = ? WHERE id = ?",
                            (new_summary, now, r["id"]),
                        )
                        updated += 1
                conn.commit()
            finally:
                conn.close()
        if save_rule:
            self.create_privacy_rule("text_replace", find_text, replace_with, enabled=True)
        return updated

    # ---------------------------------------------------------- Daily Digests

    def get_daily_digest(self, date_key: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM daily_digests WHERE date_key = ?", (date_key,)).fetchone()
            if not row:
                return None
            d = dict(row)
            try:
                d["word_cloud"] = json.loads(d.get("word_cloud_json") or "[]")
            except Exception:
                d["word_cloud"] = []
            return d
        finally:
            conn.close()

    def upsert_daily_digest(
        self, date_key: str, overview_text: str, word_cloud: list[dict[str, Any]], segment_count: int
    ) -> dict[str, Any]:
        now = time.time()
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO daily_digests (date_key, overview_text, word_cloud_json, segment_count, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(date_key) DO UPDATE SET
                        overview_text = excluded.overview_text,
                        word_cloud_json = excluded.word_cloud_json,
                        segment_count = excluded.segment_count,
                        updated_at = excluded.updated_at
                    """,
                    (date_key, overview_text, json.dumps(word_cloud, ensure_ascii=False), segment_count, now),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_daily_digest(date_key) or {}

    # -------------------------------------------------------- Analytics & KPIs

    def get_day_slot_heatmap(self, date_key: str) -> dict[str, Any]:
        """Return 48 half-hour slots (0:00..23:30) of active minutes + record count."""
        conn = self._connect()
        try:
            events = conn.execute(
                "SELECT start_ts, end_ts, duration_sec FROM window_events WHERE date_key = ? AND is_afk = 0",
                (date_key,),
            ).fetchall()
            seg_count = conn.execute(
                "SELECT COUNT(*) FROM activity_segments WHERE date_key = ?", (date_key,)
            ).fetchone()[0]
        finally:
            conn.close()

        day_start = dt.datetime.strptime(date_key, "%Y-%m-%d").timestamp()
        slots = [0.0] * 48
        total_sec = 0.0
        for ev in events:
            s = max(day_start, float(ev["start_ts"]))
            e = min(day_start + 86400, float(ev["end_ts"]))
            if e <= s:
                continue
            total_sec += e - s
            cur = s
            while cur < e:
                idx = min(47, max(0, int((cur - day_start) // 1800)))
                slot_end = day_start + (idx + 1) * 1800
                chunk = min(e, slot_end) - cur
                slots[idx] += chunk / 60.0
                cur += max(chunk, 1.0)

        return {
            "date_key": date_key,
            "record_count": int(seg_count),
            "focus_hours": round(total_sec / 3600.0, 2),
            "slots": [round(m, 1) for m in slots],
        }

    def get_today_dashboard(self, date_key: str | None = None) -> dict[str, Any]:
        today_str = date_key or dt.date.today().strftime("%Y-%m-%d")
        today_date = dt.datetime.strptime(today_str, "%Y-%m-%d").date()
        prev_days = [
            (today_date - dt.timedelta(days=2)).strftime("%Y-%m-%d"),
            (today_date - dt.timedelta(days=1)).strftime("%Y-%m-%d"),
            today_str,
        ]
        day_series = [self.get_day_slot_heatmap(dk) for dk in prev_days]
        today_slot = day_series[-1]

        conn = self._connect()
        try:
            cat_rows = conn.execute(
                """
                SELECT category, SUM(duration_sec) AS sec
                FROM window_events
                WHERE date_key = ? AND is_afk = 0
                GROUP BY category
                ORDER BY sec DESC
                """,
                (today_str,),
            ).fetchall()
        finally:
            conn.close()

        primary_work = cat_rows[0]["category"] if cat_rows else "暂无记录"
        digest = self.get_daily_digest(today_str)
        if digest and digest.get("overview_text"):
            overview_text = digest["overview_text"]
        else:
            rec_cnt = today_slot["record_count"]
            hrs = today_slot["focus_hours"]
            if rec_cnt == 0 and hrs == 0:
                overview_text = "今天还没有记录到活动，软件正在后台静默守护你的工作轨迹。"
            elif hrs < 1.5:
                overview_text = f"今天记录较为轻松，共 {rec_cnt} 段活动，累计专注约 {hrs} 小时，主要投入在「{primary_work}」。"
            elif hrs < 5.0:
                overview_text = f"今天节奏稳健，共记录 {rec_cnt} 段活动，累计专注约 {hrs} 小时，核心聚焦在「{primary_work}」。"
            else:
                overview_text = f"今天高度投入，共记录 {rec_cnt} 段活动，累计专注约 {hrs} 小时，主要精力花在「{primary_work}」。"

        return {
            "date_key": today_str,
            "overview_text": overview_text,
            "record_count": today_slot["record_count"],
            "focus_hours": today_slot["focus_hours"],
            "primary_work": primary_work,
            "category_breakdown": [
                {"category": r["category"], "hours": round(float(r["sec"]) / 3600.0, 2)} for r in cat_rows
            ],
            "slot_series": day_series,
        }

    def get_timeline_summary(self, date_key: str, query: str = "", category: str = "") -> dict[str, Any]:
        segments = self.list_segments_by_date(date_key, query=query, category=category)
        conn = self._connect()
        try:
            ev_rows = conn.execute(
                """
                SELECT start_ts, end_ts, duration_sec, category
                FROM window_events
                WHERE date_key = ? AND is_afk = 0
                ORDER BY start_ts ASC
                """,
                (date_key,),
            ).fetchall()
            all_seg_count = conn.execute(
                "SELECT COUNT(*) FROM activity_segments WHERE date_key = ?", (date_key,)
            ).fetchone()[0]
        finally:
            conn.close()

        total_sec = sum(float(r["duration_sec"]) for r in ev_rows)
        if ev_rows:
            active_start = dt.datetime.fromtimestamp(float(ev_rows[0]["start_ts"])).strftime("%H:%M")
            active_end = dt.datetime.fromtimestamp(float(ev_rows[-1]["end_ts"])).strftime("%H:%M")
            active_span = f"{active_start} — {active_end}"
        elif segments:
            active_start = dt.datetime.fromtimestamp(float(segments[-1]["start_ts"])).strftime("%H:%M")
            active_end = dt.datetime.fromtimestamp(float(segments[0]["end_ts"])).strftime("%H:%M")
            active_span = f"{active_start} — {active_end}"
        else:
            active_span = "--:-- — --:--"

        cat_sec: dict[str, float] = defaultdict(float)
        for r in ev_rows:
            cat_sec[r["category"]] += float(r["duration_sec"])
        cat_dist = sorted(
            [
                {
                    "category": c,
                    "duration_sec": round(s, 1),
                    "hours": round(s / 3600.0, 2),
                    "percent": round(s * 100.0 / total_sec, 1) if total_sec > 0 else 0.0,
                }
                for c, s in cat_sec.items()
            ],
            key=lambda x: x["duration_sec"],
            reverse=True,
        )

        # Fallback word cloud computed from keywords + app names
        word_counts: Counter[str] = Counter()
        for seg in segments:
            for kw in seg.get("keywords", []):
                if kw and len(str(kw).strip()) >= 2:
                    word_counts[str(kw).strip()] += 2
            if seg.get("primary_app"):
                word_counts[seg["primary_app"]] += 1
        word_cloud = [{"name": k, "value": v} for k, v in word_counts.most_common(40)]

        return {
            "date_key": date_key,
            "record_count": int(all_seg_count),
            "focus_hours": round(total_sec / 3600.0, 2),
            "active_span": active_span,
            "category_distribution": cat_dist,
            "word_cloud": word_cloud,
            "segments": segments,
        }

    def get_heatmap_data(self, year: int) -> dict[str, Any]:
        start_key = f"{year}-01-01"
        end_key = f"{year}-12-31"
        conn = self._connect()
        try:
            daily_rows = conn.execute(
                """
                SELECT date_key, SUM(duration_sec) AS sec
                FROM window_events
                WHERE is_afk = 0 AND date_key BETWEEN ? AND ?
                GROUP BY date_key
                ORDER BY date_key ASC
                """,
                (start_key, end_key),
            ).fetchall()
            ev_rows = conn.execute(
                """
                SELECT start_ts, duration_sec
                FROM window_events
                WHERE is_afk = 0 AND date_key BETWEEN ? AND ?
                """,
                (start_key, end_key),
            ).fetchall()
        finally:
            conn.close()

        daily_calendar = [
            {"date": r["date_key"], "hours": round(float(r["sec"]) / 3600.0, 2)} for r in daily_rows
        ]
        # 7 (Mon=0..Sun=6) x 24 hours matrix (in minutes)
        week_hour = [[0.0 for _ in range(24)] for _ in range(7)]
        for r in ev_rows:
            t = dt.datetime.fromtimestamp(float(r["start_ts"]))
            week_hour[t.weekday()][t.hour] += float(r["duration_sec"]) / 60.0

        total_hours = round(sum(x["hours"] for x in daily_calendar), 1)
        active_days = len(daily_calendar)
        return {
            "year": year,
            "total_hours": total_hours,
            "active_days": active_days,
            "daily_calendar": daily_calendar,
            "week_hour_matrix": [[round(v, 1) for v in row] for row in week_hour],
        }

    def get_apps_analytics(
        self, start_date: str, end_date: str, top_n: int = 20
    ) -> dict[str, Any]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT start_ts, end_ts, duration_sec, process_name, app_display_name, category, is_afk, date_key
                FROM window_events
                WHERE date_key BETWEEN ? AND ?
                ORDER BY start_ts ASC
                """,
                (start_date, end_date),
            ).fetchall()
        finally:
            conn.close()

        app_active: dict[str, float] = defaultdict(float)
        app_switches_in: Counter[str] = Counter()
        app_category: dict[str, str] = {}
        period_to_app: dict[tuple[str, str], float] = defaultdict(float)
        switch_flows: Counter[tuple[str, str]] = Counter()
        cat_active: dict[str, float] = defaultdict(float)

        total_active_sec = 0.0
        total_idle_sec = 0.0
        active_days: set[str] = set()
        total_switches = 0

        longest_focus_sec = 0.0
        current_focus_sec = 0.0
        prev_app: str | None = None
        prev_end_ts: float | None = None

        def period_label(ts: float) -> str:
            h = dt.datetime.fromtimestamp(ts).hour
            if h < 6:
                return "凌晨"
            if h < 12:
                return "上午"
            if h < 18:
                return "下午"
            return "晚上"

        for r in rows:
            dur = max(0.0, float(r["duration_sec"]))
            if int(r["is_afk"]) == 1:
                total_idle_sec += dur
                current_focus_sec = 0.0
                prev_app = None
                prev_end_ts = float(r["end_ts"])
                continue

            app = r["app_display_name"] or r["process_name"]
            total_active_sec += dur
            active_days.add(r["date_key"])
            app_active[app] += dur
            app_category[app] = r["category"]
            cat_active[r["category"]] += dur
            period_to_app[(period_label(float(r["start_ts"])), app)] += dur

            gap = (float(r["start_ts"]) - prev_end_ts) if prev_end_ts is not None else 0.0
            if prev_app is not None and gap <= 120.0:
                if prev_app == app:
                    current_focus_sec += dur
                else:
                    total_switches += 1
                    app_switches_in[app] += 1
                    switch_flows[(prev_app, app)] += 1
                    current_focus_sec = dur
            else:
                current_focus_sec = dur
                if prev_app is not None and prev_app != app:
                    total_switches += 1
                    app_switches_in[app] += 1

            if current_focus_sec > longest_focus_sec:
                longest_focus_sec = current_focus_sec
            prev_app = app
            prev_end_ts = float(r["end_ts"])

        sorted_apps = sorted(app_active.items(), key=lambda kv: kv[1], reverse=True)
        top_apps = sorted_apps[:top_n] if top_n > 0 else sorted_apps
        top_app_set = {a for a, _ in top_apps}

        # Sankey 1: Period -> Top Apps
        period_nodes = []
        period_totals: dict[str, float] = defaultdict(float)
        for (p, a), sec in period_to_app.items():
            if a in top_app_set:
                period_totals[p] += sec
        for p in ["凌晨", "上午", "下午", "晚上"]:
            if period_totals.get(p, 0) > 0:
                period_nodes.append({"name": p, "hours": round(period_totals[p] / 3600.0, 2)})

        period_sankey_nodes = [{"name": n["name"]} for n in period_nodes] + [
            {"name": a} for a, _ in top_apps
        ]
        period_sankey_links = [
            {"source": p, "target": a, "value": round(sec / 3600.0, 4)}
            for (p, a), sec in period_to_app.items()
            if a in top_app_set and sec >= 1.0
        ]

        # Sankey 2: Switch flow (Top switches, disambiguate source/target names for ECharts DAG)
        top_switch_pairs = [
            ((src, dst), cnt)
            for (src, dst), cnt in switch_flows.most_common(30)
            if src in top_app_set and dst in top_app_set and src != dst
        ]
        sw_nodes_set: list[str] = []
        sw_links = []
        for (src, dst), cnt in top_switch_pairs:
            s_name = f"{src} (来源)"
            t_name = f"{dst} (去向)"
            if s_name not in sw_nodes_set:
                sw_nodes_set.append(s_name)
            if t_name not in sw_nodes_set:
                sw_nodes_set.append(t_name)
            sw_links.append({"source": s_name, "target": t_name, "value": cnt})

        day_divisor = max(1, len(active_days))
        return {
            "range": {"start_date": start_date, "end_date": end_date},
            "kpis": {
                "total_apps": len(app_active),
                "active_hours": round(total_active_sec / 3600.0, 1),
                "idle_hours": round(total_idle_sec / 3600.0, 1),
                "daily_avg_hours": round((total_active_sec / day_divisor) / 3600.0, 1),
                "app_switches": total_switches,
                "longest_focus_minutes": round(longest_focus_sec / 60.0, 1),
            },
            "apps": [
                {
                    "name": a,
                    "category": app_category.get(a, "其他"),
                    "duration_sec": round(sec, 1),
                    "hours": round(sec / 3600.0, 2),
                    "minutes": round(sec / 60.0, 1),
                    "switches": int(app_switches_in.get(a, 0)),
                }
                for a, sec in top_apps
            ],
            "categories": [
                {"name": c, "hours": round(sec / 3600.0, 2)}
                for c, sec in sorted(cat_active.items(), key=lambda kv: kv[1], reverse=True)
            ],
            "period_flow": {
                "periods": period_nodes,
                "nodes": period_sankey_nodes,
                "links": period_sankey_links,
            },
            "switch_flow": {
                "nodes": [{"name": n} for n in sw_nodes_set],
                "links": sw_links,
            },
        }

    # --------------------------------------------------------------- Templates

    def list_templates(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM report_templates ORDER BY is_builtin DESC, id ASC"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_template(self, tpl_id: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM report_templates WHERE id = ?", (tpl_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def create_template(
        self,
        name: str,
        description: str,
        report_type: str,
        preview_outline: str,
        system_prompt: str,
    ) -> dict[str, Any]:
        now = time.time()
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO report_templates
                        (name, description, report_type, preview_outline, system_prompt, is_builtin, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (name, description, report_type, preview_outline, system_prompt, now, now),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM report_templates WHERE id = ?", (cur.lastrowid,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    def update_template(self, tpl_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "description", "report_type", "preview_outline", "system_prompt"}
        fields = {k: v for k, v in patch.items() if k in allowed}
        if not fields:
            return None
        fields["updated_at"] = time.time()
        sets = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [tpl_id]
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE report_templates SET {sets} WHERE id = ?", vals)
                conn.commit()
                row = conn.execute("SELECT * FROM report_templates WHERE id = ?", (tpl_id,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def delete_template(self, tpl_id: int) -> bool:
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM report_templates WHERE id = ? AND is_builtin = 0", (tpl_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ----------------------------------------------------------------- Reports

    def save_report(
        self,
        title: str,
        report_type: str,
        range_start: str,
        range_end: str,
        template_id: int | None,
        template_name: str,
        content_md: str,
        custom_instruction: str = "",
        trigger_source: str = "manual",
        exported_path: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO reports
                        (title, report_type, range_start, range_end, template_id, template_name,
                         content_md, custom_instruction, trigger_source, exported_path, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        title, report_type, range_start, range_end, template_id, template_name,
                        content_md, custom_instruction, trigger_source, exported_path, now, now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM reports WHERE id = ?", (cur.lastrowid,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    def list_reports(
        self, report_type: str = "", query: str = "", trigger_source: str = ""
    ) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            q = "SELECT * FROM reports WHERE 1=1"
            params: list[Any] = []
            if report_type:
                q += " AND report_type = ?"
                params.append(report_type)
            if trigger_source:
                q += " AND trigger_source = ?"
                params.append(trigger_source)
            if query:
                q += " AND (title LIKE ? OR content_md LIKE ? OR template_name LIKE ?)"
                like = f"%{query}%"
                params.extend([like, like, like])
            q += " ORDER BY created_at DESC"
            return [dict(r) for r in conn.execute(q, params).fetchall()]
        finally:
            conn.close()

    def get_report(self, report_id: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def update_report(self, report_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"title", "content_md", "exported_path"}
        fields = {k: v for k, v in patch.items() if k in allowed}
        if not fields:
            return None
        fields["updated_at"] = time.time()
        sets = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [report_id]
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE reports SET {sets} WHERE id = ?", vals)
                conn.commit()
                row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def delete_report(self, report_id: int) -> bool:
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM reports WHERE id = ?", (report_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ---------------------------------------------------------- Scheduled Jobs

    def list_scheduled_jobs(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM scheduled_jobs ORDER BY id ASC").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_scheduled_job(self, job_id: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def create_scheduled_job(self, data: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO scheduled_jobs
                        (name, enabled, report_type, schedule_kind, run_time, weekday, month_day,
                         template_id, output_dir, filename_pattern, overwrite_existing,
                         catch_up_missed, include_todos, custom_instruction, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        data.get("name", "每日自动日报"),
                        1 if data.get("enabled", True) else 0,
                        data.get("report_type", "daily"),
                        data.get("schedule_kind", data.get("report_type", "daily")),
                        data.get("run_time", "18:00"),
                        data.get("weekday"),
                        data.get("month_day"),
                        data.get("template_id"),
                        data.get("output_dir", self.get_setting("default_report_output_dir", "")),
                        data.get("filename_pattern", "{type}_{date}.md"),
                        1 if data.get("overwrite_existing", True) else 0,
                        1 if data.get("catch_up_missed", True) else 0,
                        1 if data.get("include_todos", True) else 0,
                        data.get("custom_instruction", ""),
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM scheduled_jobs WHERE id = ?", (cur.lastrowid,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    def update_scheduled_job(self, job_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "name", "enabled", "report_type", "schedule_kind", "run_time", "weekday", "month_day",
            "template_id", "output_dir", "filename_pattern", "overwrite_existing",
            "catch_up_missed", "include_todos", "custom_instruction",
            "last_run_key", "last_run_at", "last_status", "last_output_path",
        }
        fields = {k: v for k, v in patch.items() if k in allowed}
        if not fields:
            return None
        for bfield in ("enabled", "overwrite_existing", "catch_up_missed", "include_todos"):
            if bfield in fields and isinstance(fields[bfield], bool):
                fields[bfield] = 1 if fields[bfield] else 0
        fields["updated_at"] = time.time()
        sets = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [job_id]
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE scheduled_jobs SET {sets} WHERE id = ?", vals)
                conn.commit()
                row = conn.execute("SELECT * FROM scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def delete_scheduled_job(self, job_id: int) -> bool:
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM scheduled_jobs WHERE id = ?", (job_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ------------------------------------------------------------------- Todos

    def list_todos(self, status: str = "") -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            q = "SELECT * FROM todos"
            params: list[Any] = []
            if status:
                q += " WHERE status = ?"
                params.append(status)
            q += " ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, created_at DESC"
            return [dict(r) for r in conn.execute(q, params).fetchall()]
        finally:
            conn.close()

    def create_todo(
        self,
        title: str,
        notes: str = "",
        priority: str = "medium",
        category: str = "工作",
        due_date: str | None = None,
        source: str = "manual",
    ) -> dict[str, Any]:
        now = time.time()
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO todos (title, notes, status, priority, category, due_date, source, created_at, completed_at)
                    VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, NULL)
                    """,
                    (title.strip(), notes, priority, category, due_date, source, now),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM todos WHERE id = ?", (cur.lastrowid,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    def update_todo(self, todo_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"title", "notes", "status", "priority", "category", "due_date"}
        fields = {k: v for k, v in patch.items() if k in allowed}
        if not fields:
            return None
        if "status" in fields:
            fields["completed_at"] = time.time() if fields["status"] == "done" else None
        sets = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [todo_id]
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE todos SET {sets} WHERE id = ?", vals)
                conn.commit()
                row = conn.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def delete_todo(self, todo_id: int) -> bool:
        with self._write_lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ------------------------------------------------------------ Data Cleanup

    def purge_data(self, scope: str, start_date: str = "", end_date: str = "") -> dict[str, int]:
        """Purge OCR snapshots, segments, window events, or all."""
        counts: dict[str, int] = {}
        with self._write_lock:
            conn = self._connect()
            try:
                def _del(table: str, col: str = "date_key") -> int:
                    if start_date and end_date:
                        cur = conn.execute(
                            f"DELETE FROM {table} WHERE {col} BETWEEN ? AND ?", (start_date, end_date)
                        )
                    else:
                        cur = conn.execute(f"DELETE FROM {table}")
                    return cur.rowcount

                if scope in ("ocr", "all"):
                    counts["ocr_snapshots"] = _del("ocr_snapshots")
                if scope in ("segments", "all"):
                    counts["activity_segments"] = _del("activity_segments")
                    counts["daily_digests"] = _del("daily_digests")
                if scope in ("events", "all"):
                    counts["window_events"] = _del("window_events")
                if scope in ("memories", "all"):
                    counts["memories"] = _del("memories")
                    if start_date and end_date:
                        conn.execute(
                            "DELETE FROM memories_fts WHERE memory_id NOT IN (SELECT id FROM memories)"
                        )
                    else:
                        conn.execute("DELETE FROM memories_fts")
                        conn.execute("DELETE FROM memory_relations")
                        conn.execute("DELETE FROM memory_source_checkpoints")
                conn.commit()
            finally:
                conn.close()
        return counts
