import React, { useEffect, useMemo, useState } from 'react';
import { apiRequest, todayDateKey } from '../api/client';
import { EChartBox } from '../components/EChartBox';
import type { AppsAnalytics } from '../types';

export const AppsPage: React.FC = () => {
  const today = todayDateKey();
  const [period, setPeriod] = useState<'today' | 'week' | 'month' | 'custom'>('week');
  const [customStart, setCustomStart] = useState(today);
  const [customEnd, setCustomEnd] = useState(today);
  const [metric, setMetric] = useState<'active' | 'switches'>('active');
  const [topN, setTopN] = useState(20);
  const [chartTab, setChartTab] = useState<'period_flow' | 'switch_flow' | 'bar' | 'pie'>('period_flow');
  const [data, setData] = useState<AppsAnalytics | null>(null);

  const load = async () => {
    const p = new URLSearchParams({ period, top: String(topN) });
    if (period === 'custom') {
      p.set('start', customStart);
      p.set('end', customEnd);
    }
    const res = await apiRequest<AppsAnalytics>(`/api/apps/analytics?${p.toString()}`);
    setData(res);
  };

  useEffect(() => {
    load();
  }, [period, topN, customStart, customEnd]);

  const chartOption = useMemo(() => {
    if (!data) return {};

    if (chartTab === 'period_flow') {
      const hasLinks = data.period_flow.links.length > 0;
      return {
        tooltip: {
          trigger: 'item',
          formatter: (p: any) =>
            p.dataType === 'edge'
              ? `${p.data.source} → ${p.data.target}<br/>使用时长：<b>${p.data.value} 小时</b>`
              : `${p.name}`,
        },
        series: hasLinks
          ? [
              {
                type: 'sankey',
                left: 56,
                right: 160,
                top: 16,
                bottom: 16,
                nodeWidth: 14,
                nodeGap: 12,
                emphasis: { focus: 'adjacency' },
                data: data.period_flow.nodes,
                links: data.period_flow.links,
                lineStyle: { color: 'gradient', curveness: 0.5, opacity: 0.38 },
                label: { color: '#334155', fontSize: 12 },
              },
            ]
          : [],
        graphic: !hasLinks
          ? { type: 'text', left: 'center', top: 'middle', style: { text: '该时段暂无应用流向数据', fill: '#94a3b8', fontSize: 13 } }
          : undefined,
      };
    }

    if (chartTab === 'switch_flow') {
      const hasLinks = data.switch_flow.links.length > 0;
      return {
        tooltip: {
          trigger: 'item',
          formatter: (p: any) =>
            p.dataType === 'edge'
              ? `${p.data.source} → ${p.data.target}<br/>切换次数：<b>${p.data.value} 次</b>`
              : `${p.name}`,
        },
        series: hasLinks
          ? [
              {
                type: 'sankey',
                left: 120,
                right: 140,
                top: 16,
                bottom: 16,
                nodeWidth: 14,
                emphasis: { focus: 'adjacency' },
                data: data.switch_flow.nodes,
                links: data.switch_flow.links,
                lineStyle: { color: 'source', curveness: 0.5, opacity: 0.35 },
                label: { color: '#334155', fontSize: 12 },
              },
            ]
          : [],
        graphic: !hasLinks
          ? { type: 'text', left: 'center', top: 'middle', style: { text: '暂无足够应用切换流向数据', fill: '#94a3b8', fontSize: 13 } }
          : undefined,
      };
    }

    if (chartTab === 'bar') {
      const list = [...data.apps].reverse();
      return {
        tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
        grid: { left: 130, right: 32, top: 16, bottom: 28 },
        xAxis: {
          type: 'value',
          name: metric === 'active' ? '小时' : '次数',
          axisLabel: { color: '#64748b' },
        },
        yAxis: {
          type: 'category',
          data: list.map((a) => a.name),
          axisLabel: { color: '#334155', fontSize: 12 },
        },
        series: [
          {
            type: 'bar',
            barMaxWidth: 20,
            itemStyle: { color: '#22c55e', borderRadius: [0, 6, 6, 0] },
            data: list.map((a) => (metric === 'active' ? a.hours : a.switches)),
          },
        ],
      };
    }

    // pie
    return {
      tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
      legend: { orient: 'vertical', right: 16, top: 'middle', textStyle: { fontSize: 12, color: '#475569' } },
      series: [
        {
          type: 'pie',
          radius: ['42%', '72%'],
          center: ['38%', '50%'],
          itemStyle: { borderRadius: 6, borderColor: '#fff', borderWidth: 2 },
          data: data.apps.slice(0, 10).map((a) => ({
            name: a.name,
            value: metric === 'active' ? a.hours : a.switches,
          })),
        },
      ],
    };
  }, [data, chartTab, metric]);

  const k = data?.kpis;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold text-slate-900">应用记录</h1>
          <p className="text-xs text-slate-500">查看各应用使用时长分布，了解时间花费结构与上下文切换情况</p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-xl border border-slate-200 bg-white p-1 text-xs">
            {(
              [
                ['today', '今日'],
                ['week', '本周'],
                ['month', '本月'],
                ['custom', '自定义'],
              ] as const
            ).map(([kKey, lbl]) => (
              <button
                key={kKey}
                onClick={() => setPeriod(kKey)}
                className={`rounded-lg px-3 py-1 font-medium transition ${
                  period === kKey ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>
          {period === 'custom' && (
            <div className="flex items-center gap-1.5 text-xs">
              <input
                type="date"
                value={customStart}
                onChange={(e) => setCustomStart(e.target.value)}
                className="rounded-lg border border-slate-200 bg-white px-2 py-1"
              />
              <span>至</span>
              <input
                type="date"
                value={customEnd}
                onChange={(e) => setCustomEnd(e.target.value)}
                className="rounded-lg border border-slate-200 bg-white px-2 py-1"
              />
            </div>
          )}
        </div>
      </div>

      {/* 6 KPI Cards matching screenshot 4 */}
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3">
        {[
          ['总应用数', `${k?.total_apps ?? 0}`],
          ['活跃时长', `${k?.active_hours ?? 0}小时`],
          ['空闲时长', `${k?.idle_hours ?? 0}小时`],
          ['日均时长', `${k?.daily_avg_hours ?? 0}小时`],
          ['应用切换次数', `${k?.app_switches ?? 0}`],
          ['最长连续专注', `${k?.longest_focus_minutes ?? 0}分钟`],
        ].map(([label, val]) => (
          <div key={label} className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
            <div className="text-xs text-slate-400">{label}</div>
            <div className="mt-2 text-2xl font-bold text-slate-900">{val}</div>
          </div>
        ))}
      </div>

      {/* Distribution Chart Card matching screenshot 4 */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-slate-800">应用时长分布</h2>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={metric}
              onChange={(e) => setMetric(e.target.value as any)}
              className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs"
            >
              <option value="active">活跃时长</option>
              <option value="switches">切换次数</option>
            </select>
            <select
              value={topN}
              onChange={(e) => setTopN(Number(e.target.value))}
              className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs"
            >
              <option value={10}>Top 10</option>
              <option value={20}>Top 20</option>
              <option value={100}>全部</option>
            </select>
            <div className="inline-flex rounded-xl border border-slate-200 bg-slate-50 p-0.5 text-xs">
              {(
                [
                  ['period_flow', '时段流向'],
                  ['switch_flow', '切换流向'],
                  ['bar', '柱状图'],
                  ['pie', '饼图'],
                ] as const
              ).map(([tabKey, lbl]) => (
                <button
                  key={tabKey}
                  onClick={() => setChartTab(tabKey)}
                  className={`rounded-lg px-2.5 py-1 font-medium transition ${
                    chartTab === tabKey ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500 hover:text-slate-800'
                  }`}
                >
                  {lbl}
                </button>
              ))}
            </div>
          </div>
        </div>

        <EChartBox option={chartOption} height={420} />
      </div>
    </div>
  );
};
