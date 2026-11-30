import React, { useEffect, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Search,
  PlayCircle,
  MessageSquare,
  Download,
  Plus,
  Replace,
  Cloud,
  Sparkles,
  Trash2,
  Edit3,
  Check,
  X,
  Copy,
  Eye,
  Sliders,
} from 'lucide-react';
import {
  apiRequest,
  formatDateFriendly,
  formatTimeShort,
  shiftDateKey,
  streamPost,
  todayDateKey,
} from '../api/client';
import type { ActivitySegment, AppSettings, TimelineResponse } from '../types';

const CATEGORIES = ['全部标签', '开发', '沟通', '会议', '文档', '设计', '调研', '其他'];

function formatIntervalHuman(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '3 分钟';
  if (sec % 60 === 0) return `${sec / 60} 分钟`;
  if (sec > 60) return `${Math.floor(sec / 60)} 分 ${sec % 60} 秒`;
  return `${sec} 秒`;
}

interface Props {
  initialDate?: string;
  onOpenSettings?: () => void;
}

export const TimelinePage: React.FC<Props> = ({ initialDate, onOpenSettings }) => {
  const [dateKey, setDateKey] = useState(initialDate || todayDateKey());
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('全部标签');
  const [showCatDist, setShowCatDist] = useState(false);
  const [data, setData] = useState<TimelineResponse | null>(null);
  const [toast, setToast] = useState('');
  const [timingCfg, setTimingCfg] = useState<{
    segmentIntervalSec: number;
    replayIntervalMs: number;
    autoRefreshSec: number;
    showSeconds: boolean;
  }>({
    segmentIntervalSec: 180,
    replayIntervalMs: 1800,
    autoRefreshSec: 30,
    showSeconds: true,
  });

  // Modals / Drawers
  const [showAdd, setShowAdd] = useState(false);
  const [addForm, setAddForm] = useState({
    start_time: '09:30',
    end_time: '10:00',
    primary_app: '手动记录',
    category: '开发',
    summary: '',
  });
  const [showReplace, setShowReplace] = useState(false);
  const [replaceForm, setReplaceForm] = useState({ find_text: '', replace_with: '', save_rule: false });
  const [showWordCloud, setShowWordCloud] = useState(false);
  const [showReplay, setShowReplay] = useState(false);
  const [replayIdx, setReplayIdx] = useState(0);
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [showChat, setShowChat] = useState(false);
  const [chatHistory, setChatHistory] = useState<{ role: 'user' | 'assistant'; content: string }[]>([]);
  const [chatInput, setChatInput] = useState('');
  const [chatStreaming, setChatStreaming] = useState(false);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editSummary, setEditSummary] = useState('');
  const [editCategory, setEditCategory] = useState('开发');
  const [expandedId, setExpandedId] = useState<number | null>(null);

  useEffect(() => {
    if (initialDate) setDateKey(initialDate);
  }, [initialDate]);

  const load = async () => {
    const params = new URLSearchParams({ date: dateKey });
    if (search.trim()) params.set('q', search.trim());
    if (category !== '全部标签') params.set('category', category);
    const res = await apiRequest<TimelineResponse>(`/api/timeline?${params.toString()}`);
    setData(res);
  };

  useEffect(() => {
    apiRequest<AppSettings>('/api/settings')
      .then((s) => {
        setTimingCfg({
          segmentIntervalSec: s.capture?.segment_interval_sec ?? 180,
          replayIntervalMs: s.timeline?.replay_interval_ms ?? 1800,
          autoRefreshSec: s.timeline?.auto_refresh_sec ?? 30,
          showSeconds: s.timeline?.show_seconds ?? true,
        });
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    load();
  }, [dateKey, category]);

  useEffect(() => {
    if (timingCfg.autoRefreshSec <= 0 || dateKey !== todayDateKey()) return;
    const t = setInterval(load, timingCfg.autoRefreshSec * 1000);
    return () => clearInterval(t);
  }, [dateKey, category, search, timingCfg.autoRefreshSec]);

  const formatSegTime = (ts: number) => {
    const full = formatTimeShort(ts);
    return timingCfg.showSeconds ? full : full.slice(0, 5);
  };

  const showMsg = (m: string) => {
    setToast(m);
    setTimeout(() => setToast(''), 3000);
  };

  // Replay timer
  const chronoSegments = [...(data?.segments || [])].reverse();
  useEffect(() => {
    if (!showReplay || !replayPlaying || chronoSegments.length === 0) return;
    const timer = setInterval(() => {
      setReplayIdx((idx) => {
        if (idx + 1 >= chronoSegments.length) {
          setReplayPlaying(false);
          return idx;
        }
        return idx + 1;
      });
    }, Math.max(500, timingCfg.replayIntervalMs));
    return () => clearInterval(timer);
  }, [showReplay, replayPlaying, chronoSegments.length, timingCfg.replayIntervalMs]);

  const handleCopyRange = async (rangeKey: string) => {
    const res = await apiRequest<{ text: string }>(
      `/api/timeline/clipboard?date=${dateKey}&range=${rangeKey}`
    );
    await navigator.clipboard.writeText(res.text);
    showMsg('已复制日志到剪贴板');
  };

  const handleAddSegment = async () => {
    if (!addForm.summary.trim()) return;
    await apiRequest('/api/timeline/segments', {
      method: 'POST',
      body: JSON.stringify({ ...addForm, date_key: dateKey }),
    });
    setShowAdd(false);
    setAddForm({ ...addForm, summary: '' });
    await load();
    showMsg('已添加活动记录');
  };

  const handleReplace = async () => {
    if (!replaceForm.find_text) return;
    const res = await apiRequest<{ updated_count: number }>('/api/timeline/replace', {
      method: 'POST',
      body: JSON.stringify({ ...replaceForm, date: dateKey }),
    });
    setShowReplace(false);
    await load();
    showMsg(`已替换 ${res.updated_count} 条记录`);
  };

  const handleBackfill = async () => {
    const res = await apiRequest<{ ok: boolean; updated: number; error?: string }>('/api/timeline/backfill', {
      method: 'POST',
      body: JSON.stringify({ date: dateKey }),
    });
    if (!res.ok) {
      showMsg(res.error || '补总结失败');
    } else {
      await load();
      showMsg(`已用 AI 补总结 ${res.updated} 条记录`);
    }
  };

  const handleSaveEdit = async (seg: ActivitySegment) => {
    await apiRequest(`/api/timeline/segments/${seg.id}`, {
      method: 'PATCH',
      body: JSON.stringify({ summary: editSummary, category: editCategory }),
    });
    setEditingId(null);
    await load();
    showMsg('已更新记录');
  };

  const handleDelete = async (id: number) => {
    await apiRequest(`/api/timeline/segments/${id}`, { method: 'DELETE' });
    await load();
  };

  const handleSendChat = async () => {
    const q = chatInput.trim();
    if (!q || chatStreaming) return;
    const nextHist = [...chatHistory, { role: 'user' as const, content: q }, { role: 'assistant' as const, content: '' }];
    setChatHistory(nextHist);
    setChatInput('');
    setChatStreaming(true);
    try {
      await streamPost(
        '/api/timeline/chat',
        { date: dateKey, question: q, history: chatHistory },
        (evt) => {
          if (evt.event === 'chunk') {
            setChatHistory((prev) => {
              const copy = [...prev];
              const last = copy[copy.length - 1];
              if (last && last.role === 'assistant') {
                copy[copy.length - 1] = { ...last, content: last.content + evt.content };
              }
              return copy;
            });
          } else if (evt.event === 'error') {
            showMsg(evt.error);
          }
        }
      );
    } catch (e: any) {
      showMsg(e.message);
    } finally {
      setChatStreaming(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-slate-900">记忆时间线</h1>
          <p className="text-xs text-slate-500">查看全天工作活动轨迹，每段工作自动记成一句话，了解时间都花在了哪里</p>
        </div>
        {onOpenSettings && (
          <button
            onClick={onOpenSettings}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-600 shadow-sm hover:border-emerald-300 hover:text-emerald-700"
            title="前往设置调整归纳周期、OCR 间隔、空闲判定与回放速度"
          >
            <Sliders className="h-3.5 w-3.5 text-emerald-600" />
            <span>每 {formatIntervalHuman(timingCfg.segmentIntervalSec)}归纳 · 调整时间设置</span>
          </button>
        )}
      </div>

      {/* Top controls */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm">
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center rounded-xl border border-slate-200 bg-slate-50 px-1.5 py-1 text-xs">
            <button
              onClick={() => setDateKey(shiftDateKey(dateKey, -1))}
              className="rounded-lg p-1 hover:bg-white"
            >
              <ChevronLeft className="h-4 w-4 text-slate-600" />
            </button>
            <input
              type="date"
              value={dateKey}
              onChange={(e) => e.target.value && setDateKey(e.target.value)}
              className="bg-transparent px-2 text-xs font-medium text-slate-700 outline-none"
            />
            <span className="pr-1.5 text-slate-500">{formatDateFriendly(dateKey)}</span>
            <button
              onClick={() => setDateKey(shiftDateKey(dateKey, 1))}
              className="rounded-lg p-1 hover:bg-white"
            >
              <ChevronRight className="h-4 w-4 text-slate-600" />
            </button>
          </div>

          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && load()}
              placeholder="搜索活动..."
              className="w-48 rounded-xl border border-slate-200 bg-slate-50 py-1.5 pl-8 pr-3 text-xs outline-none focus:border-emerald-500 focus:bg-white"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => {
              setReplayIdx(0);
              setReplayPlaying(true);
              setShowReplay(true);
            }}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <PlayCircle className="h-3.5 w-3.5 text-emerald-600" /> 回放这一天
          </button>
          <button
            onClick={() => setShowChat(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <MessageSquare className="h-3.5 w-3.5 text-emerald-600" /> 与AI对话
          </button>
          <a
            href={`/api/timeline/export?date=${dateKey}&format=md`}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
            title="导出当天 Markdown"
          >
            <Download className="h-3.5 w-3.5" />
          </a>
        </div>
      </div>

      {/* Stats Strip */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-8">
            <div>
              <div className="text-xl font-bold text-slate-900">{data?.record_count ?? 0}</div>
              <div className="text-[11px] text-slate-400">记录条数</div>
            </div>
            <div>
              <div className="text-xl font-bold text-slate-900">{data?.focus_hours ?? 0}h</div>
              <div className="text-[11px] text-slate-400">专注时长</div>
            </div>
            <div>
              <div className="text-xl font-bold text-slate-900">{data?.active_span || '--:-- — --:--'}</div>
              <div className="text-[11px] text-slate-400">活跃时段</div>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <button
              onClick={() => setShowWordCloud(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50/70 px-3 py-1.5 text-xs font-medium text-emerald-700 hover:bg-emerald-100"
            >
              <Cloud className="h-3.5 w-3.5" /> 词云 AI
            </button>
            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-600">
              <input
                type="checkbox"
                checked={showCatDist}
                onChange={(e) => setShowCatDist(e.target.checked)}
                className="rounded accent-emerald-600"
              />
              显示分类时长分布
            </label>
          </div>
        </div>

        {showCatDist && (data?.category_distribution?.length || 0) > 0 && (
          <div className="mt-4 space-y-2 border-t border-slate-100 pt-3">
            {data!.category_distribution.map((c) => (
              <div key={c.category} className="flex items-center gap-3 text-xs">
                <span className="w-12 text-slate-600">{c.category}</span>
                <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-slate-100">
                  <div className="h-full rounded-full bg-emerald-500" style={{ width: `${Math.max(2, c.percent)}%` }} />
                </div>
                <span className="w-24 text-right text-slate-500">
                  {c.hours}h ({c.percent}%)
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {toast && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-xs text-emerald-800">
          {toast}
        </div>
      )}

      {/* Timeline Action Bar & Cards */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-slate-700">活动时间线</span>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-700 outline-none"
            >
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
            <button
              onClick={() => setShowAdd(true)}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
            >
              <Plus className="h-3.5 w-3.5" /> 添加记录
            </button>
            <button
              onClick={() => setShowReplace(true)}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
            >
              <Replace className="h-3.5 w-3.5" /> 文本替换
            </button>
            <button
              onClick={handleBackfill}
              className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50/50 px-2.5 py-1 text-xs text-emerald-700 hover:bg-emerald-100"
            >
              <Sparkles className="h-3.5 w-3.5" /> AI 补总结
            </button>
          </div>

          <div className="flex items-center gap-1.5 text-xs text-slate-500">
            <Copy className="h-3.5 w-3.5" />
            <span>复制日志到剪贴板</span>
            {[
              ['30m', '近30分'],
              ['1h', '近1小时'],
              ['2h', '近2小时'],
              ['today', '今天'],
            ].map(([k, lbl]) => (
              <button
                key={k}
                onClick={() => handleCopyRange(k)}
                className="rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:border-emerald-300 hover:text-emerald-700"
              >
                {lbl}
              </button>
            ))}
          </div>
        </div>

        {!data?.segments?.length ? (
          <div className="py-16 text-center text-sm text-slate-400">
            当天暂无活动记录。后台采集开启后会自动每 {formatIntervalHuman(timingCfg.segmentIntervalSec)} 生成一条活动摘要，也可点击「+ 添加记录」手动补录。
          </div>
        ) : (
          <div className="space-y-4">
            {data.segments.map((seg) => (
              <div key={seg.id} className="group flex gap-4">
                <div className="w-16 shrink-0 pt-3 text-right font-mono text-xs text-slate-400">
                  {formatSegTime(seg.end_ts)}
                </div>
                <div className="relative flex flex-col items-center">
                  <span className="mt-3.5 h-2.5 w-2.5 rounded-full bg-emerald-500 ring-4 ring-emerald-50" />
                  <span className="mt-1 w-px flex-1 bg-slate-200" />
                </div>
                <div className="flex-1 rounded-xl border border-slate-200/70 bg-slate-50/50 p-4 transition hover:border-emerald-200 hover:bg-white">
                  {editingId === seg.id ? (
                    <div className="space-y-2">
                      <textarea
                        value={editSummary}
                        onChange={(e) => setEditSummary(e.target.value)}
                        rows={3}
                        className="w-full rounded-lg border border-emerald-300 p-2 text-sm outline-none"
                      />
                      <div className="flex items-center justify-between">
                        <select
                          value={editCategory}
                          onChange={(e) => setEditCategory(e.target.value)}
                          className="rounded-lg border border-slate-200 px-2 py-1 text-xs"
                        >
                          {CATEGORIES.slice(1).map((c) => (
                            <option key={c} value={c}>{c}</option>
                          ))}
                        </select>
                        <div className="flex gap-2">
                          <button
                            onClick={() => handleSaveEdit(seg)}
                            className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1 text-xs text-white"
                          >
                            <Check className="h-3.5 w-3.5" /> 保存
                          </button>
                          <button
                            onClick={() => setEditingId(null)}
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-3 py-1 text-xs text-slate-600"
                          >
                            <X className="h-3.5 w-3.5" /> 取消
                          </button>
                        </div>
                      </div>
                    </div>
                  ) : (
                    <>
                      <p className="text-sm leading-relaxed text-slate-800">{seg.summary}</p>
                      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="rounded-md bg-emerald-50 px-2 py-0.5 font-medium text-emerald-700 border border-emerald-100">
                            {seg.category}
                          </span>
                          <span className="rounded-md bg-slate-100 px-2 py-0.5 text-slate-600">
                            {seg.source === 'manual' ? '手动添加' : '自动记录'}
                          </span>
                          <span className="text-slate-500">{seg.primary_app}</span>
                          <span className="font-mono text-slate-400">
                            {formatSegTime(seg.start_ts)} — {formatSegTime(seg.end_ts)}
                          </span>
                        </div>
                        <div className="flex items-center gap-1 opacity-0 transition group-hover:opacity-100">
                          {seg.raw_context?.ocr_preview && (
                            <button
                              onClick={() => setExpandedId(expandedId === seg.id ? null : seg.id)}
                              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                              title="查看 OCR 摘录"
                            >
                              <Eye className="h-3.5 w-3.5" />
                            </button>
                          )}
                          <button
                            onClick={() => {
                              setEditingId(seg.id);
                              setEditSummary(seg.summary);
                              setEditCategory(seg.category);
                            }}
                            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                            title="编辑"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                          </button>
                          <button
                            onClick={() => handleDelete(seg.id)}
                            className="rounded-lg p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600"
                            title="删除"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                      {expandedId === seg.id && seg.raw_context?.ocr_preview && (
                        <div className="mt-3 rounded-lg bg-slate-100/80 p-3 text-xs text-slate-600 whitespace-pre-wrap">
                          <div className="mb-1 font-medium text-slate-500">本地 indra-ocr 脱敏摘录：</div>
                          {seg.raw_context.ocr_preview}
                        </div>
                      )}
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Add Segment Modal */}
      {showAdd && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl space-y-4">
            <h3 className="text-base font-semibold">手动添加活动记录</h3>
            <div className="grid grid-cols-2 gap-3">
              <label className="text-xs text-slate-600">
                开始时间
                <input
                  type="time"
                  value={addForm.start_time}
                  onChange={(e) => setAddForm({ ...addForm, start_time: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="text-xs text-slate-600">
                结束时间
                <input
                  type="time"
                  value={addForm.end_time}
                  onChange={(e) => setAddForm({ ...addForm, end_time: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-sm"
                />
              </label>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <label className="text-xs text-slate-600">
                分类
                <select
                  value={addForm.category}
                  onChange={(e) => setAddForm({ ...addForm, category: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-sm"
                >
                  {CATEGORIES.slice(1).map((c) => (
                    <option key={c} value={c}>{c}</option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-slate-600">
                应用/来源
                <input
                  value={addForm.primary_app}
                  onChange={(e) => setAddForm({ ...addForm, primary_app: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-sm"
                />
              </label>
            </div>
            <label className="block text-xs text-slate-600">
              工作内容描述
              <textarea
                rows={3}
                value={addForm.summary}
                onChange={(e) => setAddForm({ ...addForm, summary: e.target.value })}
                placeholder="例如：与产品沟通下周迭代范围，明确需求优先级..."
                className="mt-1 w-full rounded-lg border border-slate-200 p-2.5 text-sm outline-none focus:border-emerald-500"
              />
            </label>
            <div className="flex justify-end gap-2">
              <button onClick={() => setShowAdd(false)} className="rounded-xl border border-slate-200 px-4 py-2 text-xs">
                取消
              </button>
              <button onClick={handleAddSegment} className="rounded-xl bg-emerald-600 px-4 py-2 text-xs text-white hover:bg-emerald-700">
                保存记录
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Text Replace Modal */}
      {showReplace && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl space-y-4">
            <h3 className="text-base font-semibold">批量文本替换</h3>
            <p className="text-xs text-slate-500">快速把敏感项目代号或错别字替换掉，支持同时保存为持久脱敏规则。</p>
            <input
              placeholder="查找文本"
              value={replaceForm.find_text}
              onChange={(e) => setReplaceForm({ ...replaceForm, find_text: e.target.value })}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
            <input
              placeholder="替换为（留空则删除）"
              value={replaceForm.replace_with}
              onChange={(e) => setReplaceForm({ ...replaceForm, replace_with: e.target.value })}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
            <label className="inline-flex items-center gap-2 text-xs text-slate-600">
              <input
                type="checkbox"
                checked={replaceForm.save_rule}
                onChange={(e) => setReplaceForm({ ...replaceForm, save_rule: e.target.checked })}
                className="accent-emerald-600"
              />
              同步加入「隐私保护」自动替换规则（对未来新记录生效）
            </label>
            <div className="flex justify-end gap-2">
              <button onClick={() => setShowReplace(false)} className="rounded-xl border border-slate-200 px-4 py-2 text-xs">
                取消
              </button>
              <button onClick={handleReplace} className="rounded-xl bg-emerald-600 px-4 py-2 text-xs text-white">
                执行替换
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Word Cloud Modal */}
      {showWordCloud && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4">
          <div className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div>
                <h3 className="text-base font-semibold">{dateKey} 工作词云</h3>
                <p className="text-[11px] text-slate-400">基于当天时间线关键词统计，也可调用自定义 AI 模型语义提炼核心主题词</p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  onClick={async () => {
                    const res = await apiRequest<{ word_cloud: { name: string; value: number }[] }>(
                      `/api/timeline/wordcloud?date=${dateKey}&refresh=1`
                    );
                    setData((prev) => (prev ? { ...prev, word_cloud: res.word_cloud } : prev));
                    showMsg('已重新提炼当天词云');
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs text-emerald-700 hover:bg-emerald-100"
                >
                  <Sparkles className="h-3 w-3" /> AI 提炼
                </button>
                <button onClick={() => setShowWordCloud(false)} className="text-slate-400 hover:text-slate-700">
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            <div className="flex flex-wrap items-center justify-center gap-2.5 rounded-xl bg-slate-50 p-6 min-h-[180px]">
              {(data?.word_cloud || []).length === 0 ? (
                <span className="text-xs text-slate-400">暂无足够词云数据</span>
              ) : (
                data!.word_cloud.map((w, i) => {
                  const sz = Math.min(26, Math.max(12, 11 + w.value * 1.4));
                  const cols = ['text-emerald-700', 'text-teal-600', 'text-sky-600', 'text-slate-700', 'text-green-600'];
                  return (
                    <span
                      key={w.name}
                      style={{ fontSize: `${sz}px` }}
                      className={`font-semibold ${cols[i % cols.length]}`}
                    >
                      {w.name}
                    </span>
                  );
                })
              )}
            </div>
          </div>
        </div>
      )}

      {/* Replay Modal */}
      {showReplay && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4">
          <div className="w-full max-w-xl rounded-2xl bg-white p-6 shadow-xl space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold">回放这一天 · {dateKey}</h3>
              <button onClick={() => { setShowReplay(false); setReplayPlaying(false); }}>
                <X className="h-4 w-4 text-slate-400" />
              </button>
            </div>
            {chronoSegments.length === 0 ? (
              <div className="py-10 text-center text-sm text-slate-400">当天暂无可回放记录</div>
            ) : (
              <>
                <div className="rounded-xl border border-emerald-100 bg-emerald-50/40 p-5 space-y-2">
                  <div className="flex items-center justify-between text-xs text-emerald-700">
                    <span className="font-mono font-semibold">
                      {formatTimeShort(chronoSegments[replayIdx].start_ts)} — {formatTimeShort(chronoSegments[replayIdx].end_ts)}
                    </span>
                    <span>
                      {chronoSegments[replayIdx].category} · {chronoSegments[replayIdx].primary_app}
                    </span>
                  </div>
                  <p className="text-sm leading-relaxed text-slate-800">{chronoSegments[replayIdx].summary}</p>
                </div>
                <input
                  type="range"
                  min={0}
                  max={Math.max(0, chronoSegments.length - 1)}
                  value={replayIdx}
                  onChange={(e) => setReplayIdx(Number(e.target.value))}
                  className="w-full accent-emerald-600"
                />
                <div className="flex items-center justify-between text-xs text-slate-500">
                  <span>第 {replayIdx + 1} / {chronoSegments.length} 段</span>
                  <button
                    onClick={() => setReplayPlaying((p) => !p)}
                    className="rounded-xl bg-emerald-600 px-4 py-1.5 text-white"
                  >
                    {replayPlaying ? '暂停播放' : '继续播放'}
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* AI Chat Drawer */}
      {showChat && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/25">
          <div className="flex h-full w-full max-w-md flex-col bg-white shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <div>
                <h3 className="text-sm font-semibold text-slate-900">与当天工作记忆对话</h3>
                <p className="text-[11px] text-slate-400">基于 {dateKey} 本地时间线记录作答</p>
              </div>
              <button onClick={() => setShowChat(false)} className="text-slate-400 hover:text-slate-700">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto p-4 space-y-3">
              {chatHistory.length === 0 && (
                <div className="space-y-2 pt-4">
                  <p className="text-xs text-slate-400">你可以这样问：</p>
                  {['今天花了最多时间在哪个功能上？', '帮我列出今天遇到的报错和解决过程', '把今天下午的工作总结成 3 条要点'].map((q) => (
                    <button
                      key={q}
                      onClick={() => setChatInput(q)}
                      className="block w-full rounded-xl border border-slate-200 p-2.5 text-left text-xs text-slate-600 hover:border-emerald-300 hover:bg-emerald-50/40"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              )}
              {chatHistory.map((m, idx) => (
                <div
                  key={idx}
                  className={`rounded-xl px-3.5 py-2.5 text-xs leading-relaxed whitespace-pre-wrap ${
                    m.role === 'user'
                      ? 'ml-8 bg-emerald-600 text-white'
                      : 'mr-8 bg-slate-100 text-slate-800'
                  }`}
                >
                  {m.content || (chatStreaming ? '思考中...' : '')}
                </div>
              ))}
            </div>
            <div className="border-t border-slate-100 p-3 flex gap-2">
              <input
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleSendChat()}
                placeholder="输入问题，例如：上午主要做了什么？"
                className="flex-1 rounded-xl border border-slate-200 px-3 py-2 text-xs outline-none focus:border-emerald-500"
              />
              <button
                onClick={handleSendChat}
                disabled={chatStreaming}
                className="rounded-xl bg-emerald-600 px-4 py-2 text-xs font-medium text-white disabled:opacity-50"
              >
                发送
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
