"use client";

import { useEffect, useState } from "react";
import { Clapperboard } from "lucide-react";
import { dateWindowLabel, type Account, type DateWindow } from "@/lib/demo-data";
import { type StarDramaAccountsPayload, type StarDramaResult, type StarDramasPayload } from "@/lib/star-api";
import { useStarQuery } from "@/lib/use-star-query";
import { DateRangePicker } from "../date-range-picker";
import { compact, money } from "../format";
import { RevenueTable, type RevenueColumn } from "../revenue-table";
import { Card } from "../ui/card";
import { AccountAvatar, EmptyList, SearchBox } from "./shared";

export function DramasView({ range, onRangeChange, accounts, available }: { range: DateWindow; onRangeChange: (range: DateWindow) => void; accounts: Account[]; available?: { start: string; end: string } | null }) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const { data, error, loading } = useStarQuery<StarDramasPayload>({ section: "dramas", start: range.start, end: range.end, q: query, page, pageSize: 25 }, query ? 280 : 0);
  useEffect(() => { setPage(1); setExpanded(new Set()); }, [query, range.start, range.end]);
  const toggle = (id: string) => setExpanded(current => {
    const next = new Set(current);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });
  const columns: RevenueColumn<StarDramaResult>[] = [
    { id: "drama", label: "剧名", width: 340, render: row => <button type="button" onClick={() => toggle(row.id)} className="w-full text-left"><span className="block font-medium">{row.name}</span>{row.id === "__unknown__" && <span className="mt-1 block text-[10px] text-amber-600">尚无可靠剧名映射</span>}</button> },
    { id: "tasks", label: "任务数", width: 130, align: "right", render: row => compact(row.taskCount) },
    { id: "accounts", label: "账号数", width: 130, align: "right", render: row => compact(row.accountCount) },
    { id: "revenue", label: "区间收益", width: 160, align: "right", render: row => <strong className="tabular">{money(row.revenue)}</strong> },
    { id: "plays", label: "区间播放", width: 150, align: "right", render: row => compact(row.plays) },
    { id: "detail", label: "账号明细", width: 140, align: "right", render: row => <button type="button" onClick={() => toggle(row.id)} className="text-zinc-500 hover:underline">{expanded.has(row.id) ? "收起账号" : "查看账号"}</button> },
  ];
  return <div className="space-y-4">
    <div className="flex flex-wrap items-end justify-between gap-3"><div><h2 className="text-lg font-semibold">剧名收益</h2><p className="mt-1 text-sm text-zinc-500">按刷新归属日期汇总已扫码账号收益，展开查看各账号表现</p></div><DateRangePicker value={range} onChange={onRangeChange} available={available} /></div>
    <div className="grid gap-3 sm:grid-cols-3">
      {[["区间收益", data ? money(data.metrics.revenue) : "—", `收益日期 ${dateWindowLabel(range)}`], ["区间播放", data ? compact(data.metrics.plays) : "—", "已扫码账号合计"], ["剧名待补", data ? money(data.metrics.unknownRevenue) : "—", data ? `${data.metrics.unknownTasks} 个任务尚未确认剧名` : "—"]].map(([label, value, hint]) => <Card key={label} className="p-4"><p className="text-xs text-zinc-500">{label}</p><p className="mt-2 text-xl font-semibold tabular">{value}</p><p className="mt-1.5 text-[11px] text-zinc-400">{hint}</p></Card>)}
    </div>
    {!!data?.collection?.partialAccounts?.length && <p role="status" className="text-xs leading-6 text-amber-700 dark:text-amber-400">本轮部分采集：{data.collection.partialAccounts.map(account => `${account.name}（${account.id}，${account.errorCode?.startsWith("metrics_items_missing_") ? `缺少 ${account.errorCode.slice("metrics_items_missing_".length)} 项播放量，沿用上次累计值` : "部分数据缺失，已沿用可用历史值"}）`).join("；")}。</p>}
    {!!data?.collection?.failedAccounts?.length && <p role="status" className="text-xs leading-6 text-amber-700 dark:text-amber-400">本轮未更新：{data.collection.failedAccounts.map(account => `${account.name}（${account.id}，${account.errorCode?.endsWith("_status_8") ? "登录失效，需重新扫码" : "采集失败"}）`).join("；")}。如有上次已保存的数据，仍保留在汇总中，不计为本轮采集成功。</p>}
    <Card className="overflow-hidden">
      <div className="border-b border-zinc-100 p-4 dark:border-zinc-800"><SearchBox value={query} onChange={setQuery} placeholder="搜索剧名" /></div>
      {error && <p role="alert" className="p-4 text-xs text-red-600">剧名查询失败：{error}</p>}
      {loading ? <p role="status" className="p-12 text-center text-sm text-zinc-500">正在查询剧名收益…</p> : data?.dramas.length ? <RevenueTable name="剧名收益" rows={data.dramas} columns={columns} expanded={expanded} onExpand={toggle} detail={row => <DramaAccounts drama={row} range={range} accounts={accounts} />} /> : !error && <EmptyList icon={<Clapperboard className="h-5 w-5" />} title="没有符合条件的剧名" description="调整搜索或日期区间后再试。" />}
      {data && data.pagination.total > 0 && <div className="flex items-center justify-between border-t border-zinc-100 px-4 py-3 text-xs text-zinc-500 dark:border-zinc-800"><span>共 {data.pagination.total} 个剧名，第 {page} / {data.pagination.pageCount} 页</span><div className="flex gap-3"><button type="button" disabled={loading || page <= 1} onClick={() => { setPage(page - 1); setExpanded(new Set()); }} className="disabled:opacity-40">上一页</button><button type="button" disabled={loading || page >= data.pagination.pageCount} onClick={() => { setPage(page + 1); setExpanded(new Set()); }} className="disabled:opacity-40">下一页</button></div></div>}
    </Card>
    <p className="text-[11px] leading-6 text-zinc-400">收益日期：{dateWindowLabel(range)}；当日收益＝最新累计－昨日最终累计，同日刷新覆盖；账号异常时保留最后有效累计，不重复记收入。账号、素材、剧名共用同一份日报，未知剧名计入总额。{data?.collection ? `${data.collection.startedAt.slice(0, 16)} 采集${data.collection.status === "running" ? "进行中" : data.collection.status === "complete" ? "完成" : "部分完成"}：本批 ${data.collection.completedAccounts}/${data.collection.requestedAccounts} 个账号；当日成功 ${data.collection.successfulAccounts}/${data.collection.eligibleAccounts} 个已扫码账号。${data.collection.durationSeconds == null ? "" : `耗时 ${Math.floor(data.collection.durationSeconds / 60)} 分 ${data.collection.durationSeconds % 60} 秒，${data.collection.requestCount.toLocaleString()} 次请求。`}` : "等待首次采集。"}顶部“刷新数据”可重新查询。</p>
  </div>;
}

function DramaAccounts({ drama, range, accounts }: { drama: StarDramaResult; range: DateWindow; accounts: Account[] }) {
  const { data, error, loading } = useStarQuery<StarDramaAccountsPayload>({ section: "drama-accounts", dramaId: drama.id, start: range.start, end: range.end });
  const byId = new Map(accounts.map(account => [account.id, account]));
  return <section aria-label={drama.name + "账号收益"} className="min-w-0">
    <div className="mb-4 pr-10"><h3 className="text-sm font-semibold">{drama.name} · 账号收益</h3><p className="mt-1 text-[11px] text-zinc-400">收益日期 {range.start} 至 {range.end} · 区间增量 · 按收益排序</p></div>
    {loading && <p role="status" className="py-4 text-xs text-zinc-500">正在查询账号明细…</p>}
    {error && <p role="alert" className="text-xs text-red-600">{error}</p>}
    {data && !data.accounts.length && <p className="py-4 text-xs text-zinc-500">此区间没有账号明细</p>}
    {data && data.accounts.length > 0 && <div role="region" aria-label="剧名关联账号列表" tabIndex={0} className="revenue-scroll max-h-[520px] overflow-y-auto overscroll-contain pr-3">
      {data.accounts.map(row => { const account = byId.get(row.id); return <div key={row.id} className="flex min-h-[58px] items-center gap-3 border-b border-zinc-100/80 py-2 last:border-0 dark:border-zinc-800/60">{account && <AccountAvatar account={account} size="sm" />}<div className="min-w-0 flex-1"><p className="truncate text-xs font-medium">{account?.name ?? `账号 ${row.id}`}</p><p className="mt-0.5 truncate text-[10px] text-zinc-400">{row.id} · {row.taskCount} 个任务</p></div><div className="shrink-0 text-right"><p className="tabular text-xs font-semibold">{money(row.revenue)}</p><p className="mt-0.5 tabular text-[10px] text-zinc-400">播放 {compact(row.plays)}</p></div></div>; })}
    </div>}
  </section>;
}
