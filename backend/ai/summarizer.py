"""Activity segment summarization, daily digest, word cloud, todo extraction, and timeline AI chat."""

from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter, defaultdict
from typing import Any, Generator

from backend.ai.llm_client import (
    chat_completion,
    is_profile_usable,
    resolve_llm_profile,
    stream_chat_completion,
)
from backend.db.repository import Repository

VALID_CATEGORIES = ("开发", "沟通", "会议", "文档", "设计", "调研", "其他")


def _extract_json_block(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.S)
    if m:
        cleaned = m.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _extract_local_keywords(text: str, limit: int = 8) -> list[str]:
    if not text:
        return []
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9_.-]{2,20}|[\u4e00-\u9fff]{2,6}", text)
    stop = {
        "当前正在", "正在", "使用", "应用", "窗口", "界面", "显示", "进行", "处理", "工作",
        "相关", "内容", "包括", "以及", "一个", "没有", "可以", "这个", "那个", "需要",
        "自动记录", "系统", "文件", "打开", "查看", "编辑", "页面",
    }
    counts = Counter(t for t in tokens if t not in stop and not t.isdigit())
    return [w for w, _ in counts.most_common(limit)]


def _build_fallback_summary(
    primary_app: str, titles: list[str], ocr_snippets: list[str]
) -> tuple[str, list[str]]:
    clean_titles = [t for t in dict.fromkeys(titles) if t][:2]
    title_part = f"「{' / '.join(clean_titles)}」" if clean_titles else ""
    snippet = ""
    if ocr_snippets:
        joined = " ".join(s.replace("\n", " ") for s in ocr_snippets)
        joined = re.sub(r"\s+", " ", joined).strip()
        if joined:
            snippet = f"，屏幕主要涉及：{joined[:120]}{'…' if len(joined) > 120 else ''}"
    summary = f"正在 {primary_app} 中处理{title_part}相关工作{snippet}。"
    keywords = _extract_local_keywords(" ".join(clean_titles + ocr_snippets), limit=6)
    return summary, keywords


def summarize_window_slice(
    repo: Repository, start_ts: float, end_ts: float
) -> dict[str, Any] | None:
    """Aggregate window_events and ocr_snapshots in [start_ts, end_ts] into one activity segment."""
    events = repo.list_window_events(start_ts, end_ts, include_afk=False)
    snapshots = repo.get_unassigned_ocr_snapshots(start_ts, end_ts)
    if not events and not snapshots:
        return None

    app_dur: dict[str, float] = defaultdict(float)
    cat_dur: dict[str, float] = defaultdict(float)
    titles: list[str] = []
    actual_start = start_ts
    actual_end = end_ts

    if events:
        actual_start = max(start_ts, float(events[0]["start_ts"]))
        actual_end = min(end_ts, float(events[-1]["end_ts"]))
        for ev in events:
            dur = float(ev["duration_sec"])
            app_name = ev["app_display_name"] or ev["process_name"]
            app_dur[app_name] += dur
            cat_dur[ev["category"]] += dur
            if ev.get("window_title"):
                titles.append(ev["window_title"])
    elif snapshots:
        actual_start = float(snapshots[0]["captured_ts"])
        actual_end = float(snapshots[-1]["captured_ts"]) + 10.0
        for sn in snapshots:
            app_name = sn.get("app_display_name") or sn["process_name"]
            app_dur[app_name] += 15.0
            cat_dur[repo.classify_activity(sn["process_name"], sn.get("window_title", ""))] += 15.0
            if sn.get("window_title"):
                titles.append(sn["window_title"])

    total_active = sum(app_dur.values())
    cap_cfg = repo.get_setting("capture", {}) or {}
    min_active_sec = max(0.0, float(cap_cfg.get("min_segment_active_sec", 12)))
    if total_active < min_active_sec and not snapshots:
        return None

    primary_app = max(app_dur.items(), key=lambda kv: kv[1])[0]
    default_category = max(cat_dur.items(), key=lambda kv: kv[1])[0]
    if default_category not in VALID_CATEGORIES:
        default_category = "其他"

    ocr_snippets = [sn["ocr_text"][:500] for sn in snapshots if sn.get("ocr_text")][:6]
    raw_context = {
        "apps": [{"name": k, "seconds": round(v, 1)} for k, v in sorted(app_dur.items(), key=lambda kv: kv[1], reverse=True)[:5]],
        "titles": list(dict.fromkeys(titles))[:6],
        "ocr_preview": "\n---\n".join(s[:240] for s in ocr_snippets[:3]),
        "snapshot_count": len(snapshots),
    }

    summary, keywords = _build_fallback_summary(primary_app, titles, ocr_snippets)
    category = default_category
    status = "fallback"

    profile = resolve_llm_profile(repo, purpose="summary")
    if is_profile_usable(profile):
        t_start_str = dt.datetime.fromtimestamp(actual_start).strftime("%H:%M:%S")
        t_end_str = dt.datetime.fromtimestamp(actual_end).strftime("%H:%M:%S")
        prompt = (
            f"时段：{t_start_str} — {t_end_str}\n"
            f"应用时长：{json.dumps(raw_context['apps'], ensure_ascii=False)}\n"
            f"窗口标题：{json.dumps(raw_context['titles'], ensure_ascii=False)}\n"
            f"屏幕 OCR 文本摘录：\n{chr(10).join(ocr_snippets)[:1800]}\n\n"
            "请结合以上信息，用简洁自然的中文（1-2句话，40-110字）描述用户在这段时间具体在做什么工作"
            "（例如：“当前正在 Warp 终端中执行日报项目开发，运行了构建命令并排查启动日志”）。\n"
            f"同时从 {list(VALID_CATEGORIES)} 中选择一个最匹配的分类，并提取 2-5 个关键词。\n"
            '严格输出 JSON：{"summary": "...", "category": "开发", "keywords": ["关键词1", "关键词2"]}'
        )
        try:
            reply = chat_completion(
                profile,
                [
                    {"role": "system", "content": "你是本地个人工作记录助手，擅长将窗口标题与屏幕OCR整理成客观精准的工作时间线记录。只输出合法JSON。"},
                    {"role": "user", "content": repo.redact_text(prompt)},
                ],
            )
            parsed = _extract_json_block(reply)
            if parsed and parsed.get("summary"):
                summary = str(parsed["summary"]).strip()
                cand_cat = str(parsed.get("category", "")).strip()
                if cand_cat in VALID_CATEGORIES:
                    category = cand_cat
                if isinstance(parsed.get("keywords"), list):
                    keywords = [str(k).strip() for k in parsed["keywords"] if str(k).strip()][:6]
                status = "llm"
        except Exception:
            pass

    seg = repo.create_activity_segment(
        start_ts=actual_start,
        end_ts=max(actual_end, actual_start + 1.0),
        primary_app=primary_app,
        category=category,
        summary=summary,
        keywords=keywords,
        raw_context=raw_context,
        source="auto",
        summary_status=status,
    )
    if snapshots:
        repo.attach_ocr_to_segment([int(s["id"]) for s in snapshots], int(seg["id"]))
    return seg


def backfill_fallback_segments(repo: Repository, date_key: str | None = None) -> dict[str, Any]:
    """Use configured LLM to upgrade fallback segments to AI summaries."""
    profile = resolve_llm_profile(repo, purpose="summary")
    if not is_profile_usable(profile):
        return {"ok": False, "error": "尚未配置可用的自定义模型", "updated": 0}

    targets = repo.list_fallback_segments(date_key=date_key, limit=25)
    updated = 0
    for seg in targets:
        ctx = seg.get("raw_context") or {}
        prompt = (
            f"应用：{seg['primary_app']}\n"
            f"窗口标题：{json.dumps(ctx.get('titles', []), ensure_ascii=False)}\n"
            f"OCR 摘要：\n{ctx.get('ocr_preview', seg['summary'])}\n\n"
            f"请提炼成 1-2 句自然语言工作记录，并从 {list(VALID_CATEGORIES)} 选分类、提炼 2-5 个关键词。\n"
            '严格输出 JSON：{"summary": "...", "category": "开发", "keywords": ["..."]}'
        )
        try:
            reply = chat_completion(
                profile,
                [
                    {"role": "system", "content": "只输出合法JSON。"},
                    {"role": "user", "content": repo.redact_text(prompt)},
                ],
            )
            parsed = _extract_json_block(reply)
            if parsed and parsed.get("summary"):
                patch: dict[str, Any] = {
                    "summary": str(parsed["summary"]).strip(),
                    "summary_status": "llm",
                }
                if parsed.get("category") in VALID_CATEGORIES:
                    patch["category"] = parsed["category"]
                if isinstance(parsed.get("keywords"), list):
                    patch["keywords"] = [str(k).strip() for k in parsed["keywords"] if str(k).strip()][:6]
                repo.update_segment(int(seg["id"]), patch)
                updated += 1
        except Exception:
            continue
    return {"ok": True, "updated": updated, "total_candidates": len(targets)}


def refresh_daily_digest(repo: Repository, date_key: str) -> dict[str, Any]:
    """Generate/refresh the one-sentence overview and word cloud for a day."""
    timeline = repo.get_timeline_summary(date_key)
    segments = timeline["segments"]
    word_cloud = timeline["word_cloud"]
    if not segments:
        return repo.upsert_daily_digest(
            date_key,
            "当天尚无工作活动记录。",
            word_cloud,
            0,
        )

    fallback_overview = (
        f"当天共记录 {timeline['record_count']} 段活动，累计专注约 {timeline['focus_hours']} 小时，"
        f"活跃时段 {timeline['active_span']}。"
    )
    overview = fallback_overview

    profile = resolve_llm_profile(repo, purpose="summary")
    if is_profile_usable(profile):
        lines = [f"- [{s['category']}] {s['summary']}" for s in segments[:40]]
        prompt = (
            f"日期：{date_key}，专注时长：{timeline['focus_hours']} 小时，共 {timeline['record_count']} 段活动。\n"
            "主要活动记录：\n"
            + "\n".join(lines)
            + "\n\n请用 1 句温暖简洁的中文总结今天整体工作投入与核心方向（不超过 70 字），同时给出最多 15 个核心工作词云词条（含权重 1-10）。\n"
            '严格输出 JSON：{"overview": "...", "word_cloud": [{"name": "词条", "value": 8}]}'
        )
        try:
            reply = chat_completion(
                profile,
                [
                    {"role": "system", "content": "只输出合法JSON。"},
                    {"role": "user", "content": repo.redact_text(prompt)},
                ],
            )
            parsed = _extract_json_block(reply)
            if parsed:
                if parsed.get("overview"):
                    overview = str(parsed["overview"]).strip()
                if isinstance(parsed.get("word_cloud"), list) and parsed["word_cloud"]:
                    word_cloud = [
                        {"name": str(item.get("name", "")).strip(), "value": int(item.get("value", 5))}
                        for item in parsed["word_cloud"]
                        if item.get("name")
                    ][:30]
        except Exception:
            pass

    return repo.upsert_daily_digest(date_key, overview, word_cloud, len(segments))


def extract_todos_from_day(repo: Repository, date_key: str) -> dict[str, Any]:
    """Use LLM (or rule heuristic fallback) to extract follow-up todos from day's timeline."""
    segments = repo.list_segments_by_date(date_key)
    if not segments:
        return {"ok": True, "items": [], "message": "当天暂无活动记录可提取"}

    lines = [f"- [{s['category']}] {s['summary']}" for s in segments[:40]]
    profile = resolve_llm_profile(repo, purpose="summary")
    extracted: list[dict[str, Any]] = []

    if is_profile_usable(profile):
        prompt = (
            f"以下是用户在 {date_key} 的工作时间线：\n"
            + "\n".join(lines)
            + "\n\n请从中识别尚未完成、需要后续跟进、或值得安排到明日的待办事项（最多 5 条）。\n"
            '严格输出 JSON：{"todos": [{"title": "...", "priority": "high|medium|low", "category": "开发", "notes": "..."}]}'
        )
        try:
            reply = chat_completion(
                profile,
                [
                    {"role": "system", "content": "你是效率助理，请精准提取可执行待办，只输出合法JSON。"},
                    {"role": "user", "content": repo.redact_text(prompt)},
                ],
            )
            parsed = _extract_json_block(reply)
            if parsed and isinstance(parsed.get("todos"), list):
                for item in parsed["todos"][:5]:
                    title = str(item.get("title", "")).strip()
                    if title:
                        extracted.append(
                            {
                                "title": title,
                                "priority": item.get("priority") if item.get("priority") in ("high", "medium", "low") else "medium",
                                "category": str(item.get("category") or "工作"),
                                "notes": str(item.get("notes") or ""),
                            }
                        )
        except Exception as exc:
            return {"ok": False, "error": str(exc), "items": []}
    else:
        # Simple heuristic fallback looking for keywords like 待办/TODO/修复/跟进/未完成
        for s in segments:
            if any(k in s["summary"] for k in ("待办", "TODO", "修复", "排查", "跟进", "优化", "需求")):
                extracted.append(
                    {
                        "title": f"跟进：{s['summary'][:40]}",
                        "priority": "medium",
                        "category": s["category"],
                        "notes": f"来自 {date_key} 时间线自动识别（未配置 AI 模型时的规则提取）",
                    }
                )
                if len(extracted) >= 3:
                    break

    return {"ok": True, "items": extracted}


def stream_timeline_chat(
    repo: Repository, date_key: str, question: str, history: list[dict[str, str]] | None = None
) -> Generator[str, None, None]:
    """Stream AI Q&A grounded in a specific date's activity timeline."""
    timeline = repo.get_timeline_summary(date_key)
    segments = list(reversed(timeline["segments"]))  # chronological order
    context_lines = []
    for s in segments[:80]:
        t1 = dt.datetime.fromtimestamp(float(s["start_ts"])).strftime("%H:%M")
        t2 = dt.datetime.fromtimestamp(float(s["end_ts"])).strftime("%H:%M")
        context_lines.append(f"[{t1}-{t2}][{s['category']}][{s['primary_app']}] {s['summary']}")

    profile = resolve_llm_profile(repo, purpose="report")

    # Recall cross-day long-term memories (Memmy hybrid FTS5 + TF-IDF + RRF + MMR)
    recalled_memories: list[dict[str, Any]] = []
    try:
        mem_cfg = repo.get_setting("memory", {}) or {}
        if mem_cfg.get("enabled", True) and mem_cfg.get("inject_into_chat", True):
            from backend.memory.store import MemoryStore

            max_k = int(mem_cfg.get("max_recall_items", 8))
            recalled_memories = MemoryStore(repo).recall(question, limit=max(3, min(12, max_k)))
    except Exception:
        recalled_memories = []

    memory_lines = [
        f"- [{m['layer']}][{m['source']}][{m['date_key']}] {m['title']}：{m['summary']}"
        for m in recalled_memories
    ]

    if not is_profile_usable(profile):
        out = (
            f"当前尚未配置自定义大模型，以下为你检索 {date_key} 的原始匹配记录（共 {len(segments)} 条）：\n\n"
            + ("\n".join(f"- {ln}" for ln in context_lines[:10]) or "当天暂无记录。")
        )
        if memory_lines:
            out += "\n\n### 召回的跨日长期记忆\n" + "\n".join(memory_lines[:6])
        out += "\n\n请在左侧「模型与设置」中配置 API Key 或本地 Ollama 模型以启用完整 AI 对话。"
        yield out
        return

    system_msg = (
        f"你是用户的本地工作记忆助手。下面是用户在 {date_key} 的全部桌面工作记录"
        f"（专注时长 {timeline['focus_hours']} 小时，活跃时段 {timeline['active_span']}）：\n"
        + ("\n".join(context_lines) if context_lines else "（当天暂无活动记录）")
    )
    if memory_lines:
        system_msg += (
            "\n\n【跨日长期记忆召回（含用户偏好、项目世界模型、历史经验与本地 Agent 对话轨迹）】\n"
            + "\n".join(memory_lines)
        )
    system_msg += (
        "\n\n请严格基于以上当天记录与长期记忆回答用户提问，引用具体时间段、应用或记忆来源；"
        "如果记录中没有相关事实，请如实说明。"
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": repo.redact_text(system_msg)}]
    for turn in (history or [])[-8:]:
        if turn.get("role") in ("user", "assistant") and turn.get("content"):
            messages.append({"role": turn["role"], "content": str(turn["content"])})
    messages.append({"role": "user", "content": question})

    yield from stream_chat_completion(profile, messages)
