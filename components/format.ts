export function compact(value: number | null | undefined) {
  if (value === null || value === undefined) return "—";
  if (value >= 100_000_000) return `${(value / 100_000_000).toFixed(2)}亿`;
  if (value >= 10_000) return `${(value / 10_000).toFixed(value >= 100_000 ? 1 : 2)}万`;
  return value.toLocaleString("zh-CN");
}

export function money(value: number | null | undefined) {
  if (value === null || value === undefined) return "—";
  return `¥${value.toLocaleString("zh-CN")}`;
}

export function shortDate(value: string | null | undefined) {
  if (!value) return "—";
  return new Intl.DateTimeFormat("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(value.replace(" ", "T")));
}

export const statusMeta = {
  online: { label: "正常", className: "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-400", dot: "bg-emerald-500" },
  offline: { label: "授权失效", className: "border-red-200 bg-red-50 text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400", dot: "bg-red-500" },
  limited: { label: "限流", className: "border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-400", dot: "bg-amber-500" },
  paused: { label: "暂停", className: "border-zinc-200 bg-zinc-50 text-zinc-600 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-400", dot: "bg-zinc-400" },
  error: { label: "上传异常", className: "border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-400", dot: "bg-amber-500" },
  unknown: { label: "—", className: "border-zinc-200 bg-zinc-50 text-zinc-500 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-400", dot: "bg-zinc-300" },
} as const;
