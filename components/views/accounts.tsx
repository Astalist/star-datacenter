"use client";
import { useEffect, useState } from "react";
import { Coins, Filter } from "lucide-react";
import { dateWindowLabel, type Account, type DateWindow } from "@/lib/demo-data";
import { toAccount, type StarAccountsPayload, type StarAccountResult, type StarContributionsPayload } from "@/lib/star-api";
import { useStarQuery } from "@/lib/use-star-query";
import { Card } from "../ui/card";
import { AccountAvatar, AccountStatus, EmptyList, SearchBox } from "./shared";
import { compact, money } from "../format";
import { DateRangePicker } from "../date-range-picker";
import { RevenueTable, type RevenueColumn } from "../revenue-table";

const selectClass = "h-8 rounded-lg border border-zinc-200 bg-white px-2 text-xs text-zinc-600 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-300";
export function AccountsView({ range, onRangeChange, openAccount, available }: { range: DateWindow; onRangeChange: (range: DateWindow) => void; openAccount: (account: Account) => void; available?: { start: string; end: string } | null }) {
  const [query,setQuery]=useState(""),[platform,setPlatform]=useState("全部平台"),[status,setStatus]=useState("全部状态"),[sort,setSort]=useState("revenue");
  const [expanded,setExpanded]=useState<Set<string>>(()=>new Set()),[page,setPage]=useState(1);
  const {data,error,loading}=useStarQuery<StarAccountsPayload>({section:"accounts",start:range.start,end:range.end,q:query,platform,status,sort,page,pageSize:25},query?280:0);
  useEffect(()=>{setPage(1);setExpanded(new Set());},[query,platform,status,sort,range.start,range.end]);
  const toggle=(id:string)=>setExpanded(current=>{const next=new Set(current);if(next.has(id))next.delete(id);else next.add(id);return next;});
  const columns:RevenueColumn<StarAccountResult>[]=[
    {id:"account",label:"账号",width:240,render:row=><button onClick={()=>openAccount(toAccount(row,0))} className="flex w-full items-center gap-2 text-left"><AccountAvatar account={toAccount(row,0)} size="sm"/><span className="min-w-0"><span className="block font-medium">{row.name}</span><span className="block text-[10px] text-zinc-400">{row.handle}</span></span></button>},
    {id:"platform",label:"平台 / 地区",width:130,render:row=><span>{row.platform}<span className="block text-zinc-400">{row.region || "—"}</span></span>},
    {id:"status",label:"状态",width:100,render:row=><AccountStatus status={row.status}/>},
    {id:"revenue",label:"区间收益",width:150,align:"right",render:row=><span title={row.periodRevenue === null ? (row.hasPeriodData ? "该区间日报未提供收益" : "所选区间没有该账号的收益日报") : undefined}><strong className="tabular">{money(row.periodRevenue)}</strong>{!row.hasPeriodData && <span className="mt-0.5 block text-[10px] font-normal text-zinc-400">区间暂无日报</span>}</span>},
    {id:"plays",label:"区间播放",width:140,align:"right",render:row=><span title={row.periodPlays === null ? "尚无该区间的播放数据" : undefined}>{compact(row.periodPlays)}</span>},
    {id:"totalRevenue",label:"累计收益",width:150,align:"right",render:row=><span title="已入库的最新累计收益，不受当前日期区间或授权状态影响">{money(row.totalRevenue)}</span>},
    {id:"totalViews",label:"累计播放",width:140,align:"right",render:row=><span title="已入库的最新累计播放，不受当前日期区间或授权状态影响">{compact(row.totalViews)}</span>},
    {id:"followers",label:"粉丝",width:130,align:"right",render:row=>compact(row.followers)},
    {id:"source",label:"来源",width:150,align:"right",render:row=><button onClick={()=>toggle(row.id)} className="text-zinc-500 hover:underline">{expanded.has(row.id)?"收起收益来源":"查看收益来源"}</button>},
  ];
  return <div className="space-y-4">
    <div className="flex flex-wrap items-end justify-between gap-3"><div><h2 className="text-lg font-semibold">账号收益</h2><p className="mt-1 text-sm text-zinc-500">按时间区间查看账号表现，展开账号查看全部收益来源</p></div><DateRangePicker value={range} onChange={onRangeChange} available={available}/></div>
    <div className="grid gap-3 sm:grid-cols-3">{[["筛选账号收益",data?money(data.metrics.revenue):"—","按当前区间汇总"],["筛选账号播放",data?compact(data.metrics.plays):"—","任务带来的内容曝光"],["账号状态",data?data.metrics.offlineAccounts+" 授权失效":"—","授权状态不影响已入库数据查询"]].map(([label,value,description])=><Card key={label} className="p-4"><p className="text-xs text-zinc-500">{label}</p><p className="mt-2 text-xl font-semibold tabular">{value}</p><p className="mt-1.5 text-[11px] text-zinc-400">{description}</p></Card>)}</div>
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b border-zinc-100 p-4 dark:border-zinc-800"><SearchBox value={query} onChange={setQuery} placeholder="搜索账号名称 / ID"/><div className="ml-auto flex flex-wrap gap-2">
        <select aria-label="平台筛选" value={platform} onChange={e=>setPlatform(e.target.value)} className={selectClass}>{["全部平台","抖音","快手","视频号","小红书"].map(v=><option key={v}>{v}</option>)}</select>
        <select aria-label="状态筛选" value={status} onChange={e=>setStatus(e.target.value)} className={selectClass}>{Object.entries({"全部状态":"全部状态",unknown:"未知",online:"在线",offline:"掉线",limited:"限流",paused:"暂停",error:"上传异常"}).map(([v,label])=><option key={v} value={v}>{label}</option>)}</select>
        <select aria-label="排序方式" value={sort} onChange={e=>setSort(e.target.value)} className={selectClass}><option value="revenue">收益从高到低</option><option value="plays">播放从高到低</option><option value="followers">粉丝从高到低</option></select>
      </div></div>
      {error&&<p role="alert" className="p-4 text-xs text-red-600">账号查询失败：{error}</p>}
      {loading?<p role="status" className="p-12 text-center text-sm text-zinc-500">正在查询账号…</p>:data?.accounts.length?<RevenueTable name="账号收益" rows={data.accounts} columns={columns} expanded={expanded} onExpand={toggle} detail={row=><AccountContributions accountId={row.id} accountName={row.name} range={range}/>}/>:!error&&<EmptyList icon={<Filter className="h-5 w-5"/>} title="没有符合条件的账号" description="调整搜索或筛选条件后再试。"/>}
      {data&&data.pagination.total>0&&<div className="flex items-center justify-between border-t border-zinc-100 px-4 py-3 text-xs text-zinc-500 dark:border-zinc-800"><span>共 {data.pagination.total} 个账号，第 {page} / {data.pagination.pageCount} 页</span><div className="flex gap-3"><button disabled={loading||page<=1} onClick={()=>{setPage(page-1);setExpanded(new Set());}} className="disabled:opacity-40">上一页</button><button disabled={loading||page>=data.pagination.pageCount} onClick={()=>{setPage(page+1);setExpanded(new Set());}} className="disabled:opacity-40">下一页</button></div></div>}
    </Card>
    <p className="flex items-center gap-1.5 text-[10px] text-zinc-400"><Coins className="h-3 w-3"/>当前区间：{dateWindowLabel(range)}；按每日增量汇总，归属冲突素材暂不计入。查询缓存一小时，可用顶部“刷新数据”更新。</p>
  </div>;
}
function AccountContributions({accountId,accountName,range}:{accountId:string;accountName:string;range:DateWindow}) {
  const {data,error,loading}=useStarQuery<StarContributionsPayload>({section:"account-contributions",accountId,start:range.start,end:range.end});
  return <section aria-label="区间收益来源" className="min-w-0">
    <div className="mb-5 pr-10"><div className="flex flex-wrap items-center gap-2.5"><h3 className="text-sm font-semibold">{accountName} · 区间收益来源</h3>{data&&<span className="rounded-full bg-zinc-100 px-2 py-0.5 text-[11px] text-zinc-500 dark:bg-zinc-800">{data.contributions.length} 个素材</span>}</div><p className="mt-1.5 text-xs text-zinc-400">{range.start} — {range.end} · 按收益排序</p></div>
    {loading&&<p role="status" className="py-4 text-xs text-zinc-500">正在查询收益来源…</p>}
    {error&&<p role="alert" className="text-xs text-red-600">{error}</p>}
    {data&&!data.contributions.length&&<p className="p-4 text-xs text-zinc-500">{!data.hasRecords ? "所选区间尚无已入库日报；账号授权状态不影响已有数据查询。" : !data.hasRevenueData ? "该区间日报尚未提供收益数据。" : "该区间暂无产生收益的素材"}</p>}
    {data&&data.contributions.length>0&&<div tabIndex={0} role="region" aria-label="全部收益来源列表" className="revenue-scroll max-h-[520px] overflow-y-auto overscroll-contain pr-3">
      {data.contributions.map((item,index)=><div key={item.id} className="flex h-[52px] items-center gap-4 border-b border-zinc-100/80 last:border-0 dark:border-zinc-800/60"><span className="w-5 shrink-0 text-center text-[11px] tabular text-zinc-300 dark:text-zinc-600">{String(index+1).padStart(2,"0")}</span><div className="min-w-0 flex-1"><p title={item.code+" · "+(item.taskName==="—"?item.taskId:item.taskName)} className="truncate text-xs font-medium">{item.code} · {item.taskName==="—"?item.taskId:item.taskName}</p><p title={item.title} className="mt-0.5 truncate text-[10px] text-zinc-400">{item.title}</p></div><span className="shrink-0 tabular text-xs font-semibold">{money(item.revenue)}</span></div>)}
    </div>}
  </section>;
}
