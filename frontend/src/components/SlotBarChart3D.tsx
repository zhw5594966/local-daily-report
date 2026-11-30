import React, { useEffect, useRef, useState } from 'react';
import type { DaySlotSeries } from '../types';

interface Props {
  series: DaySlotSeries[];
  is3D: boolean;
  showPrevTwoDays: boolean;
}

function barColor(minutes: number): [string, string, string] {
  if (minutes <= 0.2) return ['#f1f5f9', '#e2e8f0', '#cbd5e1'];
  if (minutes < 6) return ['#bbf7d0', '#86efac', '#4ade80'];
  if (minutes < 14) return ['#86efac', '#4ade80', '#22c55e'];
  if (minutes < 22) return ['#4ade80', '#22c55e', '#16a34a'];
  return ['#22c55e', '#16a34a', '#15803d'];
}

function dayShortLabel(dateKey: string, idx: number, total: number): string {
  const [y, m, d] = dateKey.split('-').map(Number);
  const wk = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][new Date(y, m - 1, d).getDay()];
  if (idx === total - 1) return `今天 · ${wk}`;
  if (idx === total - 2) return `昨天 · ${wk}`;
  return `前天 · ${wk}`;
}

export const SlotBarChart3D: React.FC<Props> = ({ series, is3D, showPrevTwoDays }) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [yaw, setYaw] = useState(-0.28);
  const [pitch, setPitch] = useState(0.62);
  const [zoom, setZoom] = useState(1.0);
  const [tooltip, setTooltip] = useState<{ x: number; y: number; text: string } | null>(null);
  const dragRef = useRef<{ active: boolean; x: number; y: number }>({ active: false, x: 0, y: 0 });
  const barsHitRef = useRef<{ x: number; y: number; w: number; h: number; label: string }[]>([]);

  const visibleSeries = showPrevTwoDays ? series : series.slice(-1);

  // Aggregate 48 half-hour slots into 24 hourly bars for crisp visual density
  const hourlyRows = visibleSeries.map((row) => {
    const hours: number[] = [];
    for (let h = 0; h < 24; h++) {
      const m = (row.slots[h * 2] || 0) + (row.slots[h * 2 + 1] || 0);
      hours.push(Math.min(60, Math.round(m * 10) / 10));
    }
    return { ...row, hours };
  });

  useEffect(() => {
    if (!is3D) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const width = canvas.clientWidth || 860;
    const height = 310;
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, height);

    const cx = width * 0.58;
    const cy = height * 0.62;
    const scaleX = (width / 37) * zoom;
    const scaleZ = 48 * zoom;
    const maxBarH = 112 * zoom;
    const cosY = Math.cos(yaw);
    const sinY = Math.sin(yaw);
    const sinP = Math.sin(pitch);

    const project = (gx: number, gy: number, gz: number) => {
      const rx = gx * cosY - gz * sinY;
      const rz = gx * sinY + gz * cosY;
      const sx = cx + rx * scaleX;
      const sy = cy + rz * scaleZ * sinP - gy;
      return { x: sx, y: sy, depth: rz };
    };

    const hits: { x: number; y: number; w: number; h: number; label: string }[] = [];
    const nRows = hourlyRows.length;
    const rowStep = 1.45;
    const bw = 0.34;
    const bd = 0.32;

    const drawList: { depth: number; draw: () => void }[] = [];
    const labelAnchors: {
      rowIdx: number;
      isToday: boolean;
      anchorX: number;
      anchorY: number;
      labelX: number;
      labelY: number;
      title: string;
      meta: string;
    }[] = [];

    for (let r = 0; r < nRows; r++) {
      const row = hourlyRows[r];
      const gzCenter = (r - (nRows - 1) / 2) * rowStep;
      const isToday = r === nRows - 1;

      // Anchor point at left edge of hour-0 bar for this row
      const barEdge = project(-11.5 - bw - 0.15, 2, gzCenter);
      labelAnchors.push({
        rowIdx: r,
        isToday,
        anchorX: barEdge.x,
        anchorY: barEdge.y,
        labelX: Math.max(108, barEdge.x - 28),
        labelY: barEdge.y,
        title: dayShortLabel(row.date_key, r, nRows),
        meta: `${row.record_count}条 · ${row.focus_hours}h`,
      });

      for (let h = 0; h < 24; h++) {
        const mins = row.hours[h];
        const gx = h - 11.5;
        const barH = mins > 0.2 ? Math.max(10, (mins / 60) * maxBarH) : 5;
        const [topCol, frontCol, sideCol] = barColor(mins);
        const centerProj = project(gx, barH * 0.5, gzCenter);

        drawList.push({
          depth: centerProj.depth,
          draw: () => {
            const p000 = project(gx - bw, 0, gzCenter - bd);
            const p100 = project(gx + bw, 0, gzCenter - bd);
            const p101 = project(gx + bw, 0, gzCenter + bd);
            const p001 = project(gx - bw, 0, gzCenter + bd);

            const p010 = project(gx - bw, barH, gzCenter - bd);
            const p110 = project(gx + bw, barH, gzCenter - bd);
            const p111 = project(gx + bw, barH, gzCenter + bd);
            const p011 = project(gx - bw, barH, gzCenter + bd);

            // Front face
            ctx.beginPath();
            ctx.moveTo(p001.x, p001.y);
            ctx.lineTo(p101.x, p101.y);
            ctx.lineTo(p111.x, p111.y);
            ctx.lineTo(p011.x, p011.y);
            ctx.closePath();
            ctx.fillStyle = frontCol;
            ctx.fill();

            // Side face
            ctx.beginPath();
            ctx.moveTo(p101.x, p101.y);
            ctx.lineTo(p100.x, p100.y);
            ctx.lineTo(p110.x, p110.y);
            ctx.lineTo(p111.x, p111.y);
            ctx.closePath();
            ctx.fillStyle = sideCol;
            ctx.fill();

            // Top face
            ctx.beginPath();
            ctx.moveTo(p010.x, p010.y);
            ctx.lineTo(p110.x, p110.y);
            ctx.lineTo(p111.x, p111.y);
            ctx.lineTo(p011.x, p011.y);
            ctx.closePath();
            ctx.fillStyle = topCol;
            ctx.fill();

            hits.push({
              x: Math.min(p011.x, p010.x) - 3,
              y: Math.min(p010.y, p110.y) - 3,
              w: Math.abs(p100.x - p001.x) + 8,
              h: Math.abs(p001.y - p010.y) + 6,
              label: `${row.date_key} ${String(h).padStart(2, '0')}:00 — 活跃 ${mins} 分钟`,
            });
          },
        });
      }
    }

    // Hour axis ticks on front row
    const frontZ = ((nRows - 1) / 2) * rowStep + 1.05;
    for (let h = 0; h <= 21; h += 3) {
      const p = project(h - 11.5, 0, frontZ);
      drawList.push({
        depth: p.depth + 20,
        draw: () => {
          ctx.fillStyle = '#94a3b8';
          ctx.font = '11px "Microsoft YaHei UI", sans-serif';
          ctx.textAlign = 'center';
          ctx.fillText(`${h}:00`, p.x, p.y + 14);
        },
      });
    }

    drawList.sort((a, b) => a.depth - b.depth);
    for (const item of drawList) item.draw();

    // Collision-free row labels on the left with leader lines and clear typography hierarchy
    const minGap = 40;
    const sortedLabels = [...labelAnchors].sort((a, b) => a.labelY - b.labelY);
    const sharedLabelX = Math.max(
      118,
      Math.min(...sortedLabels.map((l) => l.anchorX)) - 34
    );
    for (let i = 1; i < sortedLabels.length; i++) {
      if (sortedLabels[i].labelY - sortedLabels[i - 1].labelY < minGap) {
        sortedLabels[i].labelY = sortedLabels[i - 1].labelY + minGap;
      }
    }
    // Keep within vertical canvas bounds if pushed down
    const bottomOverflow = sortedLabels.length
      ? sortedLabels[sortedLabels.length - 1].labelY - (height - 24)
      : 0;
    if (bottomOverflow > 0) {
      for (const item of sortedLabels) {
        item.labelY -= bottomOverflow;
      }
    }

    for (const item of sortedLabels) {
      // Subtle connector line from label to row start
      ctx.save();
      ctx.strokeStyle = item.isToday ? '#86efac' : '#e2e8f0';
      ctx.lineWidth = item.isToday ? 1.5 : 1;
      ctx.beginPath();
      ctx.moveTo(sharedLabelX + 8, item.labelY);
      ctx.lineTo(sharedLabelX + 18, item.labelY);
      ctx.lineTo(item.anchorX - 4, item.anchorY);
      ctx.stroke();

      // Anchor dot
      ctx.fillStyle = item.isToday ? '#16a34a' : '#cbd5e1';
      ctx.beginPath();
      ctx.arc(sharedLabelX + 8, item.labelY, item.isToday ? 3 : 2.2, 0, Math.PI * 2);
      ctx.fill();

      // Title line (distinct font size/weight/color for Today vs previous days)
      ctx.textAlign = 'right';
      ctx.fillStyle = item.isToday ? '#0f172a' : '#64748b';
      ctx.font = item.isToday
        ? '700 13px "Microsoft YaHei UI", sans-serif'
        : '500 11.5px "Microsoft YaHei UI", sans-serif';
      ctx.fillText(item.title, sharedLabelX, item.labelY - 2);

      // Meta line (smaller, clearly separated vertically)
      ctx.fillStyle = item.isToday ? '#15803d' : '#94a3b8';
      ctx.font = item.isToday
        ? '600 11px "Microsoft YaHei UI", sans-serif'
        : '400 10.5px "Microsoft YaHei UI", sans-serif';
      ctx.fillText(item.meta, sharedLabelX, item.labelY + 13);
      ctx.restore();
    }

    barsHitRef.current = hits;
  }, [hourlyRows, is3D, yaw, pitch, zoom]);

  if (!is3D) {
    return (
      <div className="space-y-3.5 py-2">
        {hourlyRows.map((row, idx) => {
          const isToday = idx === hourlyRows.length - 1;
          return (
            <div key={row.date_key} className="flex items-center gap-4">
              <div className="w-32 text-right shrink-0">
                <div className={isToday ? 'text-[13px] font-bold text-slate-900' : 'text-xs font-medium text-slate-500'}>
                  {dayShortLabel(row.date_key, idx, hourlyRows.length)}
                </div>
                <div className={isToday ? 'text-[11px] font-medium text-emerald-700' : 'text-[11px] text-slate-400'}>
                  {row.record_count}条 · {row.focus_hours}h
                </div>
              </div>
              <div className="grid gap-1 flex-1" style={{ gridTemplateColumns: 'repeat(24, minmax(0, 1fr))' }}>
                {row.hours.map((m, h) => {
                  const [, bg] = barColor(m);
                  return (
                    <div
                      key={h}
                      title={`${row.date_key} ${String(h).padStart(2, '0')}:00 · 活跃 ${m} 分钟`}
                      className="h-7 rounded transition-transform hover:scale-110"
                      style={{ backgroundColor: bg }}
                    />
                  );
                })}
              </div>
            </div>
          );
        })}
        <div className="flex justify-between pl-36 pr-1 text-[11px] text-slate-400">
          {[0, 3, 6, 9, 12, 15, 18, 21].map((h) => (
            <span key={h}>{h}:00</span>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="relative select-none">
      <canvas
        ref={canvasRef}
        className="w-full h-[310px] cursor-grab active:cursor-grabbing"
        onMouseDown={(e) => {
          dragRef.current = { active: true, x: e.clientX, y: e.clientY };
        }}
        onMouseUp={() => {
          dragRef.current.active = false;
        }}
        onMouseLeave={() => {
          dragRef.current.active = false;
          setTooltip(null);
        }}
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          if (dragRef.current.active) {
            const dx = e.clientX - dragRef.current.x;
            const dy = e.clientY - dragRef.current.y;
            dragRef.current = { active: true, x: e.clientX, y: e.clientY };
            setYaw((v) => Math.max(-0.85, Math.min(0.55, v + dx * 0.006)));
            setPitch((v) => Math.max(0.32, Math.min(1.0, v + dy * 0.005)));
            setTooltip(null);
            return;
          }
          const mx = e.clientX - rect.left;
          const my = e.clientY - rect.top;
          const hit = [...barsHitRef.current]
            .reverse()
            .find((b) => mx >= b.x && mx <= b.x + b.w && my >= b.y && my <= b.y + b.h);
          if (hit) {
            setTooltip({ x: mx, y: my - 10, text: hit.label });
          } else {
            setTooltip(null);
          }
        }}
        onWheel={(e) => {
          if (e.ctrlKey || e.metaKey) {
            e.preventDefault();
            setZoom((z) => Math.max(0.7, Math.min(1.45, z - e.deltaY * 0.001)));
          }
        }}
        onDoubleClick={() => {
          setYaw(-0.28);
          setPitch(0.62);
          setZoom(1.0);
        }}
      />
      {tooltip && (
        <div
          className="pointer-events-none absolute z-10 rounded-lg bg-slate-900/90 px-2.5 py-1 text-xs text-white shadow"
          style={{ left: Math.min(tooltip.x + 10, 620), top: Math.max(8, tooltip.y - 24) }}
        >
          {tooltip.text}
        </div>
      )}
      <div className="text-right text-[11px] text-slate-400">
        拖动旋转 · 按住 Ctrl 滚轮缩放 · 双击复位
      </div>
    </div>
  );
};
