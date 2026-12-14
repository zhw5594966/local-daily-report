"""SQLite database schema, migrations, and default seed data."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from backend.config import DEFAULT_SETTINGS

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS window_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    duration_sec REAL NOT NULL,
    process_name TEXT NOT NULL,
    app_display_name TEXT NOT NULL,
    exe_path TEXT NOT NULL DEFAULT '',
    window_title TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '其他',
    is_afk INTEGER NOT NULL DEFAULT 0,
    date_key TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_window_events_date_start
    ON window_events(date_key, start_ts);
CREATE INDEX IF NOT EXISTS idx_window_events_afk_date
    ON window_events(is_afk, date_key);
CREATE INDEX IF NOT EXISTS idx_window_events_proc_date
    ON window_events(process_name, date_key);

CREATE TABLE IF NOT EXISTS ocr_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_ts REAL NOT NULL,
    date_key TEXT NOT NULL,
    process_name TEXT NOT NULL,
    app_display_name TEXT NOT NULL DEFAULT '',
    window_title TEXT NOT NULL DEFAULT '',
    ocr_text TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    char_count INTEGER NOT NULL DEFAULT 0,
    ocr_ms INTEGER NOT NULL DEFAULT 0,
    segment_id INTEGER NULL
);

CREATE INDEX IF NOT EXISTS idx_ocr_snapshots_date_ts
    ON ocr_snapshots(date_key, captured_ts);
CREATE INDEX IF NOT EXISTS idx_ocr_snapshots_segment
    ON ocr_snapshots(segment_id);

CREATE TABLE IF NOT EXISTS activity_segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    duration_sec REAL NOT NULL,
    date_key TEXT NOT NULL,
    primary_app TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '其他',
    summary TEXT NOT NULL,
    keywords_json TEXT NOT NULL DEFAULT '[]',
    raw_context_json TEXT NOT NULL DEFAULT '{}',
    source TEXT NOT NULL DEFAULT 'auto',
    summary_status TEXT NOT NULL DEFAULT 'fallback',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activity_segments_date_start
    ON activity_segments(date_key, start_ts DESC);
CREATE INDEX IF NOT EXISTS idx_activity_segments_category_date
    ON activity_segments(category, date_key);

CREATE TABLE IF NOT EXISTS report_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    report_type TEXT NOT NULL DEFAULT 'daily',
    preview_outline TEXT NOT NULL DEFAULT '',
    system_prompt TEXT NOT NULL,
    is_builtin INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    report_type TEXT NOT NULL,
    range_start TEXT NOT NULL,
    range_end TEXT NOT NULL,
    template_id INTEGER NULL,
    template_name TEXT NOT NULL DEFAULT '',
    content_md TEXT NOT NULL,
    custom_instruction TEXT NOT NULL DEFAULT '',
    trigger_source TEXT NOT NULL DEFAULT 'manual',
    exported_path TEXT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reports_created
    ON reports(created_at DESC);

CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    report_type TEXT NOT NULL DEFAULT 'daily',
    schedule_kind TEXT NOT NULL DEFAULT 'daily',
    run_time TEXT NOT NULL DEFAULT '18:00',
    weekday INTEGER NULL,
    month_day INTEGER NULL,
    template_id INTEGER NULL,
    output_dir TEXT NOT NULL,
    filename_pattern TEXT NOT NULL DEFAULT '{type}_{date}.md',
    overwrite_existing INTEGER NOT NULL DEFAULT 1,
    catch_up_missed INTEGER NOT NULL DEFAULT 1,
    include_todos INTEGER NOT NULL DEFAULT 1,
    custom_instruction TEXT NOT NULL DEFAULT '',
    last_run_key TEXT NULL,
    last_run_at REAL NULL,
    last_status TEXT NULL,
    last_output_path TEXT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    priority TEXT NOT NULL DEFAULT 'medium',
    category TEXT NOT NULL DEFAULT '工作',
    due_date TEXT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at REAL NOT NULL,
    completed_at REAL NULL
);

CREATE INDEX IF NOT EXISTS idx_todos_status
    ON todos(status, created_at DESC);

CREATE TABLE IF NOT EXISTS privacy_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_type TEXT NOT NULL,
    pattern TEXT NOT NULL,
    replacement TEXT NOT NULL DEFAULT '[已脱敏]',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_digests (
    date_key TEXT PRIMARY KEY,
    overview_text TEXT NOT NULL DEFAULT '',
    word_cloud_json TEXT NOT NULL DEFAULT '[]',
    segment_count INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    layer TEXT NOT NULL CHECK (layer IN ('L1', 'L2', 'L3', 'UserMemory', 'Skill')),
    kind TEXT NOT NULL DEFAULT 'trace',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived', 'deleted')),
    source TEXT NOT NULL DEFAULT 'manual',
    project_name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    content_hash TEXT NOT NULL DEFAULT '',
    importance REAL NOT NULL DEFAULT 0.5,
    evidence_quote TEXT NOT NULL DEFAULT '',
    date_key TEXT NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memories_layer_status_updated
    ON memories(layer, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_date_layer
    ON memories(date_key, layer, status);
CREATE INDEX IF NOT EXISTS idx_memories_source_ref
    ON memories(source, source_ref);
CREATE INDEX IF NOT EXISTS idx_memories_content_hash
    ON memories(content_hash, layer);
CREATE INDEX IF NOT EXISTS idx_memories_project
    ON memories(project_name, layer, status);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    memory_id UNINDEXED,
    title,
    summary,
    content,
    tags_text,
    project_name,
    search_tokens,
    tokenize = 'unicode61'
);

CREATE TABLE IF NOT EXISTS memory_source_checkpoints (
    source_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    mtime REAL NOT NULL DEFAULT 0,
    file_size INTEGER NOT NULL DEFAULT 0,
    cursor_offset INTEGER NOT NULL DEFAULT 0,
    items_ingested INTEGER NOT NULL DEFAULT 0,
    last_scanned_at REAL NOT NULL,
    PRIMARY KEY (source_id, file_path)
);

CREATE TABLE IF NOT EXISTS memory_relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_memory_id TEXT NOT NULL,
    to_memory_id TEXT NOT NULL,
    relation TEXT NOT NULL DEFAULT 'derived_from',
    strength REAL NOT NULL DEFAULT 1.0,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_relations_from
    ON memory_relations(from_memory_id);
CREATE INDEX IF NOT EXISTS idx_memory_relations_to
    ON memory_relations(to_memory_id);

-- ---------------------------------------------------------------------------
-- Deep retrieval layer: full raw source text chunks (untruncated) + vectors.
-- memories.content stays compact (scanner-truncated); this table keeps the full
-- original conversation text sliced into overlapping chunks so that a hit on a
-- compact memory can be expanded and searched at paragraph granularity.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS memory_chunks (
    id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    project_name TEXT NOT NULL DEFAULT '',
    chunk_index INTEGER NOT NULL DEFAULT 0,
    char_start INTEGER NOT NULL DEFAULT 0,
    char_end INTEGER NOT NULL DEFAULT 0,
    chunk_text TEXT NOT NULL,
    token_count INTEGER NOT NULL DEFAULT 0,
    embedding_provider TEXT NOT NULL DEFAULT 'local_ngram_svd',
    embedding_model TEXT NOT NULL DEFAULT '',
    embedding_dim INTEGER NOT NULL DEFAULT 0,
    embedding_json TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_chunks_memory
    ON memory_chunks(memory_id, chunk_index);
CREATE INDEX IF NOT EXISTS idx_memory_chunks_source_ref
    ON memory_chunks(source, source_ref);

-- Vocabulary + IDF state for the local n-gram SVD embedding model, so vectors
-- stay reproducible across process restarts and incremental ingestion.
CREATE TABLE IF NOT EXISTS memory_embed_model (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL DEFAULT 'local_ngram_svd',
    model TEXT NOT NULL DEFAULT '',
    dim INTEGER NOT NULL DEFAULT 0,
    vocab_json TEXT NOT NULL DEFAULT '{}',
    idf_json TEXT NOT NULL DEFAULT '{}',
    projection_json TEXT NOT NULL DEFAULT '',
    doc_count INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
"""


BUILTIN_TEMPLATES: list[dict[str, str]] = [
    {
        "name": "今日工作成果",
        "description": "按事项编号清晰列出今日核心产出，简洁明了，改完就能直接发群",
        "report_type": "all",
        "preview_outline": "• x年x月x日，今日工作成果\n\n1. 完成xxx核心任务，产出xxx\n2. 推进xxx事项，解决xxx问题\n3. 明日计划：xxx",
        "system_prompt": (
            "请根据提供的工作活动记录与统计数据，生成一份清晰精炼的《工作成果》报告。\n"
            "格式要求：\n"
            "1. 首行标明日期范围与标题（如“2026年11月30日，今日工作成果”）。\n"
            "2. 使用编号列表（1. 2. 3. ...）归纳最重要的 3-6 项工作成果，合并同类零碎操作，重点写“完成了什么/产出了什么”。\n"
            "3. 末尾附“下一步/待推进事项”（如有待办或未完工作）。\n"
            "4. 杜绝流水账，不要出现“打开了某软件”之类的低价值描述。"
        ),
    },
    {
        "name": "成果导向日报",
        "description": "以业务成果和价值输出为核心，弱化过程记录，适合向直属上级汇报",
        "report_type": "all",
        "preview_outline": "## 核心交付与进展\n- 【项目/模块】具体成果与影响\n\n## 问题与风险\n- 风险点及应对方案\n\n## 下阶段计划\n- 优先级排序的后续动作",
        "system_prompt": (
            "请以成果和业务价值为导向撰写工作汇报，弱化琐碎过程，强化交付结果与可量化进展。\n"
            "结构包含：『核心交付与进展』『关键问题与阻塞』『下阶段重点计划』三个部分，每条采用「【领域/项目】结论 + 关键细节」写法。"
        ),
    },
    {
        "name": "会议驱动日报",
        "description": "适用于管理者、产品经理、项目经理及跨部门协作场景，突出沟通决策",
        "report_type": "all",
        "preview_outline": "## 关键沟通与会议结论\n- 议题 / 结论 / 责任跟进\n\n## 项目推进状态\n- 各线进展同步\n\n## 待协同事项\n- 需他人配合项",
        "system_prompt": (
            "请重点提炼沟通、评审、会议和跨团队协作相关的工作记录，整理成『关键沟通与决策』『项目推进状态』『待协同与跟进项』三个板块。"
        ),
    },
    {
        "name": "AI工作轨迹日报",
        "description": "基于全天桌面活动记录自动生成，分析工作内容、时间分布与专注效率",
        "report_type": "all",
        "preview_outline": "## 全天工作总览\n- 专注时长、主攻方向、节奏评价\n\n## 分模块工作轨迹\n- 按工作主题汇总\n\n## 时间分配与效率洞察\n- 分类占比与改进建议",
        "system_prompt": (
            "请结合桌面活动时间线与应用时长统计，生成一份『AI工作轨迹分析报告』：\n"
            "1. 全天/本周期工作总览（结合真实专注时长与活跃时段）。\n"
            "2. 分主题工作轨迹拆解。\n"
            "3. 时间分布复盘与简短效率建议。"
        ),
    },
    {
        "name": "工作成果日报",
        "description": "从全天工作记录中提炼关键成果和进展，适合向领导与团队同步",
        "report_type": "all",
        "preview_outline": "### 一、已完成工作\n- ...\n### 二、进行中事项\n- ...\n### 三、明日工作计划\n- ...",
        "system_prompt": (
            "请按『一、已完成工作』『二、进行中事项（附进度）』『三、下一步计划』标准三段式结构输出，语言专业克制、条理分明。"
        ),
    },
    {
        "name": "三句话日报",
        "description": "用最短篇幅总结一天工作，适合快速同步或即时通讯打卡",
        "report_type": "daily",
        "preview_outline": "1. 今天最重要的一件事：...\n2. 额外推进了：...\n3. 明天聚焦：...",
        "system_prompt": (
            "请严格用 3 句话（最多不超过 180 字）概括今天全部工作：第 1 句写最核心产出，第 2 句写其他推进或协作，第 3 句写下一步计划。"
        ),
    },
    {
        "name": "今日亮点",
        "description": "提炼当天最值得汇报的亮点、突破与解决的难点问题",
        "report_type": "all",
        "preview_outline": "## 今日亮点\n- 关键突破与亮点产出\n\n## 解决的难点\n- 问题 -> 解决方式\n\n## 常规跟进\n- 简述其余事务",
        "system_prompt": (
            "请重点挖掘工作记录中的难点攻克、关键里程碑和亮点成果，按『核心亮点』『解决的关键问题』『其他常规推进』输出。"
        ),
    },
    {
        "name": "老板一分钟日报",
        "description": "适合向管理层快速同步，一分钟读完结论、进度与需要拍板的事项",
        "report_type": "all",
        "preview_outline": "**一句话结论**：...\n\n- ✅ 已闭环：...\n- 🔄 推进中：...\n- ⚠️ 需关注/支持：...",
        "system_prompt": (
            "请站在向高管/老板 60 秒汇报的视角编写：开头给出一句话总结论，随后仅用「已闭环」「推进中」「风险/需支持」三组要点呈现，控制在 300 字内。"
        ),
    },
    {
        "name": "TOP3日报",
        "description": "只保留最重要的三件事，过滤噪音，聚焦高优先级产出",
        "report_type": "all",
        "preview_outline": "### TOP 1：...\n### TOP 2：...\n### TOP 3：...\n\n> 备注：其余常规事务已同步推进",
        "system_prompt": (
            "请从全部活动记录中筛选投入时间最多、产出价值最高的 TOP 3 事项，每项用 2-3 行写清背景、成果和状态，其余琐碎事务一笔带过。"
        ),
    },
]


DEFAULT_PRIVACY_RULES: list[tuple[str, str, str]] = [
    ("app_blacklist", "1password.exe", ""),
    ("app_blacklist", "keepass.exe", ""),
    ("app_blacklist", "bitwarden.exe", ""),
    ("title_regex", r"(?i)(inprivate|incognito|无痕|隐私浏览|密码|password|网银|支付密码)", ""),
    ("text_redact", r"\bsk-[A-Za-z0-9_-]{16,}\b", "[API_KEY已脱敏]"),
    ("text_redact", r"(?<!\d)1[3-9]\d{9}(?!\d)", "[手机号已脱敏]"),
    ("text_redact", r"(?<!\d)[1-9]\d{5}(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)", "[证件号已脱敏]"),
]


def init_database(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(SCHEMA_SQL)
        now = time.time()

        # Seed default settings if absent
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value_json, updated_at) VALUES (?, ?, ?)",
                (key, json.dumps(value, ensure_ascii=False), now),
            )

        # Seed built-in templates if empty
        tpl_count = conn.execute("SELECT COUNT(*) FROM report_templates").fetchone()[0]
        if tpl_count == 0:
            for tpl in BUILTIN_TEMPLATES:
                conn.execute(
                    """
                    INSERT INTO report_templates
                        (name, description, report_type, preview_outline, system_prompt, is_builtin, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        tpl["name"],
                        tpl["description"],
                        tpl["report_type"],
                        tpl["preview_outline"],
                        tpl["system_prompt"],
                        now,
                        now,
                    ),
                )

        # Seed default privacy rules if empty
        rule_count = conn.execute("SELECT COUNT(*) FROM privacy_rules").fetchone()[0]
        if rule_count == 0:
            for rule_type, pattern, replacement in DEFAULT_PRIVACY_RULES:
                conn.execute(
                    """
                    INSERT INTO privacy_rules (rule_type, pattern, replacement, enabled, created_at)
                    VALUES (?, ?, ?, 1, ?)
                    """,
                    (rule_type, pattern, replacement, now),
                )

        conn.commit()
    finally:
        conn.close()
