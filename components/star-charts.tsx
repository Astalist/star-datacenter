"use client";

import { useMemo, useState } from "react";
import type { TrendPoint } from "@/lib/demo-data";
import { compact, money } from "./format";

export function RevenueChart({ data, label }: { data: TrendPoint[]; label: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const chart = useMemo(() => {
    const width = 900, height = 260, left = 48, right = 16, top = 15, bottom = 26;
    const cw = width - left - right, ch = height - top - bottom;
    const values = data.map((point) => point.revenue);
    const max = Math.max(...values, 1), min = Math.min(...values, 0);
    const x = (index: number) => left + (index / Math.max(data.length - 1, 1)) * cw;
    const y = (value: number) => top + ch - ((value - min) / Math.max(max - min, 1)) * ch;
    const line = data.map((point, index) => `${index === 0 ? "M" : "L"}${x(index)},${y(point.revenue)}`).join(" ");
    const area = `${line} L${x(data.length - 1)},${top + ch} L${left},${top + ch} Z`;
    return { width, height, left, right, top, bottom, cw, ch, max, min, x, y, line, area };
  }, [data]);
  if (!data.length) return null;
  const grid = [0, 1, 2, 3, 4];
  const labels = [...new Set([0, Math.floor(data.length / 4), Math.floor(data.length / 2), Math.floor(data.length * .75), data.length - 1])];
  return <div className="relative">
    <svg viewBox={`0 0 ${chart.width} ${chart.height}`} className="h-[260px] w-full overflow-visible" preserveAspectRatio="none" onMouseLeave={() => setHover(null)} onMouseMove={(event) => { const rect = event.currentTarget.getBoundingClientRect(); setHover(Math.max(0, Math.min(data.length - 1, Math.round(((event.clientX - rect.left) / rect.width) * (data.length - 1))))); }}>
      <defs><linearGradient id="star-revenue-area" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="currentColor" stopOpacity=".18" /><stop offset="100%" stopColor="currentColor" stopOpacity=".01" /></linearGradient></defs>
      {grid.map((i) => { const y = chart.top + i * chart.ch / 4; return <g key={i}><line x1={chart.left} x2={chart.left + chart.cw} y1={y} y2={y} stroke="currentColor" strokeOpacity=".09" strokeDasharray="3 4" /><text x={chart.left - 8} y={y + 3} textAnchor="end" className="fill-zinc-400 text-[9px]">{compact(chart.max - i * (chart.max - chart.min) / 4)}</text></g>; })}
      <path d={chart.area} className="text-zinc-900 dark:text-zinc-100" fill="url(#star-revenue-area)" />
      <path d={chart.line} className="text-zinc-900 dark:text-zinc-100" fill="none" stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      {labels.map((index) => <text key={index} x={chart.x(index)} y={chart.height - 5} textAnchor={index === 0 ? "start" : index === data.length - 1 ? "end" : "middle"} className="fill-zinc-400 text-[9px]">{new Date(`${data[index].date}T00:00:00`).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" })}</text>)}
      {hover !== null && <g><line x1={chart.x(hover)} x2={chart.x(hover)} y1={chart.top} y2={chart.top + chart.ch} stroke="currentColor" strokeOpacity=".25" strokeDasharray="3 3" /><circle cx={chart.x(hover)} cy={chart.y(data[hover].revenue)} r="4" fill="white" stroke="currentColor" strokeWidth="2" /></g>}
    </svg>
    <div className="pointer-events-none absolute left-12 top-1 flex items-center gap-2 text-[10px] text-zinc-500"><span className="h-1.5 w-1.5 rounded-full bg-zinc-900 dark:bg-zinc-100" />{label}</div>
    {hover !== null && <div className="pointer-events-none absolute top-3 z-10 rounded-lg border border-zinc-200 bg-white/95 px-3 py-2 shadow-lg dark:border-zinc-700 dark:bg-zinc-900/95" style={{ left: `${(hover / Math.max(data.length - 1, 1)) * 92 + 3}%`, transform: hover > data.length * .75 ? "translateX(-100%)" : undefined }}><p className="text-[10px] text-zinc-400">{new Date(`${data[hover].date}T00:00:00`).toLocaleDateString("zh-CN", { month: "long", day: "numeric" })}</p><p className="mt-1 text-xs font-semibold text-zinc-900 dark:text-zinc-100">{money(data[hover].revenue)}</p><p className="mt-0.5 text-[10px] text-zinc-400">{compact(data[hover].plays)} 播放</p></div>}
  </div>;
}

export function MiniBars({ values, tone = "zinc" }: { values: number[]; tone?: "zinc" | "green" }) {
  const max = Math.max(...values, 1);
  return <div className="flex h-10 items-end gap-0.5">{values.map((value, index) => <span key={index} className={`min-w-1 flex-1 rounded-t-sm ${tone === "green" ? "bg-emerald-400" : "bg-zinc-300 dark:bg-zinc-700"}`} style={{ height: `${Math.max(value / max * 100, 8)}%` }} />)}</div>;
}
