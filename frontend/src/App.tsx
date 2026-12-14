import React, { useEffect, useState } from 'react';
import {
  Briefcase,
  CheckSquare,
  FileText,
  Clock,
  Brain,
  Flame,
  BarChart3,
  History,
  Shield,
  Sliders,
} from 'lucide-react';
import { apiRequest } from './api/client';
import type { CollectorStatus, NavKey } from './types';
import { HomePage } from './pages/HomePage';
import { TimelinePage } from './pages/TimelinePage';
import { MemoryPage } from './pages/MemoryPage';
import { ReportsPage } from './pages/ReportsPage';
import { HistoryPage } from './pages/HistoryPage';
import { TodosPage } from './pages/TodosPage';
import { HeatmapPage } from './pages/HeatmapPage';
import { AppsPage } from './pages/AppsPage';
import { PrivacyPage } from './pages/PrivacyPage';
import { SettingsPage } from './pages/SettingsPage';

const MAIN_NAV: { key: NavKey; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { key: 'home', label: '今日工作', icon: Briefcase },
  { key: 'todos', label: '待办', icon: CheckSquare },
  { key: 'reports', label: '生成报告', icon: FileText },
  { key: 'timeline', label: '记忆时间线', icon: Clock },
  { key: 'memory', label: '长期记忆', icon: Brain },
  { key: 'heatmap', label: '热力图', icon: Flame },
  { key: 'apps', label: '应用记录', icon: BarChart3 },
  { key: 'history', label: '历史报告', icon: History },
];

const MORE_NAV: { key: NavKey; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { key: 'privacy', label: '隐私保护', icon: Shield },
  { key: 'settings', label: '模型与设置', icon: Sliders },
];

export default function App() {
  const [active, setActive] = useState<NavKey>('home');
  const [timelineDate, setTimelineDate] = useState<string | undefined>(undefined);
  const [status, setStatus] = useState<CollectorStatus | null>(null);

  const loadStatus = async () => {
    try {
      const res = await apiRequest<CollectorStatus>('/api/status');
      setStatus(res);
    } catch {
      // backend starting up
    }
  };

  useEffect(() => {
    loadStatus();
    const timer = setInterval(loadStatus, 5000);
    return () => clearInterval(timer);
  }, []);

  const renderNavBtn = (item: (typeof MAIN_NAV)[number]) => {
    const Icon = item.icon;
    const isActive = active === item.key;
    return (
      <button
        key={item.key}
        onClick={() => setActive(item.key)}
        className={`flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition ${
          isActive
            ? 'bg-emerald-50 text-emerald-700 shadow-sm ring-1 ring-emerald-200/70'
            : 'text-slate-600 hover:bg-slate-100/80 hover:text-slate-900'
        }`}
      >
        <Icon className={`h-4 w-4 ${isActive ? 'text-emerald-600' : 'text-slate-400'}`} />
        <span>{item.label}</span>
      </button>
    );
  };

  return (
    <div className="flex h-screen overflow-hidden bg-[#f8faf9]">
      {/* Left Sidebar matching reference screenshots */}
      <aside className="flex w-56 shrink-0 flex-col border-r border-slate-200/80 bg-[#f3f5f4] px-3 py-4">
        <div className="mb-4 flex items-center gap-2.5 px-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-emerald-600 text-sm font-bold text-white shadow-sm">
            日
          </div>
          <div>
            <div className="text-sm font-bold text-slate-900">本地日报助手</div>
            <div className="text-[10px] text-slate-400">离线隐私 · indra-ocr</div>
          </div>
        </div>

        <nav className="flex-1 space-y-1 overflow-y-auto">
          {MAIN_NAV.map(renderNavBtn)}
          <div className="pb-1 pt-4 pl-3 text-[11px] font-medium text-slate-400">更多</div>
          {MORE_NAV.map(renderNavBtn)}
        </nav>

        {/* Live Status Footer */}
        <div className="mt-3 rounded-xl border border-slate-200/80 bg-white p-3 text-[11px]">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 font-medium text-slate-700">
              <span
                className={`h-2 w-2 rounded-full ${
                  status?.paused ? 'bg-amber-400' : status?.running ? 'bg-emerald-500 animate-pulse' : 'bg-slate-300'
                }`}
              />
              {status?.paused ? '采集已暂停' : '静默记录中'}
            </span>
            <span className="text-[10px] text-slate-400">
              {status?.ocr?.ready ? 'OCR就绪' : 'OCR未配置'}
            </span>
          </div>
          <div className="mt-1.5 truncate text-slate-500" title={status?.current_window?.window_title || ''}>
            当前：{status?.current_window?.app_display_name || '等待活动...'}
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 overflow-y-auto px-7 py-6">
        <div className="mx-auto max-w-6xl">
          {active === 'home' && (
            <HomePage status={status} onRefreshStatus={loadStatus} onNavigate={setActive} />
          )}
          {active === 'timeline' && (
            <TimelinePage initialDate={timelineDate} onOpenSettings={() => setActive('settings')} />
          )}
          {active === 'memory' && <MemoryPage />}
          {active === 'reports' && <ReportsPage />}
          {active === 'history' && <HistoryPage />}
          {active === 'todos' && <TodosPage />}
          {active === 'heatmap' && (
            <HeatmapPage
              onJumpDate={(dk) => {
                setTimelineDate(dk);
                setActive('timeline');
              }}
            />
          )}
          {active === 'apps' && <AppsPage />}
          {active === 'privacy' && <PrivacyPage />}
          {active === 'settings' && <SettingsPage />}
        </div>
      </main>
    </div>
  );
}
