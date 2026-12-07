"use client";

import { useState, type ReactNode } from "react";
import type { Account, Material } from "@/lib/demo-data";
import { cn } from "@/lib/cn";
import { statusMeta } from "../format";
import { Badge } from "../ui/badge";

export function AccountAvatar({ account, size = "md" }: { account: Account; size?: "sm" | "md" | "lg" }) {
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const colors: Record<string, string> = {
    violet: "bg-violet-100 text-violet-700 dark:bg-violet-950 dark:text-violet-300", blue: "bg-blue-100 text-blue-700 dark:bg-blue-950 dark:text-blue-300",
    rose: "bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-300", amber: "bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-300",
    emerald: "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300", orange: "bg-orange-100 text-orange-700 dark:bg-orange-950 dark:text-orange-300",
    pink: "bg-pink-100 text-pink-700 dark:bg-pink-950 dark:text-pink-300", cyan: "bg-cyan-100 text-cyan-700 dark:bg-cyan-950 dark:text-cyan-300",
    indigo: "bg-indigo-100 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300", teal: "bg-teal-100 text-teal-700 dark:bg-teal-950 dark:text-teal-300",
    slate: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300", lime: "bg-lime-100 text-lime-700 dark:bg-lime-950 dark:text-lime-300",
  };
  return <span className={cn("inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full font-semibold", size === "sm" ? "h-7 w-7 text-[10px]" : size === "lg" ? "h-12 w-12 text-sm" : "h-9 w-9 text-xs", colors[account.color])}>{account.avatarUrl && failedUrl !== account.avatarUrl ? <img src={account.avatarUrl} alt="" className="h-full w-full object-cover" referrerPolicy="no-referrer" onError={() => setFailedUrl(account.avatarUrl ?? null)} /> : account.name.slice(0, 2)}</span>;
}

export function AccountStatus({ status }: { status: Account["status"] }) {
  const meta = statusMeta[status];
  return <Badge className={meta.className} dot={meta.dot}>{meta.label}</Badge>;
}

export function MaterialArt({ material, size = "md" }: { material: Material; size?: "sm" | "md" | "lg" }) {
  const colors: Record<string, string> = {
    violet: "from-violet-950 via-violet-700 to-fuchsia-400", blue: "from-blue-950 via-blue-700 to-cyan-300", amber: "from-amber-950 via-orange-700 to-yellow-300",
    rose: "from-rose-950 via-rose-700 to-pink-300", emerald: "from-emerald-950 via-emerald-700 to-lime-300", cyan: "from-cyan-950 via-cyan-700 to-sky-300",
    indigo: "from-indigo-950 via-indigo-700 to-sky-400", orange: "from-orange-950 via-orange-700 to-amber-300",
  };
  return <div className={cn("relative shrink-0 overflow-hidden rounded-lg bg-gradient-to-br", colors[material.color] ?? colors.violet, size === "sm" ? "h-9 w-12" : size === "lg" ? "h-24 w-36" : "h-12 w-16")}><div className="absolute inset-0 opacity-20 [background-image:radial-gradient(circle_at_20%_20%,white_1px,transparent_1px),linear-gradient(135deg,transparent_50%,black_30%)] [background-size:8px_8px,100%_100%]" /><svg viewBox="0 0 40 40" className="absolute inset-0 h-full w-full opacity-60" fill="none"><path d="M-5 30 Q10 18 18 27 T42 16" stroke="white" strokeOpacity=".5" strokeWidth="1" /><path d="M-2 35 Q13 23 22 31 T44 20" stroke="white" strokeOpacity=".3" strokeWidth=".7" /></svg><span className="absolute bottom-1.5 right-1.5 flex h-4 w-4 items-center justify-center rounded-full bg-white/20 text-[8px] text-white backdrop-blur">▶</span></div>;
}

export function Segment<T extends string>({ options, value, onChange }: { options: Array<{ value: T; label: string }>; value: T; onChange: (value: T) => void }) {
  return <div className="inline-flex items-center gap-0.5 rounded-lg border border-zinc-200 bg-white p-0.5 dark:border-zinc-700 dark:bg-zinc-900">{options.map((option) => <button key={option.value} type="button" onClick={() => onChange(option.value)} className={cn("rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors", value === option.value ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900" : "text-zinc-500 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-zinc-800")}>{option.label}</button>)}</div>;
}

export function SearchBox({ value, onChange, placeholder = "搜索…" }: { value: string; onChange: (value: string) => void; placeholder?: string }) {
  return <label className="relative block w-full sm:w-60"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-zinc-400"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" strokeLinecap="round" /></svg><input value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} className="h-8 w-full rounded-lg border border-zinc-200 bg-white pl-8 pr-2.5 text-xs outline-none placeholder:text-zinc-400 focus:border-zinc-300 focus:ring-2 focus:ring-zinc-900/10 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100" /></label>;
}

export function Sheet({ children, onClose, title, description }: { children: ReactNode; onClose: () => void; title: string; description: string }) {
  return <div role="dialog" aria-modal="true" aria-label={title} className="fixed inset-0 z-50 flex justify-end bg-zinc-950/25 backdrop-blur-[1px]" onMouseDown={(event) => { if (event.currentTarget === event.target) onClose(); }}><div className="scrollbar-thin h-full w-full max-w-[540px] overflow-y-auto border-l border-zinc-200 bg-white shadow-2xl dark:border-zinc-800 dark:bg-zinc-900"><div className="sticky top-0 z-10 flex items-center justify-between border-b border-zinc-100 bg-white/95 px-5 py-4 backdrop-blur dark:border-zinc-800 dark:bg-zinc-900/95"><div><p className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">{title}</p><p className="mt-0.5 text-[11px] text-zinc-400">{description}</p></div><button type="button" onClick={onClose} className="flex h-8 w-8 items-center justify-center rounded-md text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800" aria-label="关闭"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4"><path d="m6 6 12 12M18 6 6 18" strokeLinecap="round" /></svg></button></div>{children}</div></div>;
}

export function EmptyList({ icon, title, description }: { icon: ReactNode; title: string; description: string }) {
  return <div className="flex flex-col items-center px-5 py-14 text-center"><span className="mb-3 rounded-full border border-zinc-200 bg-zinc-50 p-3 text-zinc-400 dark:border-zinc-700 dark:bg-zinc-800">{icon}</span><p className="text-sm font-medium text-zinc-800 dark:text-zinc-200">{title}</p><p className="mt-1 max-w-sm text-xs leading-5 text-zinc-500">{description}</p></div>;
}
