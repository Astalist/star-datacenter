"use client";

import { CirclePlay, TrendingUp, UsersRound, WalletCards, Zap } from "lucide-react";
import { type StarOverviewPayload } from "@/lib/star-api";
import { useStarQuery } from "@/lib/use-star-query";
import { cn } from "@/lib/cn";
import { compact, money } from "../format";
import { Card } from "../ui/card";
import { RevenueChart } from "../star-charts";

function Metric({ label, value, detail, icon: Icon, trend, alert }: { label: string; value: string; detail: string; icon: React.ElementType; trend?: string; alert?: boolean }) {
  return <Card className="p-4 sm:p-5"><div className="flex items-start justify-between gap-2"><div><p className="text-xs text-zinc-500 dark:text-zinc-400">{label}</p><p className="tabular mt-2 text-2xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">{value}</p></div><span className={cn("flex h-8 w-8 shrink-0 items-center justify-center rounded-lg", alert ? "bg-amber-50 text-amber-700 dark:bg-amber-950 dark:text-amber-400" : "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400")}><Icon className="h-4 w-4" /></span></div><div className="mt-3 flex items-center justify-between gap-2 border-t border-zinc-100 pt-3 dark:border-zinc-800"><span className="truncate text-[11px] text-zinc-500">{detail}</span>{trend && <span className="inline-flex shrink-0 items-center gap-0.5 text-[10px] font-medium text-emerald-600 dark:text-emerald-400"><TrendingUp className="h-3 w-3" />{trend}</span>}</div></Card>;
}

export function OverviewView({ days, onDaysChange }: { days: number; onDaysChange: (days: number) => void }) {
  const { data, error } = useStarQuery<StarOverviewPayload>({ section: "overview", days: 30 });

  const periodText = `近 ${days} 天每日收益`;
  const trend = data?.trend.slice(-days) ?? [];
  const stats = data?.stats;
  return <div className="space-y-4 sm:space-y-5">
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div><h2 className="text-lg font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">账号运营总览</h2><p className="mt-1 text-sm text-zinc-500">今日账号健康、收益与分发表现</p></div>
      <div aria-label="收益走势时间区间" className="inline-flex rounded-lg border border-zinc-200 bg-white p-1 dark:border-zinc-700 dark:bg-zinc-900">{[7,14,30].map(value => <button key={value} type="button" aria-pressed={days===value} onClick={()=>onDaysChange(value)} className={cn("rounded-md px-3 py-1.5 text-xs", days===value ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900" : "text-zinc-500 hover:bg-zinc-100 dark:hover:bg-zinc-800")}>近 {value} 天</button>)}</div>
    </div>
    {error && <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-300">总览查询失败：{error}</div>}
    <div className={cn("grid grid-cols-1 gap-3 transition-opacity sm:grid-cols-2 xl:grid-cols-4", !data && "opacity-55")}>
      <Metric label="总收益" value={stats ? money(stats.revenue) : "—"} detail={data ? "截至 " + data.window.end + " 累计收益" : "正在查询累计收益"} icon={WalletCards} />
      <Metric label="总播放量" value={stats ? compact(stats.plays) : "—"} detail="内容整体曝光" icon={CirclePlay} />
      <Metric label="在线账号" value={stats ? `${stats.onlineAccounts} / ${stats.totalAccounts}` : "—"} detail={stats ? `${stats.unknownAccounts} 个账号状态未知` : "正在查询"} icon={UsersRound} alert={Boolean(stats?.unknownAccounts)} />
      <Metric label="失败上传" value="—" detail="当前数据源未提供" icon={Zap} />
    </div>
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.92fr)_minmax(300px,.72fr)]">
      <Card className="overflow-hidden">
        <div className="flex items-center justify-between gap-3 p-5 pb-0"><div><h3 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">收益走势</h3><p className="mt-0.5 text-sm text-zinc-500">按已保存的每日收益增量汇总</p></div><span className="text-[10px] text-zinc-400">{data ? data.window.end + " 收益 " + money(stats?.dailyRevenue) : periodText}</span></div>
        {data && days > data.trend.length && <p className="px-5 pt-3 text-[11px] text-amber-600">当前仅有 {data.window.start} 至 {data.window.end} 的每日数据，先展示可用的 {data.trend.length} 天；更早日期未导入。</p>}
        <div className="px-3 pb-2 pt-3 sm:px-5">{trend.length ? <RevenueChart key={days} data={trend} label={days > trend.length ? `可用 ${trend.length} 天每日收益` : periodText} /> : <div role="status" className="flex h-[260px] items-center justify-center text-sm text-zinc-500">{error ? "收益走势暂时无法加载" : "正在加载收益走势…"}</div>}</div>
      </Card>
      <Card>
        <div className="p-5">
          <div className="flex items-start justify-between"><div><h3 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">账号健康</h3><p className="mt-0.5 text-sm text-zinc-500">以实际上传与授权验证结果为准</p></div><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-4 w-4 text-zinc-400"><path d="M3 12h3l2.2-6 4.2 12 2.4-6H21" strokeLinecap="round" strokeLinejoin="round" /></svg></div>
          <div className="mt-6 flex items-center justify-center"><div className="relative flex h-36 w-36 items-center justify-center"><svg viewBox="0 0 120 120" className="h-36 w-36 -rotate-90"><circle cx="60" cy="60" r="50" fill="none" strokeWidth="11" className="stroke-zinc-100 dark:stroke-zinc-800" /><circle cx="60" cy="60" r="50" fill="none" strokeWidth="11" strokeLinecap="round" className="stroke-zinc-900 dark:stroke-zinc-100" strokeDasharray={`${stats?.totalAccounts ? stats.onlineAccounts / stats.totalAccounts * 314 : 0} 314`} /></svg><div className="absolute text-center"><p className="tabular text-2xl font-semibold text-zinc-900 dark:text-zinc-100">{stats?.totalAccounts ? Math.round(stats.onlineAccounts / stats.totalAccounts * 100) : 0}%</p><p className="mt-0.5 text-[10px] text-zinc-400">账号明确在线率</p></div></div></div>
          <div className="mt-5 grid grid-cols-2 gap-2">{[{ label: "在线", value: stats?.onlineAccounts ?? 0, dot: "bg-emerald-500" }, { label: "掉线", value: stats?.offlineAccounts ?? 0, dot: "bg-red-500" }, { label: "状态未知", value: stats?.unknownAccounts ?? 0, dot: "bg-zinc-300" }, { label: "素材", value: stats?.materialCount ?? 0, dot: "bg-zinc-400" }].map((item) => <div key={item.label} className="flex items-center gap-1.5 rounded-md bg-zinc-50 px-2 py-1.5 dark:bg-zinc-800"><span className={cn("h-1.5 w-1.5 rounded-full", item.dot)} /><span className="flex-1 text-[10px] text-zinc-500">{item.label}</span><span className="tabular text-[11px] font-medium text-zinc-800 dark:text-zinc-200">{item.value}</span></div>)}</div>
        </div>
      </Card>
    </div>
  </div>;
}
