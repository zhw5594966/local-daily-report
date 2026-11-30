import React, { useEffect, useState } from 'react';
import { Copy, FolderOpen, Save, Search, Trash2 } from 'lucide-react';
import { apiRequest } from '../api/client';
import type { ReportRecord } from '../types';

export const HistoryPage: React.FC = () => {
  const [items, setItems] = useState<ReportRecord[]>([]);
  const [selected, setSelected] = useState<ReportRecord | null>(null);
  const [editMd, setEditMd] = useState('');
  const [filterType, setFilterType] = useState('');
  const [query, setQuery] = useState('');
  const [toast, setToast] = useState('');

  const load = async () => {
    const p = new URLSearchParams();
    if (filterType) p.set('type', filterType);
    if (query.trim()) p.set('q', query.trim());
    const res = await apiRequest<{ items: ReportRecord[] }>(`/api/reports?${p.toString()}`);
    setItems(res.items);
    if (res.items.length > 0 && !selected) {
      setSelected(res.items[0]);
      setEditMd(res.items[0].content_md);
    }
  };

  useEffect(() => {
    load();
  }, [filterType]);

  const msg = (s: string) => {
    setToast(s);
    setTimeout(() => setToast(''), 3000);
  };

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold text-slate-900">历史报告</h1>
        <p className="text-xs text-slate-500">管理手动与定时生成的全部日报、周报、月报，支持二次编辑和重新导出</p>
      </div>

      {toast && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-xs text-emerald-800">{toast}</div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm lg:col-span-4 space-y-3">
          <div className="flex gap-2">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && load()}
                placeholder="搜索报告..."
                className="w-full rounded-xl border border-slate-200 bg-slate-50 py-1.5 pl-8 pr-2 text-xs outline-none focus:border-emerald-500 focus:bg-white"
              />
            </div>
            <select
              value={filterType}
              onChange={(e) => setFilterType(e.target.value)}
              className="rounded-xl border border-slate-200 px-2.5 py-1.5 text-xs"
            >
              <option value="">全部周期</option>
              <option value="daily">日报</option>
              <option value="weekly">周报</option>
              <option value="monthly">月报</option>
            </select>
          </div>

          <div className="max-h-[580px] space-y-2 overflow-y-auto pr-1">
            {items.length === 0 ? (
              <div className="py-12 text-center text-xs text-slate-400">暂无历史报告</div>
            ) : (
              items.map((rep) => (
                <div
                  key={rep.id}
                  onClick={() => {
                    setSelected(rep);
                    setEditMd(rep.content_md);
                  }}
                  className={`cursor-pointer rounded-xl border p-3 transition ${
                    selected?.id === rep.id
                      ? 'border-emerald-500 bg-emerald-50/40'
                      : 'border-slate-200/70 hover:border-emerald-200'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-xs font-semibold text-slate-800">{rep.title}</span>
                    <span className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
                      {rep.trigger_source === 'scheduled' ? '定时' : '手动'}
                    </span>
                  </div>
                  <div className="mt-1 text-[11px] text-slate-400">
                    {rep.range_start} ~ {rep.range_end}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm lg:col-span-8">
          {!selected ? (
            <div className="py-24 text-center text-sm text-slate-400">从左侧选择一份报告查看或编辑</div>
          ) : (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                <div>
                  <h2 className="text-sm font-semibold text-slate-900">{selected.title}</h2>
                  <div className="text-[11px] text-slate-400">
                    模板：{selected.template_name}
                    {selected.exported_path ? ` · 已导出：${selected.exported_path}` : ''}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    onClick={async () => {
                      await navigator.clipboard.writeText(editMd);
                      msg('已复制到剪贴板');
                    }}
                    className="inline-flex items-center gap-1 rounded-xl border border-slate-200 px-3 py-1.5 text-xs hover:bg-slate-50"
                  >
                    <Copy className="h-3.5 w-3.5" /> 复制
                  </button>
                  <button
                    onClick={async () => {
                      const updated = await apiRequest<ReportRecord>(`/api/reports/${selected.id}`, {
                        method: 'PATCH',
                        body: JSON.stringify({ content_md: editMd }),
                      });
                      setSelected(updated);
                      load();
                      msg('已保存修改');
                    }}
                    className="inline-flex items-center gap-1 rounded-xl border border-slate-200 px-3 py-1.5 text-xs hover:bg-slate-50"
                  >
                    <Save className="h-3.5 w-3.5" /> 保存
                  </button>
                  <button
                    onClick={async () => {
                      const res = await apiRequest<{ path: string }>(`/api/reports/${selected.id}/export`, {
                        method: 'POST',
                        body: JSON.stringify({}),
                      });
                      load();
                      msg(`已导出至：${res.path}`);
                    }}
                    className="inline-flex items-center gap-1 rounded-xl bg-emerald-600 px-3 py-1.5 text-xs text-white hover:bg-emerald-700"
                  >
                    <FolderOpen className="h-3.5 w-3.5" /> 导出文件
                  </button>
                  <button
                    onClick={async () => {
                      await apiRequest(`/api/reports/${selected.id}`, { method: 'DELETE' });
                      setSelected(null);
                      setEditMd('');
                      load();
                    }}
                    className="rounded-xl p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              </div>
              <textarea
                value={editMd}
                onChange={(e) => setEditMd(e.target.value)}
                rows={22}
                className="w-full rounded-xl border border-slate-200 bg-slate-50/50 p-4 font-mono text-xs leading-6 outline-none focus:border-emerald-500 focus:bg-white"
              />
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
