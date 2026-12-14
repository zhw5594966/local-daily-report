import React, { useEffect, useState } from 'react';
import {
  Search,
  Sparkles,
  FileText,
  RefreshCw,
  Copy,
  Check,
  AlertCircle,
  X,
  Layers,
} from 'lucide-react';
import { apiRequest } from '../api/client';
import type { DeepChunkHit, DeepLayerStats } from '../types';

interface Props {
  /** Restrict deep search to one memory (used by the "深挖原文" button on a card). */
  focusMemoryId?: string;
  focusMemoryTitle?: string;
  onClearFocus?: () => void;
  notify?: (msg: string) => void;
}

const SOURCE_LABELS: Record<string, string> = {
  claude_code: 'Claude Code',
  codex: 'Codex',
  cursor: 'Cursor',
  deepseek_harness: 'DeepSeek Harness',
  workbuddy: 'WorkBuddy',
  markdown_notes: '本地笔记',
  opencode: 'OpenCode',
};

export const DeepSearchPanel: React.FC<Props> = ({
  focusMemoryId,
  focusMemoryTitle,
  onClearFocus,
  notify,
}) => {
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<DeepChunkHit[]>([]);
  const [stats, setStats] = useState<DeepLayerStats | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [fullText, setFullText] = useState<{ id: string; text: string } | null>(null);
  const [copied, setCopied] = useState('');

  const loadStats = async () => {
    try {
      const st = await apiRequest<DeepLayerStats>('/api/memory/deep-stats');
      setStats(st);
    } catch (e: any) {
      setError(e?.message || '读取深度层统计失败');
    }
  };

  useEffect(() => {
    loadStats();
  }, []);

  const runSearch = async (q?: string, memoryIds?: string[]) => {
    const text = (q ?? query).trim();
    if (!text) {
      setError('请输入检索关键词');
      return;
    }
    setLoading(true);
    setError('');
    try {
      const res = await apiRequest<{ hits: DeepChunkHit[]; count: number }>(
        '/api/memory/deep-search',
        {
          method: 'POST',
          body: JSON.stringify({
            query: text,
            memory_ids: memoryIds && memoryIds.length ? memoryIds : undefined,
            limit: 12,
          }),
        }
      );
      setHits(res.hits || []);
      if (!res.hits?.length) {
        setError('无命中：可能是该内容不在原文切片层（原始会话已删除或未回填）');
      }
    } catch (e: any) {
      setError(e?.message || '深度检索失败');
      setHits([]);
    } finally {
      setLoading(false);
    }
  };

  // When the user clicks "深挖原文" on a memory card, auto-run a scoped search.
  useEffect(() => {
    if (focusMemoryId) {
      const seed = focusMemoryTitle || query || '关键决策 方案 细节';
      setQuery(seed);
      runSearch(seed, [focusMemoryId]);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusMemoryId]);

  const openFullText = async (memoryId: string) => {
    try {
      const res = await apiRequest<{ full_text: string; length: number; note?: string }>(
        `/api/memory/full-text?memory_id=${encodeURIComponent(memoryId)}`
      );
      if (!res.full_text) {
        notify?.(res.note || '该记忆没有原文切片层');
        return;
      }
      setFullText({ id: memoryId, text: res.full_text });
    } catch (e: any) {
      notify?.(e?.message || '读取完整原文失败');
    }
  };

  const copyText = (key: string, text: string) => {
    navigator.clipboard?.writeText(text);
    setCopied(key);
    setTimeout(() => setCopied(''), 1500);
  };

  const notReady = !stats || stats.chunks === 0;

  return (
    <div className="space-y-4">
      {/* 深度层状态 */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-3.5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Layers className="h-4 w-4 text-emerald-600" />
            <span className="text-xs font-semibold text-slate-800">第二层 · 原文切片向量库</span>
          </div>
          <button
            onClick={loadStats}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
          >
            <RefreshCw className="h-3 w-3" /> 刷新
          </button>
        </div>

        {stats && stats.chunks > 0 ? (
          <div className="mt-2.5 grid grid-cols-2 gap-2 sm:grid-cols-4">
            <div className="rounded-xl bg-slate-50 px-2.5 py-2">
              <div className="text-[10px] text-slate-400">原文切片</div>
              <div className="text-sm font-bold text-slate-800">{stats.chunks}</div>
            </div>
            <div className="rounded-xl bg-slate-50 px-2.5 py-2">
              <div className="text-[10px] text-slate-400">覆盖记忆</div>
              <div className="text-sm font-bold text-slate-800">{stats.memories_with_chunks}</div>
            </div>
            <div className="rounded-xl bg-slate-50 px-2.5 py-2">
              <div className="text-[10px] text-slate-400">原文总字数</div>
              <div className="text-sm font-bold text-slate-800">
                {stats.total_chunk_chars.toLocaleString()}
              </div>
            </div>
            <div className="rounded-xl bg-slate-50 px-2.5 py-2">
              <div className="text-[10px] text-slate-400">向量维度</div>
              <div className="text-sm font-bold text-slate-800">{stats.model.dim}</div>
            </div>
          </div>
        ) : (
          <div className="mt-2.5 flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50/70 p-2.5 text-[11px] text-amber-800">
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <div>
              深度层尚未建立。请先在「打通各 AI 软件」页点击<strong>「回填原文切片」</strong>，
              或运行 <code className="rounded bg-white px-1">cli.py deep-backfill</code>。
            </div>
          </div>
        )}

        <div className="mt-2 text-[11px] text-slate-400">
          主记忆表 content 是抓取时截断的摘要；这里存的是<strong>完整原文</strong>，可检索到被截断丢失的段落。
        </div>
      </div>

      {/* 搜索框 */}
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-slate-200/80 bg-white p-3.5 shadow-sm">
        <div className="relative min-w-[240px] flex-1">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && runSearch()}
            placeholder="输入自然语言或关键词，在完整原文切片中检索（向量 + 词法 RRF 融合）..."
            className="w-full rounded-xl border border-slate-200 bg-slate-50 py-2 pl-9 pr-3 text-xs outline-none focus:border-emerald-500 focus:bg-white"
          />
        </div>
        <button
          onClick={() => runSearch()}
          disabled={loading || notReady}
          className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-medium text-white shadow-sm hover:bg-emerald-700 disabled:opacity-50"
        >
          <Sparkles className="h-3.5 w-3.5" />
          {loading ? '检索中…' : '深度检索'}
        </button>
      </div>

      {/* 限定记忆提示 */}
      {focusMemoryId && (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-indigo-200 bg-indigo-50/70 px-3 py-2 text-[11px] text-indigo-800">
          <span className="truncate">
            已限定在记忆 <code>{focusMemoryId.slice(0, 18)}</code> 的原文切片中检索
          </span>
          <button
            onClick={onClearFocus}
            className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-indigo-200 bg-white px-2 py-0.5 text-[11px] hover:bg-indigo-50"
          >
            <X className="h-3 w-3" /> 取消限定
          </button>
        </div>
      )}

      {error && (
        <div className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50/70 p-2.5 text-[11px] text-rose-700">
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* 结果 */}
      {hits.length > 0 && (
        <div className="space-y-2.5">
          <div className="text-[11px] text-slate-500">命中 {hits.length} 个原文切片</div>
          {hits.map((h) => (
            <div
              key={h.chunk_id}
              className="rounded-2xl border border-slate-200/80 bg-white p-3.5 shadow-sm"
            >
              <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                <span className="rounded-md bg-emerald-50 px-1.5 py-0.5 font-semibold text-emerald-700">
                  {h.score.toFixed(4)}
                </span>
                <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-slate-600">
                  向量 {h.vector_score.toFixed(3)}
                </span>
                <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-slate-600">
                  词法 {h.lexical_score.toFixed(3)}
                </span>
                <span className="rounded-md bg-indigo-50 px-1.5 py-0.5 text-indigo-700">
                  {SOURCE_LABELS[h.source] || h.source}
                </span>
                {h.project_name && (
                  <span className="rounded-md bg-amber-50 px-1.5 py-0.5 text-amber-700">
                    {h.project_name}
                  </span>
                )}
                {h.date_key && <span className="text-slate-400">{h.date_key}</span>}
                <span className="ml-auto text-slate-400">切片 #{h.chunk_index}</span>
              </div>

              {h.memory_title && (
                <div className="mt-1.5 truncate text-[11px] text-slate-500">
                  所属记忆：{h.memory_title}
                </div>
              )}

              <div className="mt-2 whitespace-pre-wrap rounded-xl bg-slate-50 p-2.5 text-[11px] leading-relaxed text-slate-700">
                {h.chunk_text}
              </div>

              <div className="mt-2 flex items-center gap-2">
                <button
                  onClick={() => openFullText(h.memory_id)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
                >
                  <FileText className="h-3 w-3" /> 查看完整原文
                </button>
                <button
                  onClick={() => copyText(h.chunk_id, h.chunk_text)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
                >
                  {copied === h.chunk_id ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-600" /> 已复制
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" /> 复制切片
                    </>
                  )}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 完整原文弹窗 */}
      {fullText && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
          onClick={() => setFullText(null)}
        >
          <div
            className="flex max-h-[85vh] w-full max-w-4xl flex-col rounded-2xl bg-white shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
              <div className="flex items-center gap-2">
                <FileText className="h-4 w-4 text-emerald-600" />
                <span className="text-xs font-semibold text-slate-800">
                  完整原文（{fullText.text.length.toLocaleString()} 字符）
                </span>
                <code className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
                  {fullText.id}
                </code>
              </div>
              <div className="flex items-center gap-2">
                <button
                  onClick={() => copyText('full', fullText.text)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
                >
                  {copied === 'full' ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-600" /> 已复制
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" /> 复制全文
                    </>
                  )}
                </button>
                <button
                  onClick={() => setFullText(null)}
                  className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            <div className="overflow-y-auto whitespace-pre-wrap p-4 text-xs leading-relaxed text-slate-700">
              {fullText.text}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
