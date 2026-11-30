import React, { useEffect, useState } from 'react';
import { CheckCircle2, Circle, Plus, Sparkles, Trash2 } from 'lucide-react';
import { apiRequest, todayDateKey } from '../api/client';
import type { TodoItem } from '../types';

export const TodosPage: React.FC = () => {
  const [items, setItems] = useState<TodoItem[]>([]);
  const [filter, setFilter] = useState<'all' | 'pending' | 'done'>('all');
  const [title, setTitle] = useState('');
  const [priority, setPriority] = useState<'low' | 'medium' | 'high'>('medium');
  const [dueDate, setDueDate] = useState(todayDateKey());
  const [extracting, setExtracting] = useState(false);
  const [toast, setToast] = useState('');

  const load = async () => {
    const q = filter === 'all' ? '' : `?status=${filter}`;
    const res = await apiRequest<{ items: TodoItem[] }>(`/api/todos${q}`);
    setItems(res.items);
  };

  useEffect(() => {
    load();
  }, [filter]);

  const msg = (m: string) => {
    setToast(m);
    setTimeout(() => setToast(''), 3500);
  };

  const handleAdd = async () => {
    if (!title.trim()) return;
    await apiRequest('/api/todos', {
      method: 'POST',
      body: JSON.stringify({ title: title.trim(), priority, due_date: dueDate || null }),
    });
    setTitle('');
    await load();
  };

  const handleAiExtract = async () => {
    setExtracting(true);
    try {
      const res = await apiRequest<{ ok: boolean; items: any[]; error?: string }>(
        '/api/todos/extract-from-day',
        { method: 'POST', body: JSON.stringify({ date: todayDateKey() }) }
      );
      if (!res.ok) {
        msg(res.error || '提取失败');
      } else if (res.items.length === 0) {
        msg('今日记录中未识别到新的待办跟进项');
      } else {
        for (const it of res.items) {
          await apiRequest('/api/todos', {
            method: 'POST',
            body: JSON.stringify({ ...it, due_date: todayDateKey(), source: 'ai' }),
          });
        }
        await load();
        msg(`已从今日记录提取并加入 ${res.items.length} 条待办`);
      }
    } finally {
      setExtracting(false);
    }
  };

  const prioBadge = (p: string) => {
    if (p === 'high') return 'bg-red-50 text-red-600 border-red-100';
    if (p === 'low') return 'bg-slate-100 text-slate-500 border-slate-200';
    return 'bg-amber-50 text-amber-700 border-amber-100';
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold text-slate-900">待办</h1>
          <p className="text-xs text-slate-500">管理日常跟进事项，生成日报时可自动附带未完成待办作为明日计划</p>
        </div>
        <button
          onClick={handleAiExtract}
          disabled={extracting}
          className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs font-medium text-emerald-700 hover:bg-emerald-100 disabled:opacity-50"
        >
          <Sparkles className="h-3.5 w-3.5" />
          {extracting ? '正在提取...' : 'AI 从今日记录提取待办'}
        </button>
      </div>

      {toast && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-xs text-emerald-800">{toast}</div>
      )}

      {/* Quick Add */}
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm">
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && handleAdd()}
          placeholder="输入待办事项，按回车快速添加..."
          className="min-w-[220px] flex-1 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2 text-sm outline-none focus:border-emerald-500 focus:bg-white"
        />
        <select
          value={priority}
          onChange={(e) => setPriority(e.target.value as any)}
          className="rounded-xl border border-slate-200 px-3 py-2 text-xs"
        >
          <option value="high">高优先级</option>
          <option value="medium">中优先级</option>
          <option value="low">低优先级</option>
        </select>
        <input
          type="date"
          value={dueDate}
          onChange={(e) => setDueDate(e.target.value)}
          className="rounded-xl border border-slate-200 px-3 py-1.5 text-xs"
        />
        <button
          onClick={handleAdd}
          className="inline-flex items-center gap-1 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-medium text-white hover:bg-emerald-700"
        >
          <Plus className="h-3.5 w-3.5" /> 添加
        </button>
      </div>

      {/* Filter & List */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-4">
        <div className="flex gap-2">
          {(
            [
              ['all', '全部'],
              ['pending', '待完成'],
              ['done', '已完成'],
            ] as const
          ).map(([k, lbl]) => (
            <button
              key={k}
              onClick={() => setFilter(k)}
              className={`rounded-xl px-3.5 py-1.5 text-xs font-medium ${
                filter === k ? 'bg-emerald-600 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>

        {items.length === 0 ? (
          <div className="py-14 text-center text-sm text-slate-400">暂无待办事项</div>
        ) : (
          <div className="space-y-2">
            {items.map((t) => (
              <div
                key={t.id}
                className="flex items-center justify-between gap-3 rounded-xl border border-slate-200/70 bg-slate-50/40 px-4 py-3 hover:bg-white"
              >
                <div className="flex items-start gap-3">
                  <button
                    onClick={async () => {
                      await apiRequest(`/api/todos/${t.id}`, {
                        method: 'PATCH',
                        body: JSON.stringify({ status: t.status === 'done' ? 'pending' : 'done' }),
                      });
                      load();
                    }}
                    className="mt-0.5 text-emerald-600"
                  >
                    {t.status === 'done' ? <CheckCircle2 className="h-4 w-4" /> : <Circle className="h-4 w-4 text-slate-400" />}
                  </button>
                  <div>
                    <div className={`text-sm ${t.status === 'done' ? 'text-slate-400 line-through' : 'text-slate-800'}`}>
                      {t.title}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px]">
                      <span className={`rounded border px-1.5 py-0.5 ${prioBadge(t.priority)}`}>
                        {t.priority === 'high' ? '高' : t.priority === 'low' ? '低' : '中'}
                      </span>
                      {t.source === 'ai' && (
                        <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-emerald-700">AI提取</span>
                      )}
                      {t.due_date && <span className="text-slate-400">截止：{t.due_date}</span>}
                      {t.notes && <span className="text-slate-400">{t.notes}</span>}
                    </div>
                  </div>
                </div>
                <button
                  onClick={async () => {
                    await apiRequest(`/api/todos/${t.id}`, { method: 'DELETE' });
                    load();
                  }}
                  className="rounded-lg p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
