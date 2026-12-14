import React, { useEffect, useState } from 'react';
import {
  Brain,
  Search,
  RefreshCw,
  Sparkles,
  Plus,
  Trash2,
  FolderOpen,
  Database,
  Layers,
  Webhook,
  Copy,
  Check,
  X,
  CheckCircle2,
  AlertCircle,
  BookOpen,
  UserCheck,
  Compass,
  Link2,
  Unlink,
  PlugZap,
  GitBranch,
  FileCode2,
} from 'lucide-react';
import { apiRequest } from '../api/client';
import type {
  CodeGraphHit,
  DeepLayerStats,
  MemoryItem,
  MemoryLayer,
  MemoryOverview,
} from '../types';
import { DeepSearchPanel } from '../components/DeepSearchPanel';

const LAYER_META: Record<MemoryLayer, { label: string; badge: string; desc: string }> = {
  L1: { label: 'L1 项目轨迹/需求', badge: 'bg-sky-50 text-sky-700 border-sky-200', desc: '各 AI 软件项目对话与已确认需求' },
  L2: { label: 'L2 经验/策略', badge: 'bg-violet-50 text-violet-700 border-violet-200', desc: '反复沉淀的项目排障经验与规范' },
  L3: { label: 'L3 项目世界模型', badge: 'bg-emerald-50 text-emerald-700 border-emerald-200', desc: '项目定位、架构约定与领域知识' },
  UserMemory: { label: '用户偏好/画像', badge: 'bg-amber-50 text-amber-700 border-amber-200', desc: '跨 AI 通用的个人习惯与约束偏好' },
  Skill: { label: '可复用技能', badge: 'bg-rose-50 text-rose-700 border-rose-200', desc: '标准化开发流程与操作清单' },
};

const SOURCE_LABELS: Record<string, string> = {
  deepseek_harness: 'DeepSeek Harness',
  claude_code: 'Claude Code',
  codex: 'Codex CLI',
  cursor: 'Cursor IDE',
  workbuddy: 'WorkBuddy',
  opencode: 'OpenCode',
  markdown_notes: '项目 Markdown 笔记',
  mcp_agent: 'MCP 跨软件写入',
  cli_agent: 'CLI 跨软件写入',
  webhook: 'HTTP Webhook',
  evolution: 'AI 项目提炼',
  manual: '手动录入',
};

const BRIDGE_MODE_LABELS: Record<string, string> = {
  mcp_json: '标准 MCP (stdio)',
  codex_toml: 'Codex MCP (TOML)',
  opencode_json: 'OpenCode MCP',
  skill_md: '标准 Skill + CLI/HTTP',
};

export const MemoryPage: React.FC = () => {
  const [tab, setTab] = useState<'browse' | 'deep' | 'graph' | 'models' | 'bridges'>('browse');
  const [deepFocus, setDeepFocus] = useState<{ id: string; title: string } | null>(null);
  const [deepStats, setDeepStats] = useState<DeepLayerStats | null>(null);
  const [backfilling, setBackfilling] = useState(false);
  const [overview, setOverview] = useState<MemoryOverview | null>(null);
  const [items, setItems] = useState<MemoryItem[]>([]);
  const [codeHits, setCodeHits] = useState<CodeGraphHit[]>([]);
  const [total, setTotal] = useState(0);

  // Filters & Hybrid Recall
  const [query, setQuery] = useState('');
  const [recallMode, setRecallMode] = useState(true);
  const [layerFilter, setLayerFilter] = useState<string>('');
  const [sourceFilter, setSourceFilter] = useState<string>('');
  const [projectFilter, setProjectFilter] = useState<string>('');

  // Actions state
  const [syncing, setSyncing] = useState(false);
  const [evolving, setEvolving] = useState(false);
  const [bridgingId, setBridgingId] = useState('');
  const [indexingRepo, setIndexingRepo] = useState(false);
  const [syncingAdr, setSyncingAdr] = useState(false);
  const [repoPathInput, setRepoPathInput] = useState('');
  const [toast, setToast] = useState('');
  const [copiedKey, setCopiedKey] = useState('');

  // Create modal
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState({
    layer: 'L2' as MemoryLayer,
    kind: 'manual_note',
    project_name: '',
    title: '',
    content: '',
    tags: '',
    importance: 0.8,
  });

  // Markdown notes dir config
  const [notesDir, setNotesDir] = useState('');

  const notify = (m: string) => {
    setToast(m);
    setTimeout(() => setToast(''), 4500);
  };

  const loadOverview = async () => {
    const ov = await apiRequest<MemoryOverview>('/api/memory/overview');
    setOverview(ov);
    setNotesDir(ov.settings?.markdown_notes_dir || '');
  };

  const loadItems = async (overrideRecall?: boolean) => {
    const useRecall = overrideRecall !== undefined ? overrideRecall : recallMode;
    if (useRecall && query.trim()) {
      const res = await apiRequest<{ items: MemoryItem[]; count: number; code_hits?: CodeGraphHit[] }>('/api/memory/recall', {
        method: 'POST',
        body: JSON.stringify({
          query: query.trim(),
          layers: layerFilter ? [layerFilter] : undefined,
          sources: sourceFilter ? [sourceFilter] : undefined,
          project_name: projectFilter || '',
          include_code_graph: true,
          limit: 16,
          code_limit: 8,
        }),
      });
      const filtered = res.items.filter((x) => x.source !== 'desktop_ocr');
      setItems(filtered);
      setCodeHits(res.code_hits || []);
      setTotal(filtered.length);
      return;
    }

    setCodeHits([]);
    const params = new URLSearchParams({ limit: '80' });
    if (layerFilter) params.set('layer', layerFilter);
    if (sourceFilter) params.set('source', sourceFilter);
    if (projectFilter) params.set('project', projectFilter);
    if (query.trim()) params.set('q', query.trim());
    const res = await apiRequest<{ items: MemoryItem[]; total: number }>(`/api/memory/items?${params.toString()}`);
    const filtered = res.items.filter((x) => x.source !== 'desktop_ocr');
    setItems(filtered);
    setTotal(filtered.length);
  };

  useEffect(() => {
    loadOverview();
  }, []);

  useEffect(() => {
    loadItems();
  }, [layerFilter, sourceFilter, projectFilter, recallMode]);

  const handleSyncSources = async () => {
    setSyncing(true);
    try {
      const res = await apiRequest<{ total_files_scanned: number; total_new_memories: number }>('/api/memory/sync-sources', {
        method: 'POST',
        body: JSON.stringify({}),
      });
      await Promise.all([loadOverview(), loadItems()]);
      notify(`AI 对话同步完成：扫描 ${res.total_files_scanned} 个更新文件，新增 ${res.total_new_memories} 条项目记忆`);
    } catch (e: any) {
      notify(`同步失败：${e.message}`);
    } finally {
      setSyncing(false);
    }
  };

  const loadDeepStats = async () => {
    try {
      const st = await apiRequest<DeepLayerStats>('/api/memory/deep-stats');
      setDeepStats(st);
    } catch {
      // Deep layer may not be initialized yet; leave stats empty.
    }
  };

  const handleDeepBackfill = async () => {
    setBackfilling(true);
    try {
      const res = await apiRequest<{
        memories_scanned: number;
        memories_chunked: number;
        skipped: number;
        vectors: { chunks: number; dim: number };
      }>('/api/memory/deep-backfill', {
        method: 'POST',
        body: JSON.stringify({}),
      });
      await loadDeepStats();
      notify(
        `原文回填完成：扫描 ${res.memories_scanned} 条，切片 ${res.memories_chunked} 条，` +
          `跳过 ${res.skipped} 条（原始会话已删除）；向量 ${res.vectors.chunks} 个 / ${res.vectors.dim} 维`
      );
    } catch (e: any) {
      notify(`回填失败：${e.message}`);
    } finally {
      setBackfilling(false);
    }
  };

  useEffect(() => {
    if (tab === 'bridges' || tab === 'deep') {
      loadDeepStats();
    }
  }, [tab]);

  const handleEvolve = async () => {
    setEvolving(true);
    try {
      const res = await apiRequest<any>('/api/memory/evolve', {
        method: 'POST',
        body: JSON.stringify({ scan_sources: true }),
      });
      await Promise.all([loadOverview(), loadItems()]);
      const wmNew = (res.work_memories?.created || 0) + (res.work_memories?.merged || 0);
      const l2New = (res.l2_policies?.created || 0) + (res.l2_policies?.updated || 0);
      const l3Cnt = (res.l3_world_models?.updated_projects || []).length;
      const skNew = (res.skills?.created || 0) + (res.skills?.updated || 0);
      notify(`项目记忆提炼完成：工作需求 ${wmNew}，L2 经验 ${l2New}，Skill ${skNew}，更新 L3 项目世界模型 ${l3Cnt} 个`);
    } catch (e: any) {
      notify(`提炼失败：${e.message}`);
    } finally {
      setEvolving(false);
    }
  };

  const handleBridgeAction = async (targetId: string, connect: boolean) => {
    setBridgingId(targetId);
    try {
      const endpoint = connect ? '/api/memory/bridges/connect' : '/api/memory/bridges/disconnect';
      const res = await apiRequest<{ ok: boolean; updated: { name: string }[] }>(endpoint, {
        method: 'POST',
        body: JSON.stringify({ target_id: targetId }),
      });
      await loadOverview();
      const names = (res.updated || []).map((x) => x.name).join('、') || targetId;
      notify(connect ? `已打通双核记忆获取：${names}（重启对应 AI 软件后即可调用 8 个双核记忆与代码图谱工具）` : `已断开记忆桥接：${names}`);
    } catch (e: any) {
      notify(`操作失败：${e.message}`);
    } finally {
      setBridgingId('');
    }
  };

  const handlePickRepoDir = async () => {
    const res = await apiRequest<{ path: string }>('/api/system/pick-folder', {
      method: 'POST',
      body: JSON.stringify({ initial_dir: repoPathInput }),
    });
    if (res.path) setRepoPathInput(res.path);
  };

  const handleIndexRepo = async (overridePath?: string) => {
    const target = (overridePath ?? repoPathInput).trim();
    if (!target) {
      notify('请先选择或输入本地代码仓库路径');
      return;
    }
    setIndexingRepo(true);
    try {
      const res = await apiRequest<any>('/api/memory/code-graph/index', {
        method: 'POST',
        body: JSON.stringify({ repo_path: target, mode: 'moderate', sync_adr: true }),
      });
      await loadOverview();
      notify(`代码图谱索引完成（persistence=false）：${res.project_name} (${res.nodes} 节点 / ${res.edges} 边)`);
    } catch (e: any) {
      notify(`代码图谱索引失败：${e.message}`);
    } finally {
      setIndexingRepo(false);
    }
  };

  const handleSyncAdrAll = async () => {
    setSyncingAdr(true);
    try {
      const res = await apiRequest<any>('/api/memory/code-graph/sync-adr', {
        method: 'POST',
        body: JSON.stringify({ direction: 'bidirectional' }),
      });
      await Promise.all([loadOverview(), loadItems()]);
      notify(`L3 世界模型 ⇄ ADR 双向同步完成：已同步 ${res.count || 0} 个已索引项目`);
    } catch (e: any) {
      notify(`ADR 双向同步失败：${e.message}`);
    } finally {
      setSyncingAdr(false);
    }
  };

  const handlePurgeDesktop = async () => {
    const res = await apiRequest<{ deleted: number }>('/api/memory/purge-desktop', {
      method: 'POST',
      body: JSON.stringify({}),
    });
    await Promise.all([loadOverview(), loadItems()]);
    notify(`已清理旧的桌面操作记忆 ${res.deleted} 条，当前记忆库仅保留各 AI Agent 项目记忆`);
  };

  const handleCreate = async () => {
    if (!form.content.trim()) return;
    await apiRequest('/api/memory/items', {
      method: 'POST',
      body: JSON.stringify({
        layer: form.layer,
        kind: form.kind,
        project_name: form.project_name.trim(),
        title: form.title.trim(),
        content: form.content.trim(),
        tags: form.tags
          .split(/[,，\s]+/)
          .map((t) => t.trim())
          .filter(Boolean),
        importance: form.importance,
      }),
    });
    setShowCreate(false);
    setForm({ layer: 'L2', kind: 'manual_note', project_name: '', title: '', content: '', tags: '', importance: 0.8 });
    await Promise.all([loadOverview(), loadItems()]);
    notify('项目记忆已保存，所有已打通的 AI 软件可立即检索到');
  };

  const handleDelete = async (id: string) => {
    if (!confirm('确认永久删除该条记忆？')) return;
    await apiRequest(`/api/memory/items/${id}`, { method: 'DELETE' });
    await Promise.all([loadOverview(), loadItems()]);
    notify('已删除记忆');
  };

  const handleToggleSource = async (sourceId: string, currentlyEnabled: boolean) => {
    if (!overview) return;
    const current = overview.settings?.enabled_sources || [];
    const next = currentlyEnabled ? current.filter((x) => x !== sourceId) : [...new Set([...current, sourceId])];
    await apiRequest('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({ memory: { enabled_sources: next } }),
    });
    await loadOverview();
    notify(currentlyEnabled ? `已停用采集源 ${sourceId}` : `已启用采集源 ${sourceId}`);
  };

  const handleSaveNotesDir = async () => {
    await apiRequest('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({ memory: { markdown_notes_dir: notesDir.trim() } }),
    });
    await loadOverview();
    notify('项目 Markdown 笔记目录已保存');
  };

  const handlePickNotesDir = async () => {
    const res = await apiRequest<{ path: string }>('/api/system/pick-folder', {
      method: 'POST',
      body: JSON.stringify({ initial_dir: notesDir }),
    });
    if (res.path) setNotesDir(res.path);
  };

  const copyText = (key: string, text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(''), 2000);
  };

  const stats = overview?.stats;
  const bridges = overview?.bridges;
  const connectedCount = (bridges?.items || []).filter((b) => b.connected).length;
  const detectedBridgeCount = (bridges?.items || []).filter((b) => b.detected).length;
  const legacyDesktopCount = stats?.by_source?.desktop_ocr || 0;

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex flex-wrap items-center gap-2 text-lg font-bold text-slate-900">
            <Brain className="h-5 w-5 text-emerald-600" /> 跨 AI 项目长期记忆中心
            <span className="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-[11px] font-semibold text-indigo-700">
              <GitBranch className="h-3 w-3" />
              {overview?.code_graph?.available
                ? `双核代码图谱已就绪 (${overview.code_graph.indexed_count} 仓库 · persistence: false)`
                : '双核代码图谱待检测'}
            </span>
          </h1>
          <p className="text-xs text-slate-500">
            代码知识图谱 (codebase-memory-mcp) + 跨 AI 对话决策记忆双核合一，L3 世界模型 ⇄ ADR 双向同步，零 OpenClaw、零仓库污染
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => handleBridgeAction('all', true)}
            disabled={bridgingId !== ''}
            className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs font-semibold text-emerald-700 hover:bg-emerald-100 disabled:opacity-50"
          >
            <PlugZap className="h-3.5 w-3.5" />
            {bridgingId === 'all' ? '打通中...' : `一键打通全部 AI (${connectedCount}/${detectedBridgeCount})`}
          </button>
          <button
            onClick={handleSyncSources}
            disabled={syncing}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
            {syncing ? '同步中...' : '同步各 AI 对话'}
          </button>
          <button
            onClick={handleEvolve}
            disabled={evolving}
            className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-50"
          >
            <Sparkles className="h-3.5 w-3.5" />
            {evolving ? '提炼项目中...' : '提炼项目知识 (L1→L2/L3)'}
          </button>
        </div>
      </div>

      {legacyDesktopCount > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs text-amber-800">
          <span>检测到旧版本写入的 {legacyDesktopCount} 条电脑桌面 OCR 记忆（现已默认停用桌面操作入库）。</span>
          <button
            onClick={handlePurgeDesktop}
            className="rounded-lg bg-amber-600 px-3 py-1 text-[11px] font-medium text-white hover:bg-amber-700"
          >
            一键清理桌面操作记忆
          </button>
        </div>
      )}

      {toast && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs text-emerald-800">
          {toast}
        </div>
      )}

      {/* KPI Layer Cards */}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        {(['L1', 'L2', 'L3', 'UserMemory', 'Skill'] as MemoryLayer[]).map((layer) => {
          const meta = LAYER_META[layer];
          const count = stats?.by_layer?.[layer] ?? 0;
          const activeCard = layerFilter === layer;
          return (
            <button
              key={layer}
              onClick={() => {
                setTab('browse');
                setLayerFilter(activeCard ? '' : layer);
              }}
              className={`rounded-2xl border p-3.5 text-left transition ${
                activeCard
                  ? 'border-emerald-500 bg-emerald-50/60 shadow-sm'
                  : 'border-slate-200/80 bg-white hover:border-slate-300'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className={`rounded-md border px-1.5 py-0.5 text-[10px] font-semibold ${meta.badge}`}>
                  {meta.label}
                </span>
                <span className="text-lg font-bold text-slate-900">{count}</span>
              </div>
              <div className="mt-2 truncate text-[11px] text-slate-400">{meta.desc}</div>
            </button>
          );
        })}
      </div>

      {/* Sub Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
        <div className="flex flex-wrap gap-2">
          {(
            [
              ['browse', '双核记忆检索', Layers],
              ['deep', '深度检索 (原文切片)', Sparkles],
              ['graph', `代码图谱 & ADR (${overview?.code_graph?.indexed_count ?? 0})`, GitBranch],
              ['models', '项目世界模型 (L3) & 经验库', Compass],
              ['bridges', `打通各 AI 软件 (${connectedCount}/${detectedBridgeCount})`, Database],
            ] as const
          ).map(([k, lbl, Icon]) => (
            <button
              key={k}
              onClick={() => setTab(k)}
              className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-medium transition ${
                tab === k
                  ? 'bg-emerald-600 text-white shadow-sm'
                  : 'bg-white text-slate-600 hover:bg-slate-100'
              }`}
            >
              <Icon className="h-3.5 w-3.5" /> {lbl}
            </button>
          ))}
        </div>

        <button
          onClick={() => setShowCreate(true)}
          className="inline-flex items-center gap-1 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-700 hover:bg-emerald-100"
        >
          <Plus className="h-3.5 w-3.5" /> 新增项目记忆
        </button>
      </div>

      {/* TAB 1: Browse & Hybrid Recall */}
      {tab === 'browse' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-slate-200/80 bg-white p-3.5 shadow-sm">
            <div className="relative flex-1 min-w-[220px]">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && loadItems()}
                placeholder={recallMode ? '输入项目问题测试跨 AI 混合召回（FTS5 + TF-IDF + RRF + MMR）...' : '按项目名、标题、决策内容搜索记忆...'}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 py-2 pl-9 pr-3 text-xs outline-none focus:border-emerald-500 focus:bg-white"
              />
            </div>

            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50/70 px-3 py-2 text-xs font-medium text-indigo-800">
              <input
                type="checkbox"
                checked={recallMode}
                onChange={(e) => setRecallMode(e.target.checked)}
                className="accent-indigo-600"
              />
              双核召回 (对话 + 代码图谱)
            </label>

            <select
              value={sourceFilter}
              onChange={(e) => setSourceFilter(e.target.value)}
              className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700"
            >
              <option value="">全部 AI 来源</option>
              {Object.entries(SOURCE_LABELS).map(([k, v]) => (
                <option key={k} value={k}>{v}</option>
              ))}
            </select>

            <select
              value={projectFilter}
              onChange={(e) => setProjectFilter(e.target.value)}
              className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700"
            >
              <option value="">全部项目</option>
              {(stats?.projects || []).map((p) => (
                <option key={p.name} value={p.name}>{p.name} ({p.count})</option>
              ))}
            </select>

            <button
              onClick={() => loadItems()}
              className="rounded-xl bg-slate-900 px-4 py-2 text-xs font-medium text-white hover:bg-slate-800"
            >
              {recallMode ? '测试召回' : '搜索'}
            </button>
          </div>

          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>
              共 {total} 条 AI 项目记忆
              {layerFilter && ` · 层级：${LAYER_META[layerFilter as MemoryLayer]?.label || layerFilter}`}
              {recallMode && query.trim() && ' · 已启用 FTS5 + N-gram TF-IDF + RRF + MMR 去重'}
            </span>
            {(layerFilter || sourceFilter || projectFilter || query) && (
              <button
                onClick={() => {
                  setLayerFilter('');
                  setSourceFilter('');
                  setProjectFilter('');
                  setQuery('');
                }}
                className="text-emerald-600 hover:underline"
              >
                清除筛选
              </button>
            )}
          </div>

          {recallMode && codeHits.length > 0 && (
            <div className="rounded-2xl border border-indigo-200 bg-indigo-50/50 p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-xs font-semibold text-indigo-900">
                  <FileCode2 className="h-4 w-4 text-indigo-600" />
                  实时代码知识图谱命中（{codeHits.length} 个符号 / 路由）
                </span>
                <span className="text-[10px] text-indigo-600">codebase-memory-mcp · 双路融合召回</span>
              </div>
              <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                {codeHits.map((c, idx) => (
                  <div
                    key={`${c.cbm_project}-${c.qn}-${idx}`}
                    className="rounded-xl border border-indigo-200/70 bg-white px-3 py-2 text-xs"
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700">
                        {c.label || 'Symbol'}
                      </span>
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                        {c.project_name}
                      </span>
                      <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] text-emerald-700">
                        {c.search_mode}
                      </span>
                    </div>
                    <div className="mt-1 font-mono text-[11px] font-semibold text-slate-900 truncate" title={c.qn}>
                      {c.symbol || c.qn}
                    </div>
                    {c.file && (
                      <div className="mt-0.5 font-mono text-[10px] text-slate-500 truncate" title={`${c.file}:${c.lines}`}>
                        {c.file}{c.lines ? `:${c.lines}` : ''}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          {items.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-slate-300 bg-white py-12 text-center text-xs text-slate-400">
              暂无符合条件的 AI 项目记忆。点击右上角「同步各 AI 对话」或「提炼项目知识」即可从 Cursor / Claude Code / Codex / DSH / WorkBuddy 自动提取项目上下文。
            </div>
          ) : (
            <div className="space-y-3">
              {items.map((m) => {
                const lmeta = LAYER_META[m.layer] || LAYER_META.L1;
                return (
                  <div
                    key={m.id}
                    className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm transition hover:border-slate-300"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold ${lmeta.badge}`}>
                          {lmeta.label}
                        </span>
                        <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[10px] text-slate-600">
                          {SOURCE_LABELS[m.source] || m.source}
                        </span>
                        {m.project_name && (
                          <span className="rounded-md bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
                            {m.project_name}
                          </span>
                        )}
                        <span className="text-[11px] text-slate-400">{m.date_key}</span>
                        {typeof m.score === 'number' && (
                          <span className="rounded-md bg-amber-50 px-2 py-0.5 text-[10px] font-mono text-amber-700">
                            score {m.score.toFixed(4)} {m.routes ? `(${m.routes.join('+')})` : ''}
                          </span>
                        )}
                      </div>
                      <button
                        onClick={() => handleDelete(m.id)}
                        className="rounded-lg p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                        title="删除记忆"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>

                    <div className="mt-2 text-sm font-semibold text-slate-900">{m.title}</div>
                    <div className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-slate-600">
                      {m.content.length > 420 ? `${m.content.slice(0, 420)}…` : m.content}
                    </div>

                    {m.evidence_quote && (
                      <div className="mt-2 rounded-lg border-l-2 border-emerald-400 bg-slate-50 px-2.5 py-1.5 text-[11px] text-slate-500">
                        原始需求摘录：{m.evidence_quote}
                      </div>
                    )}

                    {m.tags && m.tags.length > 0 && (
                      <div className="mt-2.5 flex flex-wrap gap-1.5">
                        {m.tags.map((t, idx) => (
                          <span
                            key={`${m.id}-${idx}`}
                            className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-500"
                          >
                            #{t}
                          </span>
                        ))}
                      </div>
                    )}

                    <div className="mt-2.5 flex flex-wrap items-center gap-2">
                      <button
                        onClick={() => {
                          setDeepFocus({ id: m.id, title: m.title });
                          setTab('deep');
                        }}
                        className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50/70 px-2 py-1 text-[11px] font-medium text-emerald-700 hover:bg-emerald-100"
                        title="这条记忆的 content 是截断摘要，深挖可取回完整原文"
                      >
                        <Sparkles className="h-3 w-3" /> 深挖原文
                      </button>
                      {m.content.length > 420 && (
                        <span className="text-[10px] text-slate-400">
                          内容已截断（{m.content.length} 字），可深挖完整原文
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* TAB: Deep retrieval over full raw source chunks */}
      {tab === 'deep' && (
        <DeepSearchPanel
          focusMemoryId={deepFocus?.id}
          focusMemoryTitle={deepFocus?.title}
          onClearFocus={() => setDeepFocus(null)}
          notify={notify}
        />
      )}

      {/* TAB 2: Dual-Core Code Knowledge Graph & ADR */}
      {tab === 'graph' && (
        <div className="space-y-4">
          <div className="rounded-2xl border border-indigo-200/80 bg-white p-5 shadow-sm space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <GitBranch className="h-4 w-4 text-indigo-600" />
                <span className="text-sm font-semibold text-slate-900">双核代码知识图谱引擎 (codebase-memory-mcp)</span>
                {overview?.code_graph?.available ? (
                  <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
                    <CheckCircle2 className="h-3 w-3" /> 已就绪 · {overview.code_graph.version || 'CLI'}
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] text-amber-700">
                    <AlertCircle className="h-3 w-3" /> 未检测到本地二进制
                  </span>
                )}
                <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-600">
                  persistence: false（零仓库污染）
                </span>
              </div>
              <button
                onClick={handleSyncAdrAll}
                disabled={syncingAdr || !overview?.code_graph?.available}
                className="inline-flex items-center gap-1 rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${syncingAdr ? 'animate-spin' : ''}`} />
                {syncingAdr ? '同步 ADR 中...' : 'L3 世界模型 ⇄ ADR 双向同步'}
              </button>
            </div>
            <p className="text-xs text-slate-500">
              不运行全局 install、不写入 OpenClaw；仅通过本地 CLI 将代码符号、调用热点、路由与分节 ADR 融合进 <code>memory_search</code> / <code>memory_get_project_context</code> / L3 世界模型。
            </p>
            {overview?.code_graph?.binary_path && (
              <div className="rounded-xl bg-slate-50 px-3 py-2 font-mono text-[11px] text-slate-500 space-y-0.5">
                <div>引擎路径：{overview.code_graph.binary_path}</div>
                <div>图谱缓存：{overview.code_graph.cache_dir}（persistence=false，不写入业务仓库）</div>
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              <input
                value={repoPathInput}
                onChange={(e) => setRepoPathInput(e.target.value)}
                placeholder="输入本地代码仓库路径（如 E:\AI\本地日报软件 或 E:\UGit\SSV_AI_NPC_Demo\SSV）"
                className="flex-1 min-w-[260px] rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-mono outline-none focus:border-indigo-500 focus:bg-white"
              />
              <button
                onClick={handlePickRepoDir}
                className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 hover:bg-slate-50"
              >
                <FolderOpen className="h-3.5 w-3.5" /> 选择仓库
              </button>
              <button
                onClick={() => handleIndexRepo()}
                disabled={indexingRepo || !overview?.code_graph?.available}
                className="rounded-xl bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {indexingRepo ? '索引图谱中...' : '建立/刷新代码图谱'}
              </button>
            </div>
            {(overview?.code_graph?.indexed_projects || []).length > 0 ? (
              <div className="grid grid-cols-1 gap-2.5 pt-1 md:grid-cols-2">
                {overview!.code_graph!.indexed_projects.map((p) => (
                  <div
                    key={p.cbm_project}
                    className="flex items-center justify-between gap-2 rounded-xl border border-slate-200/70 bg-slate-50/70 px-3.5 py-2.5 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="font-semibold text-slate-800 truncate">{p.display_name}</div>
                      <div className="font-mono text-[10px] text-slate-500 truncate" title={p.root_path}>
                        {p.root_path}
                      </div>
                      <div className="mt-0.5 text-[10px] font-medium text-indigo-700">
                        {p.nodes} 代码节点 · {p.edges} 依赖/调用边
                      </div>
                    </div>
                    <button
                      onClick={() => handleIndexRepo(p.root_path)}
                      disabled={indexingRepo}
                      className="shrink-0 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] text-slate-600 hover:bg-indigo-50 hover:text-indigo-700"
                    >
                      重索引
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <div className="rounded-xl border border-dashed border-slate-200 p-4 text-xs text-slate-400">
                尚未索引任何代码仓库，选择本地仓库后点击「建立/刷新代码图谱」即可开启双核检索与 ADR 同步。
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 3: L3 Project World Models & L2 Policies & User Preferences */}
      {tab === 'models' && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-3">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Compass className="h-4 w-4 text-emerald-600" /> 项目世界模型 (L3)
            </h2>
            <p className="text-[11px] text-slate-400">
              从各 AI Agent 对话中提炼的项目定位、架构约定与领域知识；任意已打通的 AI 软件调用 <code>memory_get_project_context</code> 即可直接读取。
            </p>
            <ModelLayerList layer="L3" emptyText="尚未生成项目世界模型，请点击「提炼项目知识 (L1→L2/L3)」。" />
          </div>

          <div className="space-y-5">
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-3">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                <BookOpen className="h-4 w-4 text-violet-600" /> 项目经验与避坑策略 (L2)
              </h2>
              <ModelLayerList layer="L2" emptyText="暂无 L2 经验策略，点击「提炼项目知识」或让任意 AI 通过 memory_add 写入。" />
            </div>

            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-3">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                <UserCheck className="h-4 w-4 text-amber-600" /> 跨 AI 通用个人偏好 (UserMemory)
              </h2>
              <ModelLayerList layer="UserMemory" emptyText="暂无个人偏好记录，同步 AI 对话时会自动识别稳定偏好，也可手动新增。" />
            </div>

            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-3">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                <Sparkles className="h-4 w-4 text-rose-600" /> 可复用技能与流程 (Skill)
              </h2>
              <ModelLayerList layer="Skill" emptyText="暂无 Skill 流程记忆，点击「提炼项目知识」可从高频工具链与 L2 经验自动归纳。" />
            </div>
          </div>
        </div>
      )}

      {/* TAB 4: Cross-Agent MCP Bridges & Read-Only Scanners */}
      {tab === 'bridges' && (
        <div className="space-y-5">
          {/* Deep layer backfill */}
          <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                  <Layers className="h-4 w-4 text-emerald-600" /> 深度检索层 · 原文切片回填
                </h2>
                <p className="mt-1 text-[11px] text-slate-500">
                  把已入库记忆的<strong>完整原文</strong>按 source_ref 回读并切片建向量索引，用于检索被截断丢失的段落。
                </p>
              </div>
              <button
                onClick={handleDeepBackfill}
                disabled={backfilling}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${backfilling ? 'animate-spin' : ''}`} />
                {backfilling ? '回填中…' : '回填原文切片'}
              </button>
            </div>
            {deepStats && (
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                <div className="rounded-xl bg-slate-50 px-2.5 py-2">
                  <div className="text-[10px] text-slate-400">原文切片</div>
                  <div className="text-sm font-bold text-slate-800">{deepStats.chunks}</div>
                </div>
                <div className="rounded-xl bg-slate-50 px-2.5 py-2">
                  <div className="text-[10px] text-slate-400">覆盖记忆</div>
                  <div className="text-sm font-bold text-slate-800">
                    {deepStats.memories_with_chunks}
                  </div>
                </div>
                <div className="rounded-xl bg-slate-50 px-2.5 py-2">
                  <div className="text-[10px] text-slate-400">原文总字数</div>
                  <div className="text-sm font-bold text-slate-800">
                    {deepStats.total_chunk_chars.toLocaleString()}
                  </div>
                </div>
                <div className="rounded-xl bg-slate-50 px-2.5 py-2">
                  <div className="text-[10px] text-slate-400">向量维度</div>
                  <div className="text-sm font-bold text-slate-800">{deepStats.model.dim}</div>
                </div>
              </div>
            )}
          </div>

          {/* Section A: Outbound Cross-AI Memory Bridge (MCP + Skill) */}
          <div className="rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4 text-xs text-emerald-900">
            <div className="font-semibold">双向打通机制（零 Memmy、零 OpenClaw、不采电脑操作）：</div>
            <ul className="mt-1.5 list-disc space-y-1 pl-5 text-emerald-800/90">
              <li><b>写入侧（只读聚合）</b>：定期增量扫描本机各 AI 工具的项目对话，自动提炼项目需求、L2 经验与 L3 项目世界模型。</li>
              <li><b>读取侧（标准 MCP + Skill）</b>：每个 AI 软件通过标准 MCP stdio / Skill 直连同一份本地 SQLite WAL 数据库——<b>即使日报软件未打开</b>，Cursor、Claude Code、Codex、DSH、WorkBuddy 也能实时检索彼此沉淀的项目记忆！</li>
            </ul>
          </div>

          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                <PlugZap className="h-4 w-4 text-emerald-600" /> AI 软件记忆获取打通（MCP / Skill 一键接入）
              </h2>
              <button
                onClick={() => handleBridgeAction('all', true)}
                disabled={bridgingId !== ''}
                className="rounded-xl bg-emerald-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                一键打通全部已安装 AI
              </button>
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {(bridges?.items || []).map((b) => (
                <div
                  key={b.id}
                  className="flex flex-col justify-between rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-slate-900">{b.name}</span>
                        <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[10px] text-slate-600">
                          {BRIDGE_MODE_LABELS[b.mode] || b.mode}
                        </span>
                        {b.connected ? (
                          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
                            <CheckCircle2 className="h-3 w-3" /> 已打通
                          </span>
                        ) : b.detected ? (
                          <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] text-amber-700">
                            <AlertCircle className="h-3 w-3" /> 未接入
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-400">
                            未检测到
                          </span>
                        )}
                      </div>

                      {b.connected ? (
                        <button
                          onClick={() => handleBridgeAction(b.id, false)}
                          disabled={bridgingId !== ''}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] font-medium text-slate-600 hover:bg-rose-50 hover:text-rose-600"
                        >
                          <Unlink className="h-3 w-3" /> 断开
                        </button>
                      ) : (
                        <button
                          onClick={() => handleBridgeAction(b.id, true)}
                          disabled={bridgingId !== ''}
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-emerald-700"
                        >
                          <Link2 className="h-3 w-3" /> 一键打通
                        </button>
                      )}
                    </div>
                    <p className="mt-1.5 text-xs text-slate-500">{b.description}</p>
                    <div className="mt-2 truncate rounded-lg bg-slate-50 px-2.5 py-1 font-mono text-[10px] text-slate-500" title={b.config_path}>
                      {b.config_path}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Copyable Standard MCP Snippets for any other AI tool (Windsurf/Trae/Cline/Roo) */}
          {bridges && (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-800">通用 MCP stdio 配置（Windsurf / Trae / Cline 等离线直连）</span>
                  <button
                    onClick={() => copyText('stdio', bridges.stdio_config_snippet)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
                  >
                    {copiedKey === 'stdio' ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
                    {copiedKey === 'stdio' ? '已复制' : '复制 JSON'}
                  </button>
                </div>
                <pre className="overflow-x-auto rounded-xl bg-slate-900 p-3 text-[10px] text-emerald-300">{bridges.stdio_config_snippet}</pre>
              </div>

              <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm space-y-2">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                    <Webhook className="h-3.5 w-3.5 text-emerald-600" /> 通用 HTTP MCP / REST 接入（日报运行期间）
                  </span>
                  <button
                    onClick={() => copyText('http', bridges.http_config_snippet)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
                  >
                    {copiedKey === 'http' ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
                    {copiedKey === 'http' ? '已复制' : '复制 JSON'}
                  </button>
                </div>
                <pre className="overflow-x-auto rounded-xl bg-slate-900 p-3 text-[10px] text-sky-300">{bridges.http_config_snippet}</pre>
                <p className="text-[11px] text-slate-400">
                  暴露 8 个双核工具：<code>memory_search</code>、<code>memory_get_project_context</code>、<code>memory_add</code>、<code>memory_list_projects</code>、<code>memory_sync_agents</code>、<code>memory_index_codebase</code>、<code>memory_code_trace</code>、<code>memory_manage_adr</code>。
                </p>
              </div>
            </div>
          )}

          {/* Section B: Read-only Local AI Transcript Scanners */}
          <div className="space-y-3 pt-2">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Database className="h-4 w-4 text-emerald-600" /> 本地 AI 对话采集源（只读增量同步）
            </h2>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {(overview?.sources || []).map((src) => (
                <div
                  key={src.id}
                  className="flex flex-col justify-between rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-semibold text-slate-900">{src.name}</span>
                        {src.detected ? (
                          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
                            <CheckCircle2 className="h-3 w-3" /> 已检测到
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-500">
                            未安装/未配置
                          </span>
                        )}
                      </div>
                      <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-600">
                        <input
                          type="checkbox"
                          checked={src.enabled}
                          onChange={() => handleToggleSource(src.id, src.enabled)}
                          className="accent-emerald-600"
                        />
                        采集
                      </label>
                    </div>
                    <p className="mt-1 text-xs text-slate-500">{src.description}</p>
                    {src.path && (
                      <div className="mt-2 truncate rounded-lg bg-slate-50 px-2.5 py-1 font-mono text-[10px] text-slate-500" title={src.path}>
                        {src.path}
                      </div>
                    )}
                  </div>

                  <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-2.5 text-[11px] text-slate-500">
                    <span>近期会话文件：{src.recent_files}</span>
                    <span>已入库：<b className="text-slate-800">{src.ingested_count}</b> 条</span>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Markdown Notes Folder Config */}
          <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm space-y-2.5">
            <div className="text-xs font-semibold text-slate-900">可选：项目 Markdown / Obsidian 文档目录</div>
            <div className="flex flex-wrap gap-2">
              <input
                value={notesDir}
                onChange={(e) => setNotesDir(e.target.value)}
                placeholder="例如 D:\Docs\Projects（留空则不扫描）"
                className="flex-1 min-w-[240px] rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-mono outline-none focus:border-emerald-500 focus:bg-white"
              />
              <button
                onClick={handlePickNotesDir}
                className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 hover:bg-slate-50"
              >
                <FolderOpen className="h-3.5 w-3.5" /> 选择目录
              </button>
              <button
                onClick={handleSaveNotesDir}
                className="rounded-xl bg-emerald-600 px-4 py-2 text-xs font-medium text-white hover:bg-emerald-700"
              >
                保存目录
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Create Memory Modal */}
      {showCreate && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="w-full max-w-lg rounded-2xl bg-white p-5 shadow-xl space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">手动录入跨 AI 项目记忆</h3>
              <button onClick={() => setShowCreate(false)} className="text-slate-400 hover:text-slate-700">
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-[11px] font-medium text-slate-600">记忆层级</label>
                <select
                  value={form.layer}
                  onChange={(e) => setForm({ ...form, layer: e.target.value as MemoryLayer })}
                  className="mt-1 w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs"
                >
                  {Object.entries(LAYER_META).map(([k, v]) => (
                    <option key={k} value={k}>{v.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="text-[11px] font-medium text-slate-600">所属项目</label>
                <input
                  value={form.project_name}
                  onChange={(e) => setForm({ ...form, project_name: e.target.value })}
                  placeholder="如 本地日报软件 / SSV"
                  className="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2 text-xs"
                />
              </div>
            </div>

            <div>
              <label className="text-[11px] font-medium text-slate-600">标题</label>
              <input
                value={form.title}
                onChange={(e) => setForm({ ...form, title: e.target.value })}
                placeholder="简明概括这条项目决策或经验"
                className="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2 text-xs"
              />
            </div>

            <div>
              <label className="text-[11px] font-medium text-slate-600">记忆正文</label>
              <textarea
                rows={4}
                value={form.content}
                onChange={(e) => setForm({ ...form, content: e.target.value })}
                placeholder="输入项目架构约定、踩坑结论或跨 AI 共享偏好..."
                className="mt-1 w-full rounded-xl border border-slate-200 p-3 text-xs outline-none focus:border-emerald-500"
              />
            </div>

            <div>
              <label className="text-[11px] font-medium text-slate-600">标签（空格或逗号分隔）</label>
              <input
                value={form.tags}
                onChange={(e) => setForm({ ...form, tags: e.target.value })}
                placeholder="如 UE5, 架构, 避坑"
                className="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2 text-xs"
              />
            </div>

            <div className="flex justify-end gap-2">
              <button
                onClick={() => setShowCreate(false)}
                className="rounded-xl border border-slate-200 px-4 py-2 text-xs text-slate-600"
              >
                取消
              </button>
              <button
                onClick={handleCreate}
                className="rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
              >
                保存并共享给所有 AI
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

const ModelLayerList: React.FC<{ layer: MemoryLayer; emptyText: string }> = ({ layer, emptyText }) => {
  const [rows, setRows] = useState<MemoryItem[]>([]);
  useEffect(() => {
    apiRequest<{ items: MemoryItem[] }>(`/api/memory/items?layer=${layer}&limit=20`)
      .then((res) => setRows(res.items.filter((x) => x.source !== 'desktop_ocr')))
      .catch(() => {});
  }, [layer]);

  if (rows.length === 0) {
    return <div className="rounded-xl border border-dashed border-slate-200 p-4 text-xs text-slate-400">{emptyText}</div>;
  }
  return (
    <div className="space-y-2.5">
      {rows.map((item) => (
        <div key={item.id} className="rounded-xl border border-slate-200/70 bg-slate-50/70 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="text-xs font-semibold text-slate-900">{item.title}</div>
            <span className="text-[10px] text-slate-400">{item.date_key}</span>
          </div>
          <div className="mt-1.5 whitespace-pre-wrap text-xs leading-relaxed text-slate-600">
            {item.content.length > 500 ? `${item.content.slice(0, 500)}…` : item.content}
          </div>
        </div>
      ))}
    </div>
  );
};
