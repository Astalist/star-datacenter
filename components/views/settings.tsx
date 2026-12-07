"use client";

import { useEffect, useRef, useState } from "react";
import {
  Archive, Check, ChevronRight, Database, Download, FolderOpen, RotateCcw,
  Save, SlidersHorizontal, Upload, UploadCloud,
} from "lucide-react";
import {
  initialSettings,
  type AccountGroup,
  type AppSettings,
  type DatasetSnapshot,
} from "@/lib/demo-data";
import { cn } from "@/lib/cn";
import { Card } from "../ui/card";
import { Button } from "../ui/button";

function Field({ label, hint, children }: { label: string; hint: string; children: React.ReactNode }) {
  return <label className="block"><span className="text-[11px] font-medium text-zinc-700 dark:text-zinc-300">{label}</span><span className="mt-1 block text-[10px] leading-4 text-zinc-400">{hint}</span><div className="mt-2">{children}</div></label>;
}

function TextInput({ value, onChange, type = "text" }: { value: string | number; onChange: (value: string) => void; type?: string }) {
  return <input type={type} value={value} onChange={(event) => onChange(event.target.value)} className="h-9 w-full rounded-lg border border-zinc-200 bg-white px-3 text-xs text-zinc-800 outline-none transition focus:border-zinc-300 focus:ring-2 focus:ring-zinc-900/10 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200" />;
}

function Toggle({ enabled, onChange, label, description }: { enabled: boolean; onChange: (value: boolean) => void; label: string; description: string }) {
  return <div className="flex items-center gap-4 py-3.5"><div className="min-w-0 flex-1"><p className="text-xs font-medium text-zinc-800 dark:text-zinc-200">{label}</p><p className="mt-1 text-[10px] leading-4 text-zinc-400">{description}</p></div><button type="button" role="switch" aria-checked={enabled} aria-label={label} onClick={() => onChange(!enabled)} className={cn("relative h-5 w-9 shrink-0 rounded-full transition-colors", enabled ? "bg-zinc-900 dark:bg-zinc-100" : "bg-zinc-200 dark:bg-zinc-700")}><span className={cn("absolute top-0.5 h-4 w-4 rounded-full shadow-sm transition-transform", enabled ? "left-[18px] bg-white dark:bg-zinc-900" : "left-0.5 bg-white")} /></button></div>;
}

type Tab = "sources" | "execution" | "login" | "data";

export function SettingsView({ settings, groups, imported, onSave, onNotify, onImport, onExport, onResetData, initialTab = "sources" }: {
  initialTab?: Tab;
  settings: AppSettings;
  groups: AccountGroup[];
  imported: boolean;
  onSave: (settings: AppSettings) => void;
  onNotify: (message: string, tone?: "success" | "error" | "info") => void;
  onImport: (snapshot: DatasetSnapshot) => void;
  onExport: () => DatasetSnapshot;
  onResetData: () => void;
}) {
  const [form, setForm] = useState(settings);
  useEffect(() => { setForm(settings); }, [settings]);
  const [tab, setTab] = useState<Tab>(initialTab);
  const fileInput = useRef<HTMLInputElement>(null);
  const update = <K extends keyof AppSettings>(key: K, value: AppSettings[K]) => setForm((current) => ({ ...current, [key]: value }));
  const reset = () => { setForm(initialSettings); onNotify("已恢复默认值，点击保存后生效", "info"); };
  const exportFile = () => {
    const data = onExport();
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `新星图中台数据-${data.exportedAt.slice(0, 10)}.json`;
    link.click();
    URL.revokeObjectURL(url);
    onNotify("本地数据文件已导出");
  };
  const importFile = async (file: File | undefined) => {
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text()) as DatasetSnapshot;
      const valid = parsed.version === 1 && Array.isArray(parsed.accounts) && Array.isArray(parsed.groups) && Array.isArray(parsed.revenueRecords) && Array.isArray(parsed.materials) && Array.isArray(parsed.tasks);
      if (!valid) throw new Error("数据格式不完整");
      onImport({ ...parsed, accounts: parsed.accounts.map((account) => ({ ...account, groupId: account.groupId || "group-default" })) });
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "数据文件读取失败", "error");
    } finally {
      if (fileInput.current) fileInput.current.value = "";
    }
  };
  return <div className="space-y-4 sm:space-y-5">
    <div className="flex flex-wrap items-end justify-between gap-3"><div><h2 className="text-lg font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">其他设置</h2><p className="mt-1 text-sm text-zinc-500">统一维护分组取片目录、上传规则，并导出当前数据库视图</p></div><span className={cn("inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[10px]", imported ? "border-sky-200 bg-sky-50 text-sky-700 dark:border-sky-900 dark:bg-sky-950 dark:text-sky-400" : "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-400")}><Check className="h-3 w-3" />{imported ? "MySQL 已连接" : "未连接"}</span></div>
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[210px_minmax(0,1fr)]">
      <Card className="h-fit overflow-hidden p-2"><nav className="space-y-0.5">{[{ key: "sources" as const, label: "分组取片目录", icon: FolderOpen }, { key: "execution" as const, label: "上传与文件", icon: SlidersHorizontal }, { key: "login" as const, label: "账号登录态", icon: FolderOpen }, { key: "data" as const, label: "数据导入与导出", icon: Database }].map((item) => <button type="button" key={item.key} onClick={() => setTab(item.key)} className={cn("flex w-full items-center gap-2 rounded-lg px-3 py-2.5 text-left text-xs transition-colors", tab === item.key ? "bg-zinc-100 font-medium text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100" : "text-zinc-500 hover:bg-zinc-50 dark:text-zinc-400 dark:hover:bg-zinc-800/60")}><item.icon className="h-4 w-4" />{item.label}<ChevronRight className="ml-auto h-3 w-3 opacity-50" /></button>)}</nav><div className="mx-2 mt-3 border-t border-zinc-100 pt-3 dark:border-zinc-800"><p className="px-2 text-[10px] leading-5 text-zinc-400">分组目录在账号分组页编辑；这里集中查看规则。</p></div></Card>
      <div className="space-y-4">
        {tab === "sources" && <><Card className="p-5"><div className="flex items-start gap-3"><span className="rounded-lg bg-zinc-100 p-2 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"><FolderOpen className="h-4 w-4" /></span><div><h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">目录规划</h3><p className="mt-1 text-xs text-zinc-500">每组绑定取片目录和登录态目录；暂停后调组，登录态随账号迁移</p></div></div><div className="mt-5 space-y-3">{groups.map((group) => <div key={group.id} className="rounded-lg border border-zinc-200 p-3 dark:border-zinc-700"><div className="flex items-center justify-between gap-2"><p className="text-[11px] font-medium text-zinc-800 dark:text-zinc-200">{group.name}</p><span className="text-[10px] text-zinc-400">{group.filePattern}</span></div><code className="mt-2 block break-all text-[10px] text-zinc-500">{group.systemType === "offline" ? "掉线账号禁止上传" : "取片："+group.folder}</code>{group.systemType!=="offline" && <code className="mt-1 block break-all text-[10px] text-zinc-500">登录态：{group.profileRoot||"尚未设置"}</code>}</div>)}</div></Card><Card className="p-5"><Field label="结果下载目录" hint="平台导出文件、上传回执和同步结果保存到这里"><TextInput value={form.downloadDir} onChange={(value) => update("downloadDir", value)} /></Field></Card><Card className="p-5"><Toggle enabled={form.keepLocalFiles} onChange={(value) => update("keepLocalFiles", value)} label="保留本地源文件" description="上传完成后保留待上传目录中的原视频，方便复查或再次分发。" /></Card></>}
        {tab === "login" && <Card className="p-5"><div><h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">账号登录态</h3><p className="mt-1 text-xs text-zinc-500">新扫码和重新扫码先进入默认账号组；其他分组的登录态目录在账号分组页设置</p></div><div className="mt-5 space-y-5"><Field label="默认组登录态目录" hint="新扫码和重新授权成功的账号保存在这里，与默认账号组的登录态目录同步。"><TextInput value={form.loginProfileRoot} onChange={value => update("loginProfileRoot", value)} /></Field><Field label="扫码服务地址" hint="服务在本机时使用 http://127.0.0.1:18765；在其他机器时填写该机器的服务地址。"><TextInput value={form.scanServiceUrl} onChange={value => update("scanServiceUrl", value)} /></Field><p className="text-[10px] leading-5 text-zinc-400">修改目录前先暂停默认组。保存后会迁移默认组的已有登录态；其他分组仍使用各自目录。掉线时只清理失效登录态，保留账号资料和收益历史。</p></div></Card>}
        {tab === "execution" && <><Card className="p-5"><div className="flex items-start gap-3"><span className="rounded-lg bg-zinc-100 p-2 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"><UploadCloud className="h-4 w-4" /></span><div><h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">上传执行</h3><p className="mt-1 text-xs text-zinc-500">各组账号按同一套并发、超时和重试规则执行</p></div></div><div className="mt-5 grid gap-5 sm:grid-cols-2"><Field label="并发上传数" hint="同时处理的账号任务数量"><TextInput type="number" value={form.concurrency} onChange={(value) => update("concurrency", Number(value))} /></Field><Field label="单次超时（秒）" hint="超过后记为本次上传失败"><TextInput type="number" value={form.uploadTimeout} onChange={(value) => update("uploadTimeout", Number(value))} /></Field><Field label="最大重试次数" hint="单个任务失败后的尝试上限"><TextInput type="number" value={form.retryLimit} onChange={(value) => update("retryLimit", Number(value))} /></Field><Field label="重试间隔（分钟）" hint="两次上传尝试之间的等待时间"><TextInput type="number" value={form.retryInterval} onChange={(value) => update("retryInterval", Number(value))} /></Field></div></Card><Card className="px-5"><Toggle enabled={form.autoRetry} onChange={(value) => update("autoRetry", value)} label="自动重试失败任务" description="账号仍在线时，按设定的次数与间隔自动重试。" /></Card><Card className="p-5"><Toggle enabled={form.sendCallback} onChange={(value) => update("sendCallback", value)} label="任务完成后发送回调" description="外部系统可按回调同步上传或收益结果。" /><div className="mt-3"><Field label="回调地址" hint="后续接入时使用的通知地址"><TextInput value={form.callbackUrl} onChange={(value) => update("callbackUrl", value)} /></Field></div></Card></>}
        {tab === "data" && <><Card className="p-5"><div className="flex items-start gap-3"><span className="rounded-lg bg-sky-50 p-2 text-sky-600 dark:bg-sky-950 dark:text-sky-400"><Database className="h-4 w-4" /></span><div><h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">MySQL 数据视图</h3><p className="mt-1 text-xs leading-5 text-zinc-500">当前账号、素材和收益直接从本地 MySQL 读取。这里可以导出当前视图；导入文件不会覆盖数据库。</p></div></div><input ref={fileInput} type="file" accept="application/json,.json" className="hidden" onChange={(event) => importFile(event.target.files?.[0])} /><div className="mt-5 flex flex-wrap gap-2"><Button variant="outline" size="sm" onClick={exportFile}><Download className="h-3.5 w-3.5" />导出当前视图</Button><Button variant="ghost" size="sm" onClick={onResetData}><RotateCcw className="h-3.5 w-3.5" />重新读取数据库</Button></div></Card><Card className="p-5"><div className="flex items-start gap-3"><span className="rounded-lg bg-zinc-100 p-2 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"><Archive className="h-4 w-4" /></span><div><h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">数据格式</h3><p className="mt-1 text-xs text-zinc-500">版本 1 JSON 支持以下字段</p></div></div><div className="mt-4 rounded-lg bg-zinc-50 p-3 text-[10px] leading-6 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300"><code>version</code> · <code>accounts</code> · <code>groups</code> · <code>revenueRecords</code> · <code>materials</code> · <code>tasks</code><br />收益记录每条包含 <code>accountId</code>、<code>date</code>、<code>revenue</code>、<code>plays</code>。</div></Card></>}
        {tab !== "data" && <div className="sticky bottom-3 flex justify-end gap-2 rounded-xl border border-zinc-200 bg-white/95 p-3 shadow-lg backdrop-blur dark:border-zinc-700 dark:bg-zinc-900/95"><Button variant="ghost" size="sm" onClick={reset}><RotateCcw className="h-3 w-3" />恢复默认</Button><Button size="sm" onClick={() => onSave(form)}><Save className="h-3 w-3" />保存设置</Button></div>}
      </div>
    </div>
  </div>;
}
