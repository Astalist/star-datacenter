"use client";

import {
  Bell, ChevronDown, CircleHelp, Clapperboard, FolderKanban, FolderTree, LayoutDashboard, Menu, Moon, Settings,
  ShieldCheck, Sparkles, Sun, UsersRound, X,
} from "lucide-react";
import { useState } from "react";
import { cn } from "@/lib/cn";
import { StatusDot } from "./ui/badge";

export type PageKey = "overview" | "accounts" | "materials" | "dramas" | "upload-audit" | "management" | "groups" | "settings";

const sections: Array<{ label: string; items: Array<{ key: PageKey; label: string; icon: React.ElementType }> }> = [
  {
    label: "数据洞察",
    items: [
      { key: "overview", label: "账号总览", icon: LayoutDashboard },
      { key: "accounts", label: "账号收益", icon: UsersRound },
      { key: "materials", label: "素材收益", icon: FolderKanban },
      { key: "dramas", label: "剧名收益", icon: Clapperboard },
      { key: "upload-audit", label: "上传过审率", icon: ShieldCheck },
    ],
  },
  {
    label: "账号与配置",
    items: [
      { key: "management", label: "账号管理", icon: UsersRound },
      { key: "groups", label: "账号分组", icon: FolderTree },
      { key: "settings", label: "其他设置", icon: Settings },
    ],
  },
];

export function StarShell({ children, page, setPage, onRefresh, refreshing, alertCount, dataSource }: {
  children: React.ReactNode;
  page: PageKey;
  setPage: (page: PageKey) => void;
  onRefresh: () => void;
  refreshing: boolean;
  alertCount: number;
  dataSource?: string;
}) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [dark, setDark] = useState(false);
  const activeLabel = sections.flatMap((section) => section.items).find((item) => item.key === page)?.label ?? "账号总览";
  const toggleDark = () => {
    const next = !dark;
    setDark(next);
    document.documentElement.classList.toggle("dark", next);
  };
  return <div className="flex h-dvh overflow-hidden bg-zinc-50 text-zinc-900 dark:bg-zinc-950 dark:text-zinc-100">
    <div className={cn("fixed inset-0 z-30 bg-zinc-950/30 backdrop-blur-[1px] transition-opacity lg:hidden", mobileOpen ? "opacity-100" : "pointer-events-none opacity-0")} onClick={() => setMobileOpen(false)} />
    <aside className={cn("fixed inset-y-0 left-0 z-40 flex w-[248px] shrink-0 flex-col border-r border-zinc-200 bg-[#f7f7f8] transition-transform dark:border-zinc-800 dark:bg-zinc-900 lg:static lg:translate-x-0", mobileOpen ? "translate-x-0" : "-translate-x-full")}>
      <div className="flex h-[72px] items-center gap-2.5 border-b border-zinc-200 px-5 dark:border-zinc-800">
        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-zinc-900 dark:bg-zinc-100"><Sparkles className="h-4 w-4 text-white dark:text-zinc-900" /></div>
        <div className="min-w-0"><p className="truncate text-sm font-semibold text-zinc-900 dark:text-zinc-100">新星图中台</p><p className="mt-0.5 text-[10px] tracking-[.12em] text-zinc-400">STAR CONTROL</p></div>
        <button type="button" className="ml-auto rounded p-1 text-zinc-400 hover:bg-zinc-200 dark:hover:bg-zinc-800 lg:hidden" onClick={() => setMobileOpen(false)} aria-label="关闭导航"><X className="h-4 w-4" /></button>
      </div>
      <div className="border-b border-zinc-200 p-3 dark:border-zinc-800"><button type="button" className="flex w-full items-center gap-2.5 rounded-lg border border-zinc-200 bg-white px-3 py-2.5 text-left shadow-sm dark:border-zinc-700 dark:bg-zinc-800"><span className="flex h-7 w-7 items-center justify-center rounded-md bg-zinc-100 text-[11px] font-semibold text-zinc-700 dark:bg-zinc-700 dark:text-zinc-300">主</span><span className="min-w-0 flex-1"><span className="block text-xs font-medium text-zinc-800 dark:text-zinc-200">新星计划</span><span className="block text-[10px] text-zinc-400">生产工作空间</span></span><ChevronDown className="h-3.5 w-3.5 text-zinc-400" /></button></div>
      <nav className="scrollbar-thin flex-1 overflow-y-auto px-3 py-4">
        {sections.map((section) => <div key={section.label} className="mb-6"><p className="mb-2 px-3 text-[10px] font-medium uppercase tracking-wider text-zinc-400 dark:text-zinc-500">{section.label}</p><div className="space-y-0.5">{section.items.map((item) => { const Icon = item.icon; const active = item.key === page; return <button key={item.key} type="button" onClick={() => { setPage(item.key); setMobileOpen(false); }} className={cn("flex w-full items-center gap-2.5 rounded-lg px-3 py-2.5 text-sm transition-colors", active ? "bg-zinc-900 text-white shadow-sm dark:bg-zinc-100 dark:text-zinc-900" : "text-zinc-600 hover:bg-zinc-200/60 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100")}><Icon className="h-4 w-4 shrink-0" /><span>{item.label}</span>{item.key === "management" && <span className={cn("tabular ml-auto rounded-full px-1.5 py-0.5 text-[10px] font-medium", active ? "bg-white/20 text-white dark:bg-zinc-900/10 dark:text-zinc-900" : "bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-400")}>{alertCount}</span>}</button>; })}</div></div>)}
      </nav>
      <div className="border-t border-zinc-200 p-3 dark:border-zinc-800">
        <div className="flex items-center gap-2 rounded-lg bg-zinc-100 px-3 py-2.5 dark:bg-zinc-800/70"><StatusDot dot="bg-emerald-500" label={dataSource ?? "演示数据已载入"} className="min-w-0 text-[11px]" /><span className="ml-auto shrink-0 text-[10px] text-zinc-400">本地数据</span></div>
        <button type="button" className="mt-2 flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-zinc-500 hover:bg-zinc-200 dark:text-zinc-400 dark:hover:bg-zinc-800"><CircleHelp className="h-4 w-4" />帮助与说明</button>
        <div className="mt-3 flex items-center gap-2.5 border-t border-zinc-200 pt-3 dark:border-zinc-800"><span className="flex h-8 w-8 items-center justify-center rounded-full bg-zinc-300 text-xs font-medium text-zinc-700 dark:bg-zinc-700 dark:text-zinc-300">运</span><div className="min-w-0 flex-1"><p className="truncate text-xs font-medium text-zinc-800 dark:text-zinc-200">运营管理员</p><p className="truncate text-[10px] text-zinc-400">管理员</p></div><ChevronDown className="h-3.5 w-3.5 text-zinc-400" /></div>
      </div>
    </aside>
    <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
      <header className="flex h-[72px] shrink-0 items-center gap-2 border-b border-zinc-200 bg-white px-4 dark:border-zinc-800 dark:bg-zinc-900 sm:px-6">
        <button type="button" className="rounded-md p-1.5 hover:bg-zinc-100 dark:hover:bg-zinc-800 lg:hidden" onClick={() => setMobileOpen(true)} aria-label="切换导航"><Menu className="h-4 w-4" /></button>
        <div className="min-w-0"><p className="hidden text-[10px] text-zinc-400 sm:block">// 新星计划</p><h1 className="mt-0.5 truncate text-sm font-medium text-zinc-900 dark:text-zinc-100">{activeLabel}</h1></div>
        <div className="ml-auto flex items-center gap-1.5"><button type="button" onClick={onRefresh} disabled={refreshing} title="清除一小时查询缓存并读取最新数据" className="rounded-md p-1.5 text-zinc-500 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-zinc-800" aria-label="刷新数据" style={{display:"inline-flex",alignItems:"center"}}><span className="mr-1 text-xs">刷新数据</span><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className={cn("h-4 w-4", refreshing && "animate-spin")}><path d="M20 7v5h-5M4 17v-5h5" strokeLinecap="round" strokeLinejoin="round" /><path d="M6.1 8.5A7 7 0 0 1 18.8 7M17.9 15.5A7 7 0 0 1 5.2 17" strokeLinecap="round" /></svg></button><button type="button" className="relative rounded-md p-1.5 text-zinc-500 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-zinc-800" aria-label="通知"><Bell className="h-4 w-4" />{alertCount > 0 && <span className="absolute right-0.5 top-0.5 flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-red-500 px-0.5 text-[9px] font-semibold text-white">{alertCount}</span>}</button><button type="button" onClick={toggleDark} className="rounded-md p-1.5 text-zinc-500 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-zinc-800" aria-label="切换主题">{dark ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4" />}</button></div>
      </header>
      <main className="scrollbar-thin flex-1 overflow-y-auto"><div className="mx-auto w-full max-w-[1500px] p-4 sm:p-6">{children}</div></main>
    </div>
  </div>;
}
