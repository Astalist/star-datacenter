"use client";

import { ShieldCheck } from "lucide-react";
import type { Account, DateWindow } from "@/lib/demo-data";
import type { StarUploadAuditPayload } from "@/lib/star-api";
import { useStarQuery } from "@/lib/use-star-query";
import { DateRangePicker } from "../date-range-picker";
import { compact } from "../format";
import { Card } from "../ui/card";
import { EmptyList } from "./shared";

const percent = (value: number | null) => value == null ? "—" : (value * 100).toFixed(1) + "%";

export function UploadAuditView({ range, onRangeChange, accounts }: {
  range: DateWindow;
  onRangeChange: (range: DateWindow) => void;
  accounts: Account[];
}) {
  const { data, error, loading } = useStarQuery<StarUploadAuditPayload>({
    section: "upload-audit", start: range.start, end: range.end,
  });
  const names = new Map(accounts.map(account => [account.id, account.name]));
  return <div className="space-y-4">
    <div className="flex flex-wrap items-end justify-between gap-3"><div><h2 className="text-lg font-semibold">上传过审率</h2><p className="mt-1 text-sm text-zinc-500">每日 09:00、15:00、21:00 拉取数据；21:00 拉取结束后巡检并形成当天最终结果</p></div><DateRangePicker value={range} onChange={onRangeChange} /></div>
    {error && <p role="alert" className="text-xs text-red-600">过审率查询失败：{error}</p>}
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <Card className="p-4"><p className="text-xs text-zinc-500">综合过审率</p><p className="mt-2 text-2xl font-semibold tabular">{data ? percent(data.summary.passRate) : "—"}</p><p className="mt-1 text-[11px] text-zinc-400">正常视频 ÷ 当天成功发布视频</p></Card>
      <Card className="p-4"><p className="text-xs text-zinc-500">成功发布</p><p className="mt-2 text-2xl font-semibold tabular">{data ? compact(data.summary.uploadedCount) : "—"}</p><p className="mt-1 text-[11px] text-zinc-400">{data ? data.summary.accounts + " 个账号" : "等待巡检"}</p></Card>
      <Card className="p-4"><p className="text-xs text-zinc-500">正常视频</p><p className="mt-2 text-2xl font-semibold tabular">{data ? compact(data.summary.normalCount) : "—"}</p><p className="mt-1 text-[11px] text-zinc-400">仅统计审核通过且正常分发</p></Card>
      <Card className="p-4"><p className="text-xs text-zinc-500">异常与待确认</p><p className="mt-2 text-2xl font-semibold tabular">{data ? compact(data.summary.reviewingCount + data.summary.rejectedCount + data.summary.reducedCount + data.summary.privateCount + data.summary.deletedCount + data.summary.pendingCount) : "—"}</p><p className="mt-1 text-[11px] text-zinc-400">审核中、拒绝、限流及待确认</p></Card>
    </div>
    <Card className="overflow-hidden">
      <div className="grid min-w-[820px] grid-cols-[minmax(180px,1.4fr)_90px_90px_90px_90px_90px_90px_100px] gap-2 border-b border-zinc-100 px-4 py-3 text-[10px] font-medium text-zinc-500 dark:border-zinc-800">
        <span>账号</span><span className="text-right">发布</span><span className="text-right">正常</span><span className="text-right">过审率</span><span className="text-right">审核中</span><span className="text-right">拒绝</span><span className="text-right">限流</span><span className="text-right">状态</span>
      </div>
      {loading ? <p role="status" className="p-12 text-center text-sm text-zinc-500">正在查询过审结果…</p> : data?.rows.length ? <div tabIndex={0} role="region" aria-label="账号过审率列表" className="max-h-[540px] overflow-auto">
        {data.rows.map(row => <div key={row.date + row.accountId} className="grid min-w-[820px] grid-cols-[minmax(180px,1.4fr)_90px_90px_90px_90px_90px_90px_100px] items-center gap-2 border-b border-zinc-100/80 px-4 py-3 text-xs last:border-0 dark:border-zinc-800/70">
          <div className="min-w-0"><p className="truncate font-medium" title={row.accountId}>{names.get(row.accountId) || row.accountId}</p><p className="mt-0.5 text-[10px] text-zinc-400">{row.date}</p></div>
          <span className="tabular text-right">{row.uploaded}</span>
          <span className="tabular text-right font-semibold text-emerald-600 dark:text-emerald-400">{row.normal}</span>
          <span className="tabular text-right font-semibold">{percent(row.passRate)}</span>
          <span className="tabular text-right">{row.reviewing}</span>
          <span className="tabular text-right text-red-600">{row.rejected}</span>
          <span className="tabular text-right text-amber-600">{row.reduced + row.private + row.deleted}</span>
          <span className="text-right text-[10px] text-zinc-500">{row.errorCode ? "查询异常" : row.isFinal ? "当天最终" : "巡检中"}</span>
        </div>)}
      </div> : !error && <EmptyList icon={<ShieldCheck className="h-5 w-5" />} title="暂无过审巡检结果" description="每天 21:00 拉取结束后自动巡检；首次结果生成后会在这里显示。" />}
    </Card>
    <p className="text-[11px] leading-5 text-zinc-400">统计起点为发布成功的网页作品，包含作品 ID；发布失败的任务不计入分母。“待确认”表示平台未返回明确审核状态，不当作通过。最后巡检：{data?.summary.checkedAt || "—"}。</p>
  </div>;
}
