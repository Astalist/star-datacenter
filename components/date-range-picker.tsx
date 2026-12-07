"use client";

import { CalendarDays, Check, ChevronDown } from "lucide-react";
import { useRef, useState } from "react";
import {
  makeDateWindow,
  normalizeWindow,
  rangeLabels,
  type DateWindow,
  type PresetRange,
} from "@/lib/demo-data";
import { cn } from "@/lib/cn";
import { Button } from "./ui/button";

const options: Array<{ value: PresetRange; label: string }> = [
  { value: "today", label: rangeLabels.today },
  { value: "7d", label: rangeLabels["7d"] },
  { value: "14d", label: rangeLabels["14d"] },
  { value: "30d", label: rangeLabels["30d"] },
];

export function DateRangePicker({ value, onChange, disabled = false, available }: {
  value: DateWindow;
  onChange: (value: DateWindow) => void;
  disabled?: boolean;
  available?: { start: string; end: string } | null;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState({ start: value.start, end: value.end });
  const startInput = useRef<HTMLInputElement>(null);
  const endInput = useRef<HTMLInputElement>(null);
  const label = value.preset === "custom"
    ? `${value.start.replaceAll("-", "/")} - ${value.end.replaceAll("-", "/")}`
    : rangeLabels[value.preset];

  const toggle = () => {
    if (disabled) return;
    setDraft({ start: value.start, end: value.end });
    setOpen((current) => !current);
  };
  const choosePreset = (preset: PresetRange) => {
    if (available) {
      const start = new Date(`${available.end}T00:00:00Z`);
      start.setUTCDate(start.getUTCDate() - (preset === "today" ? 0 : preset === "7d" ? 6 : preset === "14d" ? 13 : 29));
      onChange({ preset, start: [start.toISOString().slice(0, 10), available.start].sort().at(-1)!, end: available.end });
    } else onChange(makeDateWindow(preset));
    setOpen(false);
  };
  const applyCustom = () => {
    const start = startInput.current?.value ?? draft.start;
    const end = endInput.current?.value ?? draft.end;
    if (!start || !end) return;
    onChange(normalizeWindow({ preset: "custom", start, end }));
    setOpen(false);
  };

  return <div className="relative">
    <button
      type="button"
      disabled={disabled}
      onClick={toggle}
      aria-expanded={open}
      aria-label="选择时间区间"
      className={cn(
        "inline-flex h-8 max-w-full items-center gap-2 rounded-lg border border-zinc-200 bg-white px-2.5 text-[11px] text-zinc-600 shadow-sm transition hover:bg-zinc-50 disabled:cursor-not-allowed disabled:opacity-40 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800",
      )}
    >
      <CalendarDays className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
      <span className="truncate tabular">{label}</span>
      <ChevronDown className={cn("h-3 w-3 shrink-0 text-zinc-400 transition-transform", open && "rotate-180")} />
    </button>
    {open && <>
      <button type="button" className="fixed inset-0 z-30 cursor-default" onClick={() => setOpen(false)} aria-label="关闭日期选择" tabIndex={-1} />
      <div className="absolute right-0 top-10 z-40 w-[300px] rounded-xl border border-zinc-200 bg-white p-3 shadow-xl dark:border-zinc-700 dark:bg-zinc-900">
        <p className="px-1 text-[10px] font-medium text-zinc-400">快捷区间</p>
        <div className="mt-2 grid grid-cols-2 gap-1.5">
          {options.map((option) => <button key={option.value} type="button" onClick={() => choosePreset(option.value)} className={cn("flex h-8 items-center justify-between rounded-md border px-2.5 text-[11px] transition", value.preset === option.value ? "border-zinc-300 bg-zinc-100 font-medium text-zinc-900 dark:border-zinc-600 dark:bg-zinc-800 dark:text-zinc-100" : "border-transparent text-zinc-600 hover:bg-zinc-50 dark:text-zinc-400 dark:hover:bg-zinc-800")}>{option.label}{value.preset === option.value && <Check className="h-3 w-3" />}</button>)}
        </div>
        <div className="my-3 h-px bg-zinc-100 dark:bg-zinc-800" />
        <p className="px-1 text-[10px] font-medium text-zinc-400">自定义区间</p>
        <div className="mt-2 grid grid-cols-[1fr_auto_1fr] items-center gap-1.5">
          <input ref={startInput} aria-label="开始日期" type="date" min={available?.start} max={draft.end || available?.end} value={draft.start} onInput={(event) => setDraft((current) => ({ ...current, start: (event.target as HTMLInputElement).value }))} className="h-8 min-w-0 rounded-md border border-zinc-200 bg-white px-2 text-[10px] text-zinc-700 outline-none focus:border-zinc-300 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200" />
          <span className="text-[10px] text-zinc-400">至</span>
          <input ref={endInput} aria-label="结束日期" type="date" min={draft.start || available?.start} max={available?.end} value={draft.end} onInput={(event) => setDraft((current) => ({ ...current, end: (event.target as HTMLInputElement).value }))} className="h-8 min-w-0 rounded-md border border-zinc-200 bg-white px-2 text-[10px] text-zinc-700 outline-none focus:border-zinc-300 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200" />
        </div>
        <Button size="sm" className="mt-3 w-full justify-center" onClick={applyCustom} disabled={!draft.start || !draft.end}>应用区间</Button>
      </div>
    </>}
  </div>;
}
