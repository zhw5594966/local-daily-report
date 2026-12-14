"""Configuration paths and default settings for Local Daily Report Assistant."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

APP_NAME = "本地日报助手"
APP_SLUG = "LocalDailyReportAssistant"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18765


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def default_data_dir() -> Path:
    env_dir = os.environ.get("DAILY_REPORT_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    if getattr(sys, "frozen", False):
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_SLUG
    return project_root() / "data"


def default_db_path() -> Path:
    return default_data_dir() / "daily_report.db"


def default_frontend_dist() -> Path:
    return project_root() / "frontend" / "dist"


DEFAULT_CATEGORY_RULES: list[dict[str, Any]] = [
    {
        "category": "开发",
        "color": "#16a34a",
        "apps": [
            "code.exe", "cursor.exe", "windsurf.exe", "pycharm64.exe", "idea64.exe",
            "webstorm64.exe", "goland64.exe", "clion64.exe", "devenv.exe", "rider64.exe",
            "warp.exe", "windowsterminal.exe", "wt.exe", "powershell.exe", "pwsh.exe",
            "cmd.exe", "git-bash.exe", "mintty.exe", "postman.exe", "apifox.exe",
            "datagrip64.exe", "dbeaver.exe", "navicat.exe", "docker desktop.exe",
            "sublime_text.exe", "notepad++.exe", "qoder.exe", "trae.exe", "paseo.exe",
        ],
        "title_keywords": ["github", "gitlab", "localhost", "127.0.0.1", "stackoverflow", "终端", "terminal", "vscode", "debug"],
    },
    {
        "category": "沟通",
        "color": "#0ea5e9",
        "apps": [
            "wechat.exe", "weixin.exe", "qq.exe", "tim.exe", "dingtalk.exe", "feishu.exe",
            "lark.exe", "wxwork.exe", "slack.exe", "teams.exe", "ms-teams.exe",
            "discord.exe", "telegram.exe", "outlook.exe", "foxmail.exe", "thunderbird.exe",
        ],
        "title_keywords": ["微信", "钉钉", "飞书", "企业微信", "邮件", "mail", "chat"],
    },
    {
        "category": "会议",
        "color": "#8b5cf6",
        "apps": [
            "wemeetapp.exe", "zoom.exe", "voovmeeting.exe", "tencentmeeting.exe",
        ],
        "title_keywords": ["腾讯会议", "飞书会议", "钉钉会议", "zoom meeting", "会议", "评审会", "例会"],
    },
    {
        "category": "文档",
        "color": "#f59e0b",
        "apps": [
            "winword.exe", "excel.exe", "powerpnt.exe", "wps.exe", "et.exe", "wpp.exe",
            "obsidian.exe", "notion.exe", "typora.exe", "onenote.exe", "logseq.exe",
            "xmind.exe", "acrobat.exe", "foxitpdfreader.exe", "notepad.exe",
        ],
        "title_keywords": ["语雀", "飞书文档", "腾讯文档", "石墨", "notion", "confluence", "jira", "需求文档", "prd", "周报", "日报"],
    },
    {
        "category": "设计",
        "color": "#ec4899",
        "apps": [
            "figma.exe", "photoshop.exe", "illustrator.exe", "blender.exe", "maya.exe",
            "afterfx.exe", "premiere.exe", "jianyingpro.exe", "sketch.exe", "axure.exe",
        ],
        "title_keywords": ["figma", "蓝湖", "即时设计", "mastergo", "墨刀", "原型", "ui设计"],
    },
    {
        "category": "调研",
        "color": "#14b8a6",
        "apps": [
            "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "arc.exe", "360chrome.exe",
        ],
        "title_keywords": ["文档", "docs", "wikipedia", "知乎", "csdn", "掘金", "博客", "搜索", "google", "bing", "arxiv", "ai"],
    },
]


DEFAULT_SETTINGS: dict[str, Any] = {
    "user_profile": {
        "name": "",
        "role": "",
        "team": "",
        "writing_style": "客观简洁、突出成果与推进项，避免流水账",
    },
    "custom_instruction": "",
    "llm": {
        "profiles": [
            {
                "id": "default",
                "name": "默认自定义模型 (OpenAI 兼容)",
                "base_url": "https://api.deepseek.com/v1",
                "api_key": "",
                "model": "deepseek-chat",
                "temperature": 0.3,
                "max_tokens": 8192,
                "timeout_sec": 120,
            }
        ],
        "summary_profile_id": "default",
        "report_profile_id": "default",
    },
    "ocr": {
        "tool_dir": r"D:\indra-ocr-tool",
        "python_exe": r"D:\indra-ocr-tool\runtime\python.exe",
        "model_dir": r"D:\indra-ocr-tool\models",
        "enabled": True,
        "capture_mode": "active_window",  # active_window | primary_screen
        "capture_interval_sec": 30,
        "window_settle_sec": 4,
        "change_threshold": 0.025,
        "max_ocr_retention_days": 30,
    },
    "capture": {
        "enabled": True,
        "poll_interval_sec": 1.0,
        "heartbeat_pulsetime_sec": 5.0,
        "afk_threshold_sec": 180,
        "segment_interval_sec": 180,
        "min_segment_active_sec": 12,
        "pause_on_lock": True,
        "destroy_screenshot_immediately": True,
        "autostart": False,
    },
    "timeline": {
        "replay_interval_ms": 1800,
        "auto_refresh_sec": 30,
        "show_seconds": True,
    },
    "memory": {
        "enabled": True,
        "auto_sync_interval_sec": 300,
        "auto_extract_from_segments": False,
        "inject_into_reports": True,
        "inject_into_chat": True,
        "max_recall_items": 8,
        "enabled_sources": [
            "deepseek_harness",
            "claude_code",
            "codex",
            "cursor",
            "workbuddy",
            "opencode",
            "markdown_notes",
        ],
        "markdown_notes_dir": "",
        "code_graph": {
            "enabled": True,
            "binary_path": "",
            "cache_dir": "",
            "default_mode": "moderate",
            "persistence": False,
            "project_roots": {},
        },
    },
    "category_rules": DEFAULT_CATEGORY_RULES,
    "default_report_output_dir": str(default_data_dir() / "exported_reports"),
}
