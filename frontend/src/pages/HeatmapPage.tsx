import React, { useEffect, useMemo, useState } from 'react';
import { apiRequest } from '../api/client';
import { EChartBox } from '../components/EChartBox';
import type { HeatmapData } from '../types';

interface Props {
  onJumpDate: (dateKey: string) => void;
}

export const HeatmapPage: React.FC<Props> = ({ onJumpDate }) => {
  const [year, setYear] = useState(new Date().getFullYear());
  const [data, setData] = useState<HeatmapData | null>(null);

  useEffect(() => {
    apiRequest<HeatmapData>(`/api/heatmap?year=${year}`).then(setData);
  }, [year]);

  const calendarOption = useMemo(() => {
    const pairs = (data?.daily_calendar || []).map((d) => [d.date, d.hours]);
    return {
      tooltip: {
        formatter: (p: any) => `${p.value[0]}<br/>专注时长：<b>${p.value[1]} 小时</b><br/>点击查看当天时间线`,
      },
      visualMap: {
        min: 0,
        max: 10,
        calculable: false,
        orient: 'horizontal',
        left: 'center',
        bottom: 4,
        inRange: {
          color: ['#f1f5f9', '#bbf7d0', '#86efac', '#4ade80', '#22c55e', '#15803d'],
        },
      },
      calendar: {
        top: 28,
        left: 36,
        right: 20,
        cellSize: ['auto', 15],
        range: String(year),
        itemStyle: { borderWidth: 2, borderColor: '#fff', borderRadius: 3 },
        yearLabel: { show: false },
        dayLabel: { nameMap: 'ZH', color: '#94a3b8', fontSize: 11 },
        monthLabel: { nameMap: 'ZH', color: '#64748b', fontSize: 11 },
      },
      series: {
        type: 'heatmap',
        coordinateSystem: 'calendar',
        data: pairs,
      },
    };
  }, [data, year]);

  const weekHourOption = useMemo(() => {
    const matrix = data?.week_hour_matrix || [];
    const points: [number, number, number][] = [];
    for (let d = 0; d < matrix.length; d++) {
      for (let h = 0; h < (matrix[d]?.length || 0); h++) {
        points.push([h, d, matrix[d][h]]);
      }
    }
    return {
      tooltip: {
        position: 'top',
        formatter: (p: any) => {
          const days = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
          return `${days[p.value[1]]} ${String(p.value[0]).padStart(2, '0')}:00<br/>累计活跃：<b>${p.value[2]} 分钟</b>`;
        },
      },
      grid: { top: 20, bottom: 40, left: 48, right: 20 },
      xAxis: {
        type: 'category',
        data: Array.from({ length: 24 }, (_, i) => `${i}:00`),
        axisLabel: { color: '#64748b', fontSize: 11 },
      },
      yAxis: {
        type: 'category',
        data: ['周一', '周二', '周三', '周四', '周五', '周六', '周日'],
        axisLabel: { color: '#64748b', fontSize: 11 },
      },
      visualMap: {
        min: 0,
        max: Math.max(30, ...points.map((x) => x[2])),
        show: false,
        inRange: { color: ['#f8fafc', '#dcfce7', '#86efac', '#22c55e', '#15803d'] },
      },
      series: [
        {
          type: 'heatmap',
          data: points,
          itemStyle: { borderWidth: 2, borderColor: '#fff', borderRadius: 4 },
        },
      ],
    };
  }, [data]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold text-slate-900">热力图</h1>
          <p className="text-xs text-slate-500">洞察全年投入节奏与每周黄金高效时段，点击任意日期可直达当天记忆时间线</p>
        </div>
        <div className="flex items-center gap-3 text-xs">
          <span className="rounded-xl bg-white border border-slate-200 px-3 py-1.5 text-slate-600">
            活跃天数：<b>{data?.active_days ?? 0}</b> 天 · 累计专注：<b>{data?.total_hours ?? 0}</b> 小时
          </span>
          <select
            value={year}
            onChange={(e) => setYear(Number(e.target.value))}
            className="rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium"
          >
            {[year - 1, year, year + 1].map((y) => (
              <option key={y} value={y}>{y} 年</option>
            ))}
          </select>
        </div>
      </div>

      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
        <h2 className="mb-2 text-sm font-semibold text-slate-800">{year} 年每日专注热力图</h2>
        <EChartBox
          option={calendarOption}
          height={220}
          onClick={(p) => {
            if (p?.value?.[0]) onJumpDate(String(p.value[0]));
          }}
        />
      </div>

      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
        <h2 className="mb-2 text-sm font-semibold text-slate-800">周 × 小时作息专注分布</h2>
        <EChartBox option={weekHourOption} height={310} />
      </div>
    </div>
  );
};
