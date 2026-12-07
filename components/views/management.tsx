"use client";

import { useMemo, useState } from "react";
import {
  CheckCircle2, CircleAlert, Clock3, Eye, FolderTree, KeyRound, Plus, ShieldCheck, UsersRound, Wifi, WifiOff,
} from "lucide-react";
import type { Account, AccountGroup, AuditLog } from "@/lib/demo-data";
import { Card } from "../ui/card";
import { Button } from "../ui/button";
import { AccountAvatar, AccountStatus, EmptyList, Segment } from "./shared";
import { shortDate } from "../format";

type Filter = "attention" | "all";

export function ManagementView({ accounts, groups, logs, onReconnect, onOpenAccount, onAddAccount }: {
  accounts: Account[];
  groups: AccountGroup[];
  logs: AuditLog[];
  onReconnect: (id: string) => void;
  onOpenAccount: (account: Account) => void;
  onAddAccount: () => void;
}) {
  const [filter, setFilter] = useState<Filter>("attention");
  const [query, setQuery] = useState("");
  const attention = useMemo(() => accounts.filter((account) => ["offline", "limited", "paused", "error"].includes(account.status)), [accounts]);
  const rows = (filter === "attention" ? attention : accounts).filter((account) => `${account.name} ${account.handle}`.toLowerCase().includes(query.toLowerCase()));
  const offline = accounts.filter((account) => account.status === "offline").length;
  const limited = accounts.filter((account) => account.status === "limited").length;
  const paused = accounts.filter((account) => account.status === "paused").length;
  return <div className="space-y-4 sm:space-y-5">
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div><h2 className="text-lg font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">账号管理</h2><p className="mt-1 text-sm text-zinc-500">检查账号连接状态并重新授权；上传和重传由分组任务统一处理</p></div>
      <div className="flex flex-wrap items-center gap-2"><Segment options={[{ value: "attention", label: `需关注 ${attention.length}` }, { value: "all", label: `全部 ${accounts.length}` }]} value={filter} onChange={setFilter} /><Button size="sm" onClick={onAddAccount}><Plus className="h-3.5 w-3.5" />新增账号</Button></div>
    </div>
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
      {[{ label: "掉线账号", value: offline, detail: "需重新授权", icon: WifiOff, tone: "red" }, { label: "接口限流", value: limited, detail: "等待平台恢复", icon: Clock3, tone: "amber" }, { label: "暂停账号", value: paused, detail: "不接收新任务", icon: UsersRound, tone: "zinc" }].map((item) => <Card key={item.label} className="p-4"><div className="flex items-start justify-between"><div><p className="text-xs text-zinc-500">{item.label}</p><p className="mt-2 text-2xl font-semibold tabular text-zinc-900 dark:text-zinc-100">{item.value}</p><p className="mt-1 text-[10px] text-zinc-400">{item.detail}</p></div><span className={item.tone === "red" ? "rounded-lg bg-red-50 p-2 text-red-600 dark:bg-red-950 dark:text-red-400" : item.tone === "amber" ? "rounded-lg bg-amber-50 p-2 text-amber-600 dark:bg-amber-950 dark:text-amber-400" : "rounded-lg bg-zinc-100 p-2 text-zinc-500 dark:bg-zinc-800"}><item.icon className="h-4 w-4" /></span></div></Card>)}
    </div>
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.8fr)_minmax(290px,.7fr)]">
      <Card className="overflow-hidden">
        <div className="flex flex-col gap-2 border-b border-zinc-100 p-4 sm:flex-row sm:items-center dark:border-zinc-800"><div className="flex items-center gap-2"><ShieldCheck className="h-4 w-4 text-zinc-400" /><div><h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">{filter === "attention" ? "需关注账号" : "全部账号"}</h3><p className="mt-0.5 text-[10px] text-zinc-400">上传、采集及登录校验发现异常后自动更新；未验证状态显示为“—”</p></div></div><label className="relative mt-2 block sm:ml-auto sm:mt-0"><input aria-label="搜索账号" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索账号" className="h-8 w-full rounded-lg border border-zinc-200 bg-white px-2.5 text-[11px] outline-none placeholder:text-zinc-400 dark:border-zinc-700 dark:bg-zinc-900 sm:w-48" /></label></div>
        {rows.length === 0 ? <EmptyList icon={<CheckCircle2 className="h-5 w-5" />} title="暂无符合条件的异常账号" description="未知状态不代表正常；切换到全部账号可查看详情或授权。" /> : <div className="divide-y divide-zinc-100 dark:divide-zinc-800">{rows.map((account) => {
          const group = groups.find((item) => item.id === account.groupId);
          return <div key={account.id} className="p-4"><div className="flex flex-wrap items-center gap-3"><AccountAvatar account={account} /><div className="min-w-0 flex-1"><div className="flex flex-wrap items-center gap-2"><p className="text-xs font-semibold text-zinc-900 dark:text-zinc-100">{account.name}</p><AccountStatus status={account.status} /><span className="inline-flex items-center gap-1 rounded-md bg-zinc-100 px-1.5 py-0.5 text-[9px] text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400"><FolderTree className="h-2.5 w-2.5" />{group?.name ?? "未分组"}</span></div><p className="mt-1 truncate text-[10px] text-zinc-400">{account.handle} · {account.lastError ?? (account.status === "unknown" ? "尚未验证上传登录态" : account.status === "online" ? "最近一次登录态验证正常" : "请查看账号状态或上传日志")}</p></div><div className="flex w-full items-center gap-2 sm:w-auto"><Button variant="outline" size="sm" onClick={() => onOpenAccount(account)}><Eye className="h-3 w-3" />详情</Button>{(!account.loginBound || ["offline", "unknown", "error"].includes(account.status)) && <Button size="sm" onClick={() => onReconnect(account.id)}><KeyRound className="h-3 w-3" />{account.loginBound ? "重新授权" : "新增账号"}</Button>}</div></div><div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 rounded-lg bg-zinc-50 p-2.5 text-[10px] text-zinc-500 dark:bg-zinc-800"><span className="flex items-center gap-1.5"><Wifi className="h-3 w-3" />最近状态更新 <b className="font-medium text-zinc-700 dark:text-zinc-300">{shortDate(account.lastSync)}</b></span><span className="hidden items-center gap-1.5 sm:flex"><FolderTree className="h-3 w-3" />取片目录 <b className="max-w-[280px] truncate font-medium text-zinc-700 dark:text-zinc-300">{group?.folder ?? "未设置"}</b></span><span className="hidden sm:block">成功率 <b className="font-medium text-zinc-700 dark:text-zinc-300">{account.successRate === null ? "—" : `${account.successRate.toFixed(1)}%`}</b></span></div></div>;
        })}</div>}
      </Card>
      <Card className="overflow-hidden"><div className="flex items-center justify-between p-4"><div><h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">授权记录</h3><p className="mt-0.5 text-[10px] text-zinc-400">账号状态相关操作</p></div><Clock3 className="h-4 w-4 text-zinc-400" /></div><div className="divide-y divide-zinc-100 border-t border-zinc-100 dark:divide-zinc-800 dark:border-zinc-800">{logs.slice(0, 8).map((log) => <div key={log.id} className="flex gap-2.5 px-4 py-3"><span className={log.tone === "warning" ? "mt-0.5 rounded-md bg-amber-50 p-1.5 text-amber-600 dark:bg-amber-950 dark:text-amber-400" : "mt-0.5 rounded-md bg-emerald-50 p-1.5 text-emerald-600 dark:bg-emerald-950 dark:text-emerald-400"}>{log.tone === "warning" ? <CircleAlert className="h-3 w-3" /> : <CheckCircle2 className="h-3 w-3" />}</span><div className="min-w-0 flex-1"><p className="text-[11px] font-medium text-zinc-700 dark:text-zinc-300">{log.action}</p><p className="mt-0.5 truncate text-[10px] text-zinc-400">{log.target}</p><p className="mt-1 text-[9px] text-zinc-400">{shortDate(log.time)}</p></div></div>)}</div></Card>
    </div>
  </div>;
}
