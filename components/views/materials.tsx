"use client";
import { useEffect, useState } from "react";
import { Film, Sparkles } from "lucide-react";
import { dateWindowLabel, type Account, type DateWindow } from "@/lib/demo-data";
import { toMaterial, type StarMaterialResult, type StarMaterialsPayload } from "@/lib/star-api";
import { useStarQuery } from "@/lib/use-star-query";
import { Card } from "../ui/card";
import { AccountAvatar, AccountStatus, EmptyList, MaterialArt, SearchBox } from "./shared";
import { compact, money } from "../format";
import { DateRangePicker } from "../date-range-picker";
import { RevenueTable, type RevenueColumn } from "../revenue-table";

const selectClass = "h-8 rounded-lg border border-zinc-200 bg-white px-2 text-xs text-zinc-600 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-300";
export function MaterialsView({range,onRangeChange,accounts,available}:{range:DateWindow;onRangeChange:(range:DateWindow)=>void;accounts:Account[];available?:{start:string;end:string}|null}) {
  const [query,setQuery]=useState(""),[type,setType]=useState("全部类型"),[sort,setSort]=useState("revenue");
  const [expanded,setExpanded]=useState<Set<string>>(()=>new Set()),[page,setPage]=useState(1);
  const {data,error,loading}=useStarQuery<StarMaterialsPayload>({section:"materials",start:range.start,end:range.end,q:query,type,sort,page,pageSize:25},query?280:0);
  useEffect(()=>{setPage(1);setExpanded(new Set());},[query,type,sort,range.start,range.end]);
  const toggle=(id:string)=>setExpanded(current=>{const next=new Set(current);if(next.has(id))next.delete(id);else next.add(id);return next;});
  const columns:RevenueColumn<StarMaterialResult>[]=[
    {id:"material",label:"素材",width:360,render:row=><button onClick={()=>toggle(row.id)} className="flex w-full items-center gap-2 text-left"><MaterialArt material={toMaterial(row)} size="sm"/><span className="min-w-0"><span title={row.title} className="line-clamp-2 leading-relaxed">{row.title}</span><span className="mt-1 block text-[10px] text-zinc-400">{row.code} · {row.duration}</span></span></button>},
    {id:"task",label:"所属任务",width:280,render:row=><span><span title={row.taskName} className="line-clamp-2 leading-relaxed">{row.taskName}</span><span className="block text-[10px] text-zinc-400">{row.taskId}</span></span>},
    {id:"type",label:"类型",width:100,render:row=>row.type??"—"},
    {id:"revenue",label:"区间收益",width:140,align:"right",render:row=><strong className="tabular">{money(row.periodRevenue)}</strong>},
    {id:"plays",label:"播放量",width:130,align:"right",render:row=>compact(row.periodPlays)},
    {id:"uploads",label:"上传 / 成功率",width:150,align:"right",render:row=>(row.uploads??"—")+" / "+(row.successRate===null?"—":row.successRate+"%")},
    {id:"accounts",label:"账号",width:150,align:"right",render:row=><button onClick={()=>toggle(row.id)} className="text-zinc-500 hover:underline">{row.accountIds.length} 个账号</button>},
  ];
  return <div className="space-y-4">
    <div className="flex flex-wrap items-end justify-between gap-3"><div><h2 className="text-lg font-semibold">素材收益</h2><p className="mt-1 text-sm text-zinc-500">按时间区间查看素材表现、所属任务与投放账号</p></div><DateRangePicker value={range} onChange={onRangeChange} available={available}/></div>
    <div className="grid gap-3 sm:grid-cols-3">{[["筛选素材收益",data?money(data.metrics.revenue):"—",dateWindowLabel(range)],["筛选素材播放",data?compact(data.metrics.plays):"—","全部投放账号合计"],["关联投放账号",data?String(data.metrics.linkedAccounts):"—","当前页素材关联账号"]].map(([label,value,description])=><Card key={label} className="p-4"><p className="text-xs text-zinc-500">{label}</p><p className="mt-2 text-xl font-semibold tabular">{value}</p><p className="mt-1.5 text-[11px] text-zinc-400">{description}</p></Card>)}</div>
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b border-zinc-100 p-4 dark:border-zinc-800"><SearchBox value={query} onChange={setQuery} placeholder="搜索素材、编号或任务"/><div className="ml-auto flex gap-2">
        <select aria-label="素材类型筛选" value={type} onChange={e=>setType(e.target.value)} className={selectClass}>{["全部类型","短视频","图文","直播切片"].map(v=><option key={v}>{v}</option>)}</select>
        <select aria-label="素材排序" value={sort} onChange={e=>setSort(e.target.value)} className={selectClass}><option value="revenue">收益从高到低</option><option value="plays">播放从高到低</option><option disabled>上传次数（数据未提供）</option></select>
      </div></div>
      {error&&<p role="alert" className="p-4 text-xs text-red-600">素材查询失败：{error}</p>}
      {loading?<p role="status" className="p-12 text-center text-sm text-zinc-500">正在查询素材…</p>:data?.materials.length?<RevenueTable name="素材收益" rows={data.materials} columns={columns} expanded={expanded} onExpand={toggle} detail={row=><MaterialLinks item={row} accounts={accounts}/>}/>:!error&&<EmptyList icon={<Film className="h-5 w-5"/>} title="没有符合条件的素材" description="调整搜索或筛选条件后再试。"/>}
      {data&&data.pagination.total>0&&<div className="flex items-center justify-between border-t border-zinc-100 px-4 py-3 text-xs text-zinc-500 dark:border-zinc-800"><span>共 {data.pagination.total} 个素材，第 {page} / {data.pagination.pageCount} 页</span><div className="flex gap-3"><button disabled={loading||page<=1} onClick={()=>{setPage(page-1);setExpanded(new Set());}} className="disabled:opacity-40">上一页</button><button disabled={loading||page>=data.pagination.pageCount} onClick={()=>{setPage(page+1);setExpanded(new Set());}} className="disabled:opacity-40">下一页</button></div></div>}
    </Card>
    <p className="flex items-center gap-1.5 text-[10px] text-zinc-400"><Sparkles className="h-3 w-3"/>当前区间：{dateWindowLabel(range)}；查询缓存一小时，可用顶部“刷新数据”更新。</p>
  </div>;
}
function MaterialLinks({item,accounts}:{item:StarMaterialResult;accounts:Account[]}) {
  return <section aria-label="素材归属" className="min-w-0">
    <div className="mb-5 pr-10"><div className="flex items-center gap-2.5"><h3 className="text-sm font-semibold">关联投放账号</h3><span className="rounded-full bg-zinc-100 px-2 py-0.5 text-[11px] text-zinc-500 dark:bg-zinc-800">{item.accountIds.length} 个账号</span></div><p title={item.title} className="mt-2 line-clamp-2 text-xs leading-relaxed text-zinc-600 dark:text-zinc-300">{item.title}</p><p className="mt-1.5 text-[11px] text-zinc-400">任务 {item.taskName} · 发布 {item.createdAt?.slice(0,10)??"—"}</p></div>
    {!item.accountIds.length&&<p className="p-3 text-xs text-zinc-500">暂无账号关联信息</p>}
    <div role="region" aria-label="全部投放账号列表" tabIndex={0} className="revenue-scroll max-h-[520px] overflow-y-auto overscroll-contain pr-3">
      {item.accountIds.map(id=>{const account=accounts.find(row=>row.id===id);return <div key={id} className="flex h-[52px] items-center gap-3 border-b border-zinc-100/80 last:border-0 dark:border-zinc-800/60">{account&&<AccountAvatar account={account} size="sm"/>}<span className="min-w-0 flex-1"><span className="block text-xs">{account?.name??"账号 "+id}</span><span className="block text-[10px] text-zinc-400">{id}</span></span><AccountStatus status={account?.status??"unknown"}/></div>;})}
    </div>
  </section>;
}
