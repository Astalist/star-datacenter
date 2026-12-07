"use client";

import { useEffect, useMemo, useState } from "react";
import {
  ArrowRight, FolderOpen, FolderTree, Layers3, Pencil, Plus, Search, Settings2,
  ShieldCheck, Trash2, UsersRound, X, Play, Pause, Loader2,
} from "lucide-react";
import type { Account, AccountGroup } from "@/lib/demo-data";
import { cn } from "@/lib/cn";
import { Card } from "../ui/card";
import { Button } from "../ui/button";
import { AccountAvatar, AccountStatus, EmptyList } from "./shared";

interface GroupDraft {
  name: string;
  description: string;
  folder: string;
  profileRoot: string;
  filePattern: string;
  recursive: boolean;
}

const emptyDraft: GroupDraft = { name: "", description: "", folder: "", profileRoot: "", filePattern: "*.mp4,*.mov", recursive: false };

export function GroupsView({ groups, accounts, onSaveGroup, onDeleteGroup, onAssign }: {
  groups: AccountGroup[];
  accounts: Account[];
  onSaveGroup: (group: AccountGroup) => Promise<boolean>;
  onDeleteGroup: (id: string) => Promise<boolean>;
  onAssign: (accountIds: string[], groupId: string) => Promise<boolean>;
}) {
  const [liveGroups,setLiveGroups]=useState(groups);
  const [controlBusy,setControlBusy]=useState<string|null>(null);
  const [controlError,setControlError]=useState("");
  useEffect(()=>setLiveGroups(groups),[groups]);
  useEffect(()=>{
    let stopped=false;let timer:ReturnType<typeof setTimeout>;const controller=new AbortController();
    const poll=async()=>{try{const response=await fetch("/api/groups",{cache:"no-store",signal:controller.signal});const result=await response.json();if(!stopped&&result.ok)setLiveGroups(result.groups);}catch{}finally{if(!stopped)timer=setTimeout(poll,3000);}};
    void poll();return()=>{stopped=true;clearTimeout(timer);controller.abort();};
  },[]);
  const control=async(id:string,action:"start"|"pause")=>{
    if(controlBusy)return;setControlBusy(id);setControlError("");
    try{const response=await fetch("/api/groups",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action,groupId:id})});const result=await response.json();if(!response.ok||!result.ok)throw new Error(result.error||"操作失败");setLiveGroups(result.groups);}catch(error){setControlError(error instanceof Error?error.message:"操作失败");}finally{setControlBusy(null);}
  };
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<AccountGroup | "new" | null>(null);
  const [draft, setDraft] = useState<GroupDraft>(emptyDraft);
  const [moveGroupId, setMoveGroupId] = useState<string | null>(null);
  const [moveQuery, setMoveQuery] = useState("");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const grouped = useMemo(() => liveGroups.map((group) => ({ group, accounts: accounts.filter((account) => account.groupId === group.id) })), [accounts, liveGroups]);
  const openNew = () => { setDraft(emptyDraft); setEditing("new"); };
  const openEdit = (group: AccountGroup) => { setDraft({ name: group.name, description: group.description, folder: group.folder, profileRoot: group.profileRoot || "", filePattern: group.filePattern, recursive: group.recursive }); setEditing(group); };
  const submitGroup = async () => {
    if(saving)return;
    if (!draft.name.trim() || !draft.folder.trim() || !draft.profileRoot.trim()) return;
    const source = editing && editing !== "new" ? editing : null;
    setSaving(true);
    const ok=await onSaveGroup({
      id: source?.id ?? `group-${Date.now()}`,
      ...draft,
      name: draft.name.trim(),
      folder: draft.folder.trim(),
      isDefault: source?.isDefault ?? false,
      createdAt: source?.createdAt ?? new Date().toISOString(),
    });
    setSaving(false);
    if(ok)setEditing(null);
  };
  const toggleAccount = (id: string) => setSelectedIds((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id]);
  const closeMove = () => { setMoveGroupId(null); setSelectedIds([]); setMoveQuery(""); };
  const moveGroup = liveGroups.find((group) => group.id === moveGroupId);
  const moveAccounts = accounts.filter((account) => account.groupId === moveGroupId);
  const selectedAccounts = moveAccounts.filter((account) => account.status !== "offline" && selectedIds.includes(account.id));
  const assignSelected = async (groupId: string) => {
    if (saving || !selectedAccounts.length || groupId === moveGroupId) return;
    setSaving(true);
    try {
      if (await onAssign(selectedAccounts.map((account) => account.id), groupId)) closeMove();
    } finally { setSaving(false); }
  };
  const visibleAccounts = moveAccounts.filter((account) => `${account.name} ${account.handle}`.toLowerCase().includes(moveQuery.trim().toLowerCase()));

  return <div className="space-y-4 sm:space-y-5">
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div><h2 className="text-lg font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">账号分组</h2><p className="mt-1 text-sm text-zinc-500">每组独立管理取片目录、登录态和上传程序</p></div>
      <Button size="sm" onClick={openNew}><Plus className="h-3.5 w-3.5" />新建分组</Button>
    </div>
    <div className="rounded-xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-800 dark:bg-zinc-900"><div className="flex flex-wrap items-center gap-2 text-[11px] text-zinc-500"><span className="flex h-7 w-7 items-center justify-center rounded-md bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"><FolderTree className="h-3.5 w-3.5" /></span><span>账号选择分组</span><ArrowRight className="h-3 w-3 text-zinc-300" /><span>按组读取指定文件夹</span><ArrowRight className="h-3 w-3 text-zinc-300" /><span>匹配文件规则后上传</span><span className="ml-auto rounded-full bg-emerald-50 px-2 py-1 text-[10px] text-emerald-700 dark:bg-emerald-950 dark:text-emerald-400">可随时调整</span></div></div>
    {controlError && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-600 dark:bg-red-950">{controlError}</p>}
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      {grouped.map(({ group, accounts: groupAccounts }) => <Card key={group.id} className="overflow-hidden">
        <div className="flex items-start gap-3 border-b border-zinc-100 p-4 dark:border-zinc-800"><span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"><FolderOpen className="h-4 w-4" /></span><div className="min-w-0 flex-1"><div className="flex flex-wrap items-center gap-2"><h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">{group.name}</h3>{group.isDefault && <span className="rounded-full bg-zinc-100 px-2 py-0.5 text-[9px] text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400">默认组</span>}</div><p className="mt-1 text-[11px] text-zinc-500">{group.description || "未填写分组说明"}</p></div>{group.systemType!=="offline" && <button type="button" aria-label={`编辑${group.name}`} onClick={() => openEdit(group)} className="rounded-md p-1.5 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800"><Pencil className="h-3.5 w-3.5" /></button>}{!group.isDefault && group.systemType!=="offline" && <button type="button" aria-label={`删除${group.name}`} onClick={() => onDeleteGroup(group.id)} className="rounded-md p-1.5 text-zinc-400 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950"><Trash2 className="h-3.5 w-3.5" /></button>}</div>
        <div className="p-4">
          <div className="rounded-lg bg-zinc-50 p-3 text-[10px] dark:bg-zinc-800"><div className="flex gap-2"><span className="w-14 shrink-0 text-zinc-400">取片目录</span><code className="min-w-0 break-all text-zinc-700 dark:text-zinc-300">{group.systemType==="offline" ? "禁止上传，等待重新授权" : group.folder}</code></div><div className="mt-2 flex gap-2"><span className="w-14 shrink-0 text-zinc-400">登录态目录</span><code className="min-w-0 break-all text-zinc-700 dark:text-zinc-300">{group.systemType==="offline" ? "失效登录态自动清理" : group.profileRoot || "尚未设置"}</code></div><div className="mt-2 flex gap-2"><span className="w-14 shrink-0 text-zinc-400">文件规则</span><span className="text-zinc-700 dark:text-zinc-300">{group.systemType==="offline" ? "不读取视频" : group.filePattern}</span></div><div className="mt-2 flex gap-2"><span className="w-14 shrink-0 text-zinc-400">扫描方式</span><span className="text-zinc-700 dark:text-zinc-300">{group.systemType==="offline" ? "系统自动管理" : group.recursive ? "包含子目录" : "仅当前目录"}</span></div></div>
          <div className="mt-4 flex items-center justify-between"><div className="flex items-center gap-1.5 text-[11px] font-medium text-zinc-700 dark:text-zinc-300"><UsersRound className="h-3.5 w-3.5 text-zinc-400" />账号 <span className="tabular text-zinc-400">{groupAccounts.length}</span></div><button type="button" onClick={() => { setMoveGroupId(group.id); setMoveQuery(""); setSelectedIds([]); }} className="text-[10px] text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100">调整账号 <ArrowRight className="inline h-3 w-3" /></button></div>
          <div className="mt-2.5 flex flex-wrap gap-1.5">{groupAccounts.slice(0, 8).map((account) => <div key={account.id} className="flex items-center gap-1.5 rounded-full border border-zinc-200 py-0.5 pl-0.5 pr-2 dark:border-zinc-700"><AccountAvatar account={account} size="sm" /><span className="max-w-[110px] truncate text-[10px] text-zinc-600 dark:text-zinc-400">{account.name}</span></div>)}{groupAccounts.length > 8 && <span className="self-center text-[10px] text-zinc-400">+{groupAccounts.length - 8}</span>}{groupAccounts.length === 0 && <span className="text-[10px] text-zinc-400">暂无账号</span>}</div>
          {group.systemType!=="offline" && <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-zinc-100 pt-3 dark:border-zinc-800">
            <div className="min-w-0 flex-1"><span className={cn("inline-flex items-center gap-1.5 text-[10px]",group.uploadState==="running"?"text-emerald-600":group.uploadState==="error"?"text-red-500":"text-zinc-400")}><span className={cn("h-1.5 w-1.5 rounded-full",group.uploadState==="running"?"bg-emerald-500":"bg-current")} />{group.pendingProfiles ? "登录态处理中 · "+group.pendingProfiles+" 个账号" : ({running:"上传中",starting:"启动中",pausing:"暂停中",error:"运行异常",stopped:"已暂停"}[group.uploadState||"stopped"]||"已暂停")}</span>{group.uploadMessage && <p className="mt-1 text-[10px] leading-relaxed text-zinc-400">{group.uploadMessage}</p>}</div>
            <div className="flex shrink-0 gap-2"><Button size="sm" variant="outline" disabled={Boolean(controlBusy)||!groupAccounts.length||!group.profileRoot||Boolean(group.pendingProfiles)||["running","starting","pausing"].includes(group.uploadState||"")} onClick={()=>control(group.id,"start")}>{controlBusy===group.id?<Loader2 className="h-3 w-3 animate-spin"/>:<Play className="h-3 w-3"/>}启动上传</Button><Button size="sm" variant="outline" disabled={Boolean(controlBusy)||!["running","starting"].includes(group.uploadState||"")} onClick={()=>control(group.id,"pause")}><Pause className="h-3 w-3"/>暂停上传</Button></div>
          </div>}
        </div>
      </Card>)}
    </div>

    {editing && <div className="fixed inset-0 z-50 flex items-center justify-center bg-zinc-950/25 p-4 backdrop-blur-[1px]" onMouseDown={(event) => { if (event.target === event.currentTarget) setEditing(null); }}><div role="dialog" aria-modal="true" aria-label={editing === "new" ? "新建账号分组" : "编辑账号分组"} className="w-full max-w-[520px] rounded-xl border border-zinc-200 bg-white shadow-2xl dark:border-zinc-700 dark:bg-zinc-900"><div className="flex items-center justify-between border-b border-zinc-100 px-5 py-4 dark:border-zinc-800"><div><h3 className="text-sm font-semibold">{editing === "new" ? "新建分组" : "编辑分组"}</h3><p className="mt-1 text-[10px] text-zinc-400">设置此组账号读取视频的目录和匹配规则</p></div><button type="button" aria-label="关闭" onClick={() => setEditing(null)} className="rounded p-1.5 text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800"><X className="h-4 w-4" /></button></div><div className="space-y-4 p-5"><label className="block text-[11px] text-zinc-600 dark:text-zinc-400">分组名称<input value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} placeholder="例如：夜间内容专组" className="mt-1.5 h-9 w-full rounded-lg border border-zinc-200 bg-white px-3 text-xs text-zinc-800 outline-none dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200" autoFocus /></label><label className="block text-[11px] text-zinc-600 dark:text-zinc-400">分组说明<input value={draft.description} onChange={(event) => setDraft({ ...draft, description: event.target.value })} placeholder="说明这个组适用的场景" className="mt-1.5 h-9 w-full rounded-lg border border-zinc-200 bg-white px-3 text-xs text-zinc-800 outline-none dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200" /></label><label className="block text-[11px] text-zinc-600 dark:text-zinc-400">取片目录<input value={draft.folder} onChange={(event) => setDraft({ ...draft, folder: event.target.value })} placeholder="D:\StarDataCenter\groups\night" className="mt-1.5 h-9 w-full rounded-lg border border-zinc-200 bg-white px-3 text-xs text-zinc-800 outline-none dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200" /></label><label className="block text-[11px] text-zinc-600 dark:text-zinc-400">登录态目录<input value={draft.profileRoot} onChange={(event) => setDraft({ ...draft, profileRoot: event.target.value })} placeholder="D:/StarDataCenter/profiles/分组名称" className="mt-1.5 h-9 w-full rounded-lg border border-zinc-200 bg-white px-3 text-xs text-zinc-800 outline-none dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200" /><p className="mt-1 text-[10px] text-zinc-400">调组会将账号登录态迁移到这里；修改前请先暂停上传。</p></label><label className="block text-[11px] text-zinc-600 dark:text-zinc-400">文件匹配规则<input value={draft.filePattern} onChange={(event) => setDraft({ ...draft, filePattern: event.target.value })} className="mt-1.5 h-9 w-full rounded-lg border border-zinc-200 bg-white px-3 text-xs text-zinc-800 outline-none dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200" /></label><label className="flex items-center gap-2 text-[11px] text-zinc-600 dark:text-zinc-400"><input type="checkbox" checked={draft.recursive} onChange={(event) => setDraft({ ...draft, recursive: event.target.checked })} />扫描子目录</label></div><div className="flex justify-end gap-2 border-t border-zinc-100 p-4 dark:border-zinc-800"><Button variant="outline" size="sm" onClick={() => setEditing(null)}>取消</Button><Button size="sm" onClick={submitGroup} disabled={saving || !draft.name.trim() || !draft.folder.trim() || !draft.profileRoot.trim()}>保存分组</Button></div></div></div>}

    {moveGroup && <div className="fixed inset-0 z-50 flex items-center justify-center bg-zinc-950/25 p-4 backdrop-blur-[1px]" onMouseDown={(event) => { if (event.target === event.currentTarget) closeMove(); }}><div role="dialog" aria-modal="true" aria-label="调整账号分组" className="w-full max-w-[600px] rounded-xl border border-zinc-200 bg-white shadow-2xl dark:border-zinc-700 dark:bg-zinc-900"><div className="flex items-center justify-between border-b border-zinc-100 p-4 dark:border-zinc-800"><div><h3 className="text-sm font-semibold">{moveGroup.name} · 调整账号</h3><p className="mt-1 text-[10px] text-zinc-400">仅显示本组账号；暂停后可移入其他分组，登录态随账号一起迁移</p></div><button type="button" aria-label="关闭" onClick={() => closeMove()} className="rounded p-1.5 text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800"><X className="h-4 w-4" /></button></div><div className="p-4"><label className="relative block"><Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-zinc-400" /><input value={moveQuery} onChange={(event) => setMoveQuery(event.target.value)} placeholder="搜索本组账号" className="h-8 w-full rounded-lg border border-zinc-200 bg-white pl-8 pr-2 text-xs outline-none dark:border-zinc-700 dark:bg-zinc-800" /></label><div className="mt-3 max-h-[310px] overflow-y-auto rounded-lg border border-zinc-100 dark:border-zinc-800">{visibleAccounts.map((account) => <label key={account.id} className="flex cursor-pointer items-center gap-2.5 border-b border-zinc-100 px-3 py-2.5 last:border-0 hover:bg-zinc-50 dark:border-zinc-800 dark:hover:bg-zinc-800/50"><input type="checkbox" disabled={account.status==="offline"} checked={selectedIds.includes(account.id)} onChange={() => toggleAccount(account.id)} /><AccountAvatar account={account} size="sm" /><div className="min-w-0 flex-1"><p className="truncate text-[11px] font-medium">{account.name}</p><p className="text-[9px] text-zinc-400">{moveGroup.name}</p></div><AccountStatus status={account.status} /></label>)}{visibleAccounts.length === 0 && <EmptyList icon={<UsersRound className="h-5 w-5" />} title={moveQuery.trim() ? "本组没有匹配的账号" : "本组暂无账号"} description={moveQuery.trim() ? "请调整搜索条件。" : "可在其他分组中选择账号移入这里。"} />}</div><div className="mt-4 flex flex-wrap items-center justify-between gap-2"><span className="text-[10px] text-zinc-400">已选择 {selectedAccounts.length} 个账号</span><div className="flex flex-wrap justify-end gap-2">{liveGroups.filter(group=>group.systemType!=="offline" && group.id!==moveGroupId).map((group) => <Button key={group.id} size="sm" variant="outline" disabled={saving || !selectedAccounts.length} onClick={() => assignSelected(group.id)}>移入 {group.name}</Button>)}</div></div></div></div></div>}
  </div>;
}
