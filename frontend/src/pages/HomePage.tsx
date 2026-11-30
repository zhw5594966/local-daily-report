import React, { useEffect, useState } from 'react';
import { ShieldCheck, Lock, Sparkles, RefreshCw, Play, Pause, ScanEye } from 'lucide-react';
import { apiRequest } from '../api/client';
import type { CollectorStatus, NavKey, TodayDashboard } from '../types';
import { SlotBarChart3D } from '../components/SlotBarChart3D';

interface Props {
  status: CollectorStatus | null;
  onRefreshStatus: () => void;
  onNavigate: (tab: NavKey) => void;
}

export const HomePage: React.FC<Props> = ({ status, onRefreshStatus, onNavigate }) => {
  const [data, setData] = useState<TodayDashboard | null>(null);
  const [is3D, setIs3D] = useState(true);
  const [showPrevTwo, setShowPrevTwo] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [ocrTesting, setOcrTesting] = useState(false);
  const [toast, setToast] = useState('');

  const load = async () => {
    const res = await apiRequest<TodayDashboard>('/api/dashboard/today');
    setData(res);
  };

  useEffect(() => {
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, []);

  const handleRefreshSummary = async () => {
    setRefreshing(true);
    try {
      const res = await apiRequest<{ dashboard: TodayDashboard }>('/api/dashboard/today/refresh-summary', {
        method: 'POST',
        body: JSON.stringify({}),
      });
      setData(res.dashboard);
      setToast('今日概览已刷新');
    } catch (e: any) {
      setToast(e.message);
    } finally {
      setRefreshing(false);
      setTimeout(() => setToast(''), 3000);
    }
  };

  const handleTogglePause = async () => {
    await apiRequest('/api/capture/toggle', { method: 'POST', body: JSON.stringify({}) });
    onRefreshStatus();
  };

  const handleTriggerNow = async () => {
    setOcrTesting(true);
    try {
      const res = await apiRequest<any>('/api/capture/trigger-now', { method: 'POST', body: JSON.stringify({}) });
      await apiRequest('/api/capture/flush-segment', { method: 'POST', body: JSON.stringify({}) });
      await load();
      onRefreshStatus();
      if (res.ok) {
        setToast(`立即识别成功（${res.elapsed_ms}ms，提取 ${res.line_count || 0} 行，截图已在内存销毁）`);
      } else {
        setToast(res.error || `已跳过：${res.skipped || '无内容'}`);
      }
    } catch (e: any) {
      setToast(e.message);
    } finally {
      setOcrTesting(false);
      setTimeout(() => setToast(''), 4000);
    }
  };

  return (
    <div className="space-y-5">
      {/* Hero banner matching reference screenshot */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-4">
            <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-emerald-500 to-green-600 text-2xl font-bold text-white shadow-sm">
              日
            </div>
            <div>
              <h1 className="text-xl font-bold text-slate-900">你只管工作，日报交给我</h1>
              <p className="mt-1 text-sm text-slate-500">
                静默记录工作轨迹，本地 indra-ocr 离线读屏，自定义 AI 帮你写好每一份日报、周报、月报。
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-3 py-1 text-emerald-700 border border-emerald-100">
                  <ShieldCheck className="h-3.5 w-3.5" /> 截图分析后即刻销毁
                </span>
                <span className="inline-flex items-center gap-1 rounded-full bg-slate-50 px-3 py-1 border border-slate-200/80">
                  <Lock className="h-3.5 w-3.5 text-slate-500" /> 数据仅存本地，不上传云端
                </span>
                <span className="inline-flex items-center gap-1 rounded-full bg-slate-50 px-3 py-1 border border-slate-200/80">
                  <Sparkles className="h-3.5 w-3.5 text-emerald-600" /> 你的工作内容只属于你
                </span>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={handleTogglePause}
              className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-medium transition ${
                status?.paused
                  ? 'bg-amber-50 text-amber-700 border border-amber-200 hover:bg-amber-100'
                  : 'bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100'
              }`}
            >
              {status?.paused ? <Play className="h-3.5 w-3.5" /> : <Pause className="h-3.5 w-3.5" />}
              {status?.paused ? '已暂停 · 点击恢复' : '后台记录中 · 暂停'}
            </button>
            <button
              onClick={handleTriggerNow}
              disabled={ocrTesting}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              <ScanEye className="h-3.5 w-3.5 text-emerald-600" />
              {ocrTesting ? '识别中...' : '立即采样一次'}
            </button>
            <button
              onClick={() => onNavigate('reports')}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-medium text-white shadow-sm hover:bg-emerald-700"
            >
              一键生成日报
            </button>
          </div>
        </div>
        {toast && (
          <div className="mt-3 rounded-lg bg-emerald-50 px-3 py-2 text-xs text-emerald-800 border border-emerald-200">
            {toast}
          </div>
        )}
      </div>

      {/* Work Overview Card */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-sm">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-slate-800">工作概览</h2>
          <button
            onClick={handleRefreshSummary}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs text-slate-600 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            AI 刷新概览
          </button>
        </div>
        <p className="mt-3 text-sm leading-relaxed text-slate-600">
          {data?.overview_text || '正在加载今日工作概览...'}
        </p>

        <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div
            onClick={() => onNavigate('timeline')}
            className="cursor-pointer rounded-xl bg-slate-50/80 p-4 border border-slate-100 hover:border-emerald-200 transition"
          >
            <div className="text-2xl font-bold text-slate-900">{data?.record_count ?? 0}</div>
            <div className="mt-1 text-xs text-slate-500">记录条数</div>
          </div>
          <div
            onClick={() => onNavigate('apps')}
            className="cursor-pointer rounded-xl bg-slate-50/80 p-4 border border-slate-100 hover:border-emerald-200 transition"
          >
            <div className="text-2xl font-bold text-slate-900">{data?.focus_hours ?? 0}h</div>
            <div className="mt-1 text-xs text-slate-500">专注时长</div>
          </div>
          <div
            onClick={() => onNavigate('apps')}
            className="cursor-pointer rounded-xl bg-slate-50/80 p-4 border border-slate-100 hover:border-emerald-200 transition"
          >
            <div className="text-2xl font-bold text-emerald-700">{data?.primary_work || '暂无记录'}</div>
            <div className="mt-1 text-xs text-slate-500">主要工作</div>
          </div>
        </div>
      </div>

      {/* 3D / 2D Time Slot Record Card */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-sm">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-slate-800">时段记录</h2>
          <div className="flex flex-wrap items-center gap-4 text-xs text-slate-600">
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input
                type="checkbox"
                checked={is3D}
                onChange={(e) => setIs3D(e.target.checked)}
                className="h-3.5 w-3.5 rounded accent-emerald-600"
              />
              3D 展示
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input
                type="checkbox"
                checked={showPrevTwo}
                onChange={(e) => setShowPrevTwo(e.target.checked)}
                className="h-3.5 w-3.5 rounded accent-emerald-600"
              />
              展示前两日时段热力
            </label>
            <div className="flex items-center gap-1 text-[11px] text-slate-400">
              <span>少</span>
              {['#e2e8f0', '#bbf7d0', '#86efac', '#4ade80', '#16a34a'].map((c) => (
                <span key={c} className="inline-block h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: c }} />
              ))}
              <span>多</span>
            </div>
          </div>
        </div>

        <SlotBarChart3D
          series={data?.slot_series || []}
          is3D={is3D}
          showPrevTwoDays={showPrevTwo}
        />
      </div>
    </div>
  );
};
