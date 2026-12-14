"""Report generation engine (daily/weekly/monthly, Map-Reduce compression, AI template builder, atomic export)."""

from __future__ import annotations

import datetime as dt
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Generator

from backend.ai.llm_client import (
    chat_completion,
    is_profile_usable,
    resolve_llm_profile,
    stream_chat_completion,
)
from backend.ai.summarizer import _extract_json_block
from backend.db.repository import Repository

REPORT_TYPE_LABELS = {
    "daily": "日报",
    "weekly": "周报",
    "monthly": "月报",
}


def parse_range_timestamps(range_start: str, range_end: str) -> tuple[float, float, str, str]:
    """Parse flexible date/datetime strings like '2026-11-30 00:00' or '2026-11-30'."""
    def _parse(raw: str, is_end: bool) -> dt.datetime:
        cleaned = raw.strip().replace("/", "-")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                d = dt.datetime.strptime(cleaned, fmt)
                if fmt == "%Y-%m-%d" and is_end:
                    return d.replace(hour=23, minute=59, second=59)
                return d
            except ValueError:
                continue
        today = dt.date.today()
        return dt.datetime.combine(today, dt.time(23, 59, 59) if is_end else dt.time(0, 0, 0))

    d1 = _parse(range_start, is_end=False)
    d2 = _parse(range_end, is_end=True)
    if d2 < d1:
        d1, d2 = d2, d1
    return d1.timestamp(), d2.timestamp(), d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")


def _build_material_bundle(
    repo: Repository,
    report_type: str,
    start_ts: float,
    end_ts: float,
    start_date: str,
    end_date: str,
    include_todos: bool,
    profile: dict[str, Any] | None,
    include_memories: bool = True,
) -> tuple[str, dict[str, Any]]:
    """Prepare structured activity context; uses Map-Reduce daily compression for long ranges."""
    segments = repo.list_segments_in_range(start_ts, end_ts)
    analytics = repo.get_apps_analytics(start_date, end_date, top_n=10)
    todos = repo.list_todos("pending") if include_todos else []

    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for seg in segments:
        by_day[seg["date_key"]].append(seg)

    # Map-Reduce compression if > 55 segments and LLM is available
    compressed_days: list[str] = []
    if len(segments) > 55 and is_profile_usable(profile):
        for dkey in sorted(by_day.keys()):
            day_lines = [
                f"- [{s['category']}][{s['primary_app']}] {s['summary']}"
                for s in by_day[dkey]
            ]
            try:
                day_digest = chat_completion(
                    profile,
                    [
                        {"role": "system", "content": "请将这一天的工作记录压缩为 4-6 条关键产出要点，保留具体项目与成果，去掉重复细节。"},
                        {"role": "user", "content": repo.redact_text(f"日期 {dkey}：\n" + "\n".join(day_lines[:60]))},
                    ],
                )
                compressed_days.append(f"### {dkey}\n{day_digest}")
            except Exception:
                compressed_days.append(f"### {dkey}\n" + "\n".join(day_lines[:15]))
    else:
        for dkey in sorted(by_day.keys()):
            lines = []
            for s in by_day[dkey]:
                t1 = dt.datetime.fromtimestamp(float(s["start_ts"])).strftime("%H:%M")
                t2 = dt.datetime.fromtimestamp(float(s["end_ts"])).strftime("%H:%M")
                lines.append(f"- {t1}-{t2} [{s['category']}][{s['primary_app']}] {s['summary']}")
            compressed_days.append(f"### {dkey}\n" + "\n".join(lines))

    # Memmy layered memory enrichment: in-range Agent/Note L1 traces + relevant L2/L3/UserMemory context
    period_agent_memories: list[dict[str, Any]] = []
    long_term_memories: list[dict[str, Any]] = []
    mem_cfg = repo.get_setting("memory", {}) or {}
    if include_memories and mem_cfg.get("enabled", True) and mem_cfg.get("inject_into_reports", True):
        try:
            from backend.memory.store import MemoryStore

            mstore = MemoryStore(repo)
            in_range = mstore.list_memories_in_date_range(start_date, end_date, layers=("L1",), limit=60)
            # Exclude duplicate desktop_ocr observations already represented in activity_segments
            period_agent_memories = [m for m in in_range if m.get("source") != "desktop_ocr"][:25]

            seed_terms = [a["name"] for a in analytics["apps"][:5]]
            for s in segments[:12]:
                seed_terms.extend(s.get("keywords") or [])
            for m in period_agent_memories[:8]:
                if m.get("project_name"):
                    seed_terms.append(m["project_name"])
            recall_q = " ".join(dict.fromkeys(str(t) for t in seed_terms if t))[:220]
            max_k = int(mem_cfg.get("max_recall_items", 8))
            long_term_memories = mstore.recall(
                recall_q,
                layers=["UserMemory", "L3", "L2", "Skill"],
                limit=max(4, min(10, max_k)),
            )
        except Exception:
            period_agent_memories = []
            long_term_memories = []

    app_summary = ", ".join(f"{a['name']}({a['hours']}h)" for a in analytics["apps"][:8]) or "暂无"
    todo_lines = [f"- [{t['priority']}] {t['title']}" for t in todos[:10]]

    material = (
        f"报告周期：{REPORT_TYPE_LABELS.get(report_type, '日报')}（{start_date} 至 {end_date}）\n"
        f"统计概览：活跃时长 {analytics['kpis']['active_hours']} 小时，"
        f"空闲 {analytics['kpis']['idle_hours']} 小时，"
        f"最长连续专注 {analytics['kpis']['longest_focus_minutes']} 分钟，"
        f"记录活动 {len(segments)} 段，关联 AI/笔记轨迹 {len(period_agent_memories)} 条。\n"
        f"主要使用应用：{app_summary}\n\n"
        f"## 活动时间线记录\n"
        + ("\n\n".join(compressed_days) if compressed_days else "（该时段暂无自动活动记录）")
    )
    if period_agent_memories:
        am_lines = [
            f"- [{m['date_key']}][{m['source']}][{m['project_name'] or '常规'}] {m['title']}：{m['summary']}"
            for m in period_agent_memories
        ]
        material += "\n\n## 本周期本地 AI 助手对话与笔记轨迹（来自长期记忆库）\n" + "\n".join(am_lines)
    if long_term_memories:
        lt_lines = [
            f"- [{m['layer']}][{m['project_name'] or '通用'}] {m['title']}：{m['summary']}"
            for m in long_term_memories
        ]
        material += "\n\n## 相关长期背景记忆（项目模型 / 经验规范 / 个人偏好，供上下文参考）\n" + "\n".join(lt_lines)
    if todo_lines:
        material += "\n\n## 当前未完成待办（可酌情纳入下一步计划）\n" + "\n".join(todo_lines)

    return repo.redact_text(material), {
        "segment_count": len(segments),
        "analytics": analytics,
        "todos": todos,
        "by_day": by_day,
        "agent_memories": period_agent_memories,
        "long_term_memories": long_term_memories,
    }


def _build_offline_fallback_report(
    report_type: str,
    range_start: str,
    range_end: str,
    template_name: str,
    meta: dict[str, Any],
) -> str:
    label = REPORT_TYPE_LABELS.get(report_type, "日报")
    kpis = meta["analytics"]["kpis"]
    apps = meta["analytics"]["apps"][:6]
    by_day = meta["by_day"]
    todos = meta["todos"][:6]

    lines = [
        f"# {range_start[:10]} {label}（{template_name}）",
        "",
        f"> 注：当前未配置自定义大模型，以下基于本地记录自动汇总生成。可在「模型与设置」接入模型以获得深度润色。",
        "",
        "## 一、工作时长概览",
        f"- 统计范围：`{range_start}` 至 `{range_end}`",
        f"- 累计活跃时长：**{kpis['active_hours']} 小时**（最长连续专注 {kpis['longest_focus_minutes']} 分钟，共 {meta['segment_count']} 段活动）",
    ]
    if apps:
        lines.append("- 主要使用工具：" + "、".join(f"{a['name']}（{a['hours']}h）" for a in apps))

    lines.extend(["", "## 二、核心工作记录"])
    if by_day:
        idx = 1
        for dkey in sorted(by_day.keys()):
            if len(by_day) > 1:
                lines.append(f"\n### {dkey}")
            for seg in by_day[dkey]:
                t1 = dt.datetime.fromtimestamp(float(seg["start_ts"])).strftime("%H:%M")
                lines.append(f"{idx}. **[{seg['category']}]**（{t1} · {seg['primary_app']}）{seg['summary']}")
                idx += 1
    else:
        lines.append("- 该时间范围内暂无记录，请确认后台采集已开启或手动补充活动记录。")

    agent_mems = meta.get("agent_memories") or []
    if agent_mems:
        lines.extend(["", "## 关联 AI 助手与笔记记忆"])
        for m in agent_mems[:12]:
            lines.append(f"- **[{m['source']}]** {m['title']}：{m['summary']}")

    if todos:
        lines.extend(["", "## 三、待办与下一步计划"])
        for t in todos:
            lines.append(f"- [ ] {t['title']}")

    return "\n".join(lines) + "\n"


def stream_generate_report(
    repo: Repository,
    report_type: str,
    range_start: str,
    range_end: str,
    template_id: int | None,
    custom_instruction: str = "",
    include_todos: bool = True,
    trigger_source: str = "manual",
    include_memories: bool = True,
) -> Generator[dict[str, Any], None, None]:
    """Stream report chunks and persist the completed report into SQLite."""
    start_ts, end_ts, start_date, end_date = parse_range_timestamps(range_start, range_end)
    tpl = repo.get_template(template_id) if template_id else None
    if tpl is None:
        all_tpls = repo.list_templates()
        tpl = all_tpls[0] if all_tpls else {
            "id": None,
            "name": "今日工作成果",
            "system_prompt": "请整理成清晰简洁的 Markdown 工作日报。",
        }

    user_profile = repo.get_setting("user_profile", {})
    global_instr = str(repo.get_setting("custom_instruction", "") or "").strip()
    merged_instr = "\n".join(x for x in (global_instr, custom_instruction.strip()) if x)
    profile = resolve_llm_profile(repo, purpose="report")

    material, meta = _build_material_bundle(
        repo, report_type, start_ts, end_ts, start_date, end_date, include_todos, profile, include_memories=include_memories
    )

    label = REPORT_TYPE_LABELS.get(report_type, "日报")
    title_date = start_date if start_date == end_date else f"{start_date}_{end_date}"
    title = f"{title_date} {label} - {tpl['name']}"

    chunks: list[str] = []
    if is_profile_usable(profile):
        profile_lines = []
        if user_profile.get("name"):
            profile_lines.append(f"汇报人：{user_profile['name']}")
        if user_profile.get("role"):
            profile_lines.append(f"岗位：{user_profile['role']}")
        if user_profile.get("team"):
            profile_lines.append(f"团队：{user_profile['team']}")
        if user_profile.get("writing_style"):
            profile_lines.append(f"偏好风格：{user_profile['writing_style']}")

        sys_prompt = (
            f"你是专业的职场汇报撰写专家，正在为用户生成「{label}」。\n"
            f"【模板要求 - {tpl['name']}】\n{tpl['system_prompt']}\n"
        )
        if profile_lines:
            sys_prompt += "\n【用户资料】\n" + "\n".join(profile_lines) + "\n"
        if merged_instr:
            sys_prompt += f"\n【用户自定义指令】\n{merged_instr}\n"
        sys_prompt += "\n请直接输出高质量 Markdown 正文，不要编造记录中不存在的事项。"

        report_profile = {
            **profile,
            "max_tokens": max(int(profile.get("max_tokens", 2048)), 8192),
            "timeout_sec": max(int(profile.get("timeout_sec", 60)), 120),
        }

        try:
            for piece in stream_chat_completion(
                report_profile,
                [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": material},
                ],
            ):
                chunks.append(piece)
                yield {"event": "chunk", "content": piece}
        except Exception as exc:
            fallback = _build_offline_fallback_report(
                report_type, range_start, range_end, tpl["name"], meta
            )
            fallback = f"> ⚠️ 模型调用失败（{exc}），已自动切换为本地结构化汇总：\n\n" + fallback
            chunks = [fallback]
            yield {"event": "chunk", "content": fallback}

        if not "".join(chunks).strip():
            fallback = _build_offline_fallback_report(
                report_type, range_start, range_end, tpl["name"], meta
            )
            fallback = "> ⚠️ 模型未返回有效正文，已自动切换为本地结构化汇总：\n\n" + fallback
            chunks = [fallback]
            yield {"event": "chunk", "content": fallback}
    else:
        fallback = _build_offline_fallback_report(
            report_type, range_start, range_end, tpl["name"], meta
        )
        chunks = [fallback]
        yield {"event": "chunk", "content": fallback}

    content_md = "".join(chunks).strip() + "\n"
    saved = repo.save_report(
        title=title,
        report_type=report_type,
        range_start=range_start,
        range_end=range_end,
        template_id=tpl.get("id"),
        template_name=tpl["name"],
        content_md=content_md,
        custom_instruction=merged_instr,
        trigger_source=trigger_source,
    )
    yield {"event": "done", "report": saved}


def generate_report_sync(
    repo: Repository,
    report_type: str,
    range_start: str,
    range_end: str,
    template_id: int | None,
    custom_instruction: str = "",
    include_todos: bool = True,
    trigger_source: str = "manual",
    include_memories: bool = True,
) -> dict[str, Any]:
    saved: dict[str, Any] | None = None
    for evt in stream_generate_report(
        repo,
        report_type,
        range_start,
        range_end,
        template_id,
        custom_instruction,
        include_todos,
        trigger_source,
        include_memories=include_memories,
    ):
        if evt.get("event") == "done":
            saved = evt["report"]
    assert saved is not None
    return saved


def _sanitize_filename(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "report.md"


def export_report_to_dir(
    content_md: str,
    output_dir: str,
    filename_pattern: str,
    report_type: str,
    template_name: str,
    overwrite_existing: bool = True,
    now: dt.datetime | None = None,
) -> Path:
    """Atomically write Markdown report to a fixed local folder."""
    cur = now or dt.datetime.now()
    out_folder = Path(output_dir).expanduser()
    out_folder.mkdir(parents=True, exist_ok=True)

    type_cn = REPORT_TYPE_LABELS.get(report_type, report_type)
    raw_name = filename_pattern.format(
        type=type_cn,
        type_en=report_type,
        date=cur.strftime("%Y-%m-%d"),
        datetime=cur.strftime("%Y-%m-%d_%H%M"),
        template=_sanitize_filename(template_name),
    )
    safe_name = _sanitize_filename(raw_name)
    if not safe_name.lower().endswith((".md", ".txt")):
        safe_name += ".md"

    target = out_folder / safe_name
    if not overwrite_existing and target.exists():
        stem = target.stem
        suffix = target.suffix
        idx = 2
        while True:
            cand = out_folder / f"{stem}_{idx}{suffix}"
            if not cand.exists():
                target = cand
                break
            idx += 1

    tmp_path = target.with_suffix(target.suffix + ".tmp")
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content_md)
    os.replace(tmp_path, target)
    return target


def ai_generate_template(repo: Repository, user_requirement: str) -> dict[str, Any]:
    """Create a structured custom report template from natural-language requirement."""
    req = user_requirement.strip()
    if not req:
        raise ValueError("请输入模板需求或样板内容")

    profile = resolve_llm_profile(repo, purpose="report")
    if is_profile_usable(profile):
        prompt = (
            f"用户希望创建一个工作汇报模板，需求如下：\n{req}\n\n"
            "请生成一个高质量的报告模板定义，严格输出 JSON：\n"
            '{"name": "模板短名称(<=12字)", "description": "适用场景一句话说明", '
            '"report_type": "daily|weekly|monthly|all", '
            '"preview_outline": "简短Markdown结构预览(3-6行)", '
            '"system_prompt": "给大模型的详细排版与撰写指令"}'
        )
        reply = chat_completion(
            profile,
            [
                {"role": "system", "content": "你是企业效率模板设计师，只输出合法JSON。"},
                {"role": "user", "content": prompt},
            ],
        )
        parsed = _extract_json_block(reply)
        if parsed and parsed.get("name") and parsed.get("system_prompt"):
            rtype = parsed.get("report_type") if parsed.get("report_type") in ("daily", "weekly", "monthly", "all") else "all"
            return repo.create_template(
                name=str(parsed["name"]).strip()[:30],
                description=str(parsed.get("description") or "").strip(),
                report_type=rtype,
                preview_outline=str(parsed.get("preview_outline") or "").strip(),
                system_prompt=str(parsed["system_prompt"]).strip(),
            )

    # Offline fallback template builder
    short_name = req[:10].replace("\n", " ") + "模板"
    return repo.create_template(
        name=short_name,
        description=f"基于自定义需求创建：{req[:50]}",
        report_type="all",
        preview_outline=f"## {short_name}\n- 核心成果\n- 推进细节\n- 下步计划",
        system_prompt=f"请严格遵循以下用户要求撰写工作报告：\n{req}",
    )
