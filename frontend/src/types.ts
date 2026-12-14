export type NavKey =
  | 'home'
  | 'todos'
  | 'reports'
  | 'timeline'
  | 'memory'
  | 'heatmap'
  | 'apps'
  | 'history'
  | 'privacy'
  | 'settings';

export interface CollectorStatus {
  running: boolean;
  paused: boolean;
  current_window: {
    process_name: string;
    app_display_name: string;
    window_title: string;
    idle_seconds: number;
    is_locked: boolean;
  };
  ocr: {
    python_exe: string;
    python_exists: boolean;
    model_dir: string;
    model_dir_exists: boolean;
    missing_models: string[];
    ready: boolean;
    worker_running: boolean;
    load_ms: number | null;
    last_error: string;
  };
  stats: {
    heartbeats: number;
    ocr_runs: number;
    ocr_skipped_static: number;
    ocr_skipped_privacy: number;
    segments_created: number;
    last_ocr_ms: number;
    last_ocr_at: number | null;
    last_error: string;
  };
}

export interface DaySlotSeries {
  date_key: string;
  record_count: number;
  focus_hours: number;
  slots: number[]; // 48 half-hour buckets (minutes)
}

export interface TodayDashboard {
  date_key: string;
  overview_text: string;
  record_count: number;
  focus_hours: number;
  primary_work: string;
  category_breakdown: { category: string; hours: number }[];
  slot_series: DaySlotSeries[];
}

export interface ActivitySegment {
  id: number;
  start_ts: number;
  end_ts: number;
  duration_sec: number;
  date_key: string;
  primary_app: string;
  category: string;
  summary: string;
  keywords: string[];
  raw_context: {
    apps?: { name: string; seconds: number }[];
    titles?: string[];
    ocr_preview?: string;
    snapshot_count?: number;
  };
  source: 'auto' | 'manual';
  summary_status: 'llm' | 'fallback' | 'edited';
}

export interface TimelineResponse {
  date_key: string;
  record_count: number;
  focus_hours: number;
  active_span: string;
  category_distribution: {
    category: string;
    duration_sec: number;
    hours: number;
    percent: number;
  }[];
  word_cloud: { name: string; value: number }[];
  segments: ActivitySegment[];
}

export interface ReportTemplate {
  id: number;
  name: string;
  description: string;
  report_type: 'daily' | 'weekly' | 'monthly' | 'all';
  preview_outline: string;
  system_prompt: string;
  is_builtin: number;
}

export interface ReportRecord {
  id: number;
  title: string;
  report_type: 'daily' | 'weekly' | 'monthly';
  range_start: string;
  range_end: string;
  template_id: number | null;
  template_name: string;
  content_md: string;
  custom_instruction: string;
  trigger_source: 'manual' | 'scheduled';
  exported_path: string | null;
  created_at: number;
  updated_at: number;
}

export interface ScheduledJob {
  id: number;
  name: string;
  enabled: number;
  report_type: 'daily' | 'weekly' | 'monthly';
  schedule_kind: 'daily' | 'weekly' | 'monthly';
  run_time: string;
  weekday: number | null;
  month_day: number | null;
  template_id: number | null;
  output_dir: string;
  filename_pattern: string;
  overwrite_existing: number;
  catch_up_missed: number;
  include_todos: number;
  custom_instruction: string;
  last_run_key: string | null;
  last_run_at: number | null;
  last_status: string | null;
  last_output_path: string | null;
}

export interface TodoItem {
  id: number;
  title: string;
  notes: string;
  status: 'pending' | 'done';
  priority: 'low' | 'medium' | 'high';
  category: string;
  due_date: string | null;
  source: 'manual' | 'ai';
  created_at: number;
  completed_at: number | null;
}

export interface HeatmapData {
  year: number;
  total_hours: number;
  active_days: number;
  daily_calendar: { date: string; hours: number }[];
  week_hour_matrix: number[][]; // 7x24
}

export interface AppsAnalytics {
  range: { start_date: string; end_date: string };
  kpis: {
    total_apps: number;
    active_hours: number;
    idle_hours: number;
    daily_avg_hours: number;
    app_switches: number;
    longest_focus_minutes: number;
  };
  apps: {
    name: string;
    category: string;
    duration_sec: number;
    hours: number;
    minutes: number;
    switches: number;
  }[];
  categories: { name: string; hours: number }[];
  period_flow: {
    periods: { name: string; hours: number }[];
    nodes: { name: string }[];
    links: { source: string; target: string; value: number }[];
  };
  switch_flow: {
    nodes: { name: string }[];
    links: { source: string; target: string; value: number }[];
  };
}

export interface PrivacyRule {
  id: number;
  rule_type: 'app_blacklist' | 'title_regex' | 'text_redact' | 'text_replace';
  pattern: string;
  replacement: string;
  enabled: number;
}

export interface LlmProfile {
  id: string;
  name: string;
  base_url: string;
  api_key: string;
  model: string;
  temperature: number;
  max_tokens: number;
  timeout_sec: number;
}

export interface AppSettings {
  user_profile: {
    name: string;
    role: string;
    team: string;
    writing_style: string;
  };
  custom_instruction: string;
  llm: {
    profiles: LlmProfile[];
    summary_profile_id: string;
    report_profile_id: string;
  };
  ocr: {
    tool_dir: string;
    python_exe: string;
    model_dir: string;
    enabled: boolean;
    capture_mode: 'active_window' | 'primary_screen';
    capture_interval_sec: number;
    window_settle_sec: number;
    change_threshold: number;
    max_ocr_retention_days: number;
  };
  capture: {
    enabled: boolean;
    poll_interval_sec: number;
    heartbeat_pulsetime_sec: number;
    afk_threshold_sec: number;
    segment_interval_sec: number;
    min_segment_active_sec: number;
    pause_on_lock: boolean;
    destroy_screenshot_immediately: boolean;
    autostart: boolean;
  };
  timeline: {
    replay_interval_ms: number;
    auto_refresh_sec: number;
    show_seconds: boolean;
  };
  memory?: {
    enabled: boolean;
    auto_sync_interval_sec: number;
    auto_extract_from_segments: boolean;
    inject_into_reports: boolean;
    inject_into_chat: boolean;
    max_recall_items: number;
    enabled_sources: string[];
    markdown_notes_dir: string;
  };
  category_rules: {
    category: string;
    color: string;
    apps: string[];
    title_keywords: string[];
  }[];
  default_report_output_dir: string;
}

export type MemoryLayer = 'L1' | 'L2' | 'L3' | 'UserMemory' | 'Skill';

export interface MemoryItem {
  id: string;
  layer: MemoryLayer;
  kind: string;
  status: 'active' | 'archived' | 'deleted';
  source: string;
  project_name: string;
  title: string;
  content: string;
  summary: string;
  tags: string[];
  metadata: Record<string, any>;
  importance: number;
  evidence_quote: string;
  date_key: string;
  source_ref: string;
  created_at: number;
  updated_at: number;
  score?: number;
  cosine?: number;
  routes?: string[];
}

export interface DeepChunkHit {
  chunk_id: string;
  memory_id: string;
  source: string;
  source_ref: string;
  project_name: string;
  chunk_index: number;
  char_range: [number, number];
  chunk_text: string;
  memory_title: string;
  layer: string;
  date_key: string;
  score: number;
  vector_score: number;
  lexical_score: number;
  routes: string[];
}

export interface DeepLayerStats {
  chunks: number;
  vectorized_chunks: number;
  memories_with_chunks: number;
  total_chunk_chars: number;
  model: {
    provider: string;
    model: string;
    dim: number;
    vocab: number;
    doc_count: number;
  };
}

export interface MemorySourceInfo {
  id: string;
  name: string;
  kind: string;
  description: string;  path: string;
  detected: boolean;
  enabled: boolean;
  recent_files: number;
  ingested_count: number;
}

export interface MemoryBridgeItem {
  id: string;
  name: string;
  mode: 'mcp_json' | 'codex_toml' | 'skill_md' | 'opencode_json';
  description: string;
  config_path: string;
  detected: boolean;
  connected: boolean;
}

export interface MemoryBridgesInfo {
  server_name: string;
  python_exe: string;
  http_mcp_url: string;
  stdio_config_snippet: string;
  http_config_snippet: string;
  items: MemoryBridgeItem[];
}

export interface CodeGraphProjectInfo {
  cbm_project: string;
  display_name: string;
  root_path: string;
  nodes: number;
  edges: number;
  size_bytes: number;
}

export interface CodeGraphHit {
  qn: string;
  symbol: string;
  label: string;
  file: string;
  lines: string;
  score: number;
  search_mode: string;
  project_name: string;
  cbm_project: string;
  root_path: string;
}

export interface CodeGraphStatus {
  enabled: boolean;
  available: boolean;
  binary_path: string;
  version: string;
  cache_dir: string;
  persistence: boolean;
  global_install_used: boolean;
  project_roots: Record<string, string>;
  indexed_projects: CodeGraphProjectInfo[];
  indexed_count: number;
}

export interface MemoryOverview {
  stats: {
    total: number;
    today_count: number;
    by_layer: Record<MemoryLayer, number>;
    by_source: Record<string, number>;
    by_kind: Record<string, number>;
    projects: { name: string; count: number }[];
  };
  sync: {
    running: boolean;
    last_sync_at: number | null;
    last_sync_result: any;
    last_error: string;
  };
  sources: MemorySourceInfo[];
  bridges?: MemoryBridgesInfo;
  code_graph?: CodeGraphStatus;
  settings: NonNullable<AppSettings['memory']>;
}
