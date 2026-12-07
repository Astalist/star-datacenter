"use client";

import { useEffect, useRef, useState } from "react";
import { CirclePlay, FolderTree, KeyRound, WalletCards, WifiOff } from "lucide-react";
import {
  dateWindowLabel,
  initialGroups,
  initialSettings,
  makeDateWindow,
  type Account,
  type AccountGroup,
  type AppSettings,
  type AuditLog,
  type DatasetSnapshot,
  type DateWindow,
  type Material,
  type RevenueRecord,
  type Task,
} from "@/lib/demo-data";
import { useToast } from "@/components/ui/toast";
import { StarShell, type PageKey } from "./star-shell";
import { Sheet, AccountAvatar, AccountStatus } from "./views/shared";
import { OverviewView } from "./views/overview";
import { AccountsView } from "./views/accounts";
import { MaterialsView } from "./views/materials";
import { DramasView } from "./views/dramas";
import { UploadAuditView } from "./views/upload-audit";
import { ManagementView } from "./views/management";
import { GroupsView } from "./views/groups";
import { SettingsView } from "./views/settings";
import { AccountEnrollment } from "./account-enrollment";
import { money, compact, shortDate } from "./format";
import { Button } from "./ui/button";
import { adaptStarDirectory, type StarDirectoryPayloadLocal } from "@/lib/database-adapter";
import { useStarQuery } from "@/lib/use-star-query";
import { clearStarCache, fetchStarApi, refreshStarCache, type StarAccountDetailPayload } from "@/lib/star-api";

interface StoredDataset {
  accounts: Account[];
  groups: AccountGroup[];
  revenueRecords: RevenueRecord[];
  materials: Material[];
  tasks: Task[];
}

function initialDataset(): StoredDataset {
  return {
    accounts: [],
    groups: initialGroups.filter((group) => group.isDefault),
    revenueRecords: [],
    materials: [],
    tasks: [],
  };
}

export function StarDashboard() {
  const { push } = useToast();
  const [page, setPage] = useState<PageKey>("overview");
  const [overviewDays, setOverviewDays] = useState(14);
  const [accountRange, setAccountRange] = useState<DateWindow>(() => makeDateWindow("14d"));
  const [materialRange, setMaterialRange] = useState<DateWindow>(() => makeDateWindow("14d"));
  const [dramaRange, setDramaRange] = useState<DateWindow>(() => makeDateWindow("30d"));
  const [auditRange, setAuditRange] = useState<DateWindow>(() => makeDateWindow("14d"));
  const [dataset, setDataset] = useState<StoredDataset>(initialDataset);
  const [settings, setSettings] = useState<AppSettings>(initialSettings);
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [selected, setSelected] = useState<Account | null>(null);
  const [scanJob, setScanJob] = useState<{ id: string; accountId: string; enrollment?: boolean } | null>(null);
  const [scanVisible, setScanVisible] = useState(false);
  const [newAccount, setNewAccount] = useState<{ accountId: string } | null>(null);
  const [settingsTab, setSettingsTab] = useState<"sources" | "login">("sources");
  const [refreshing, setRefreshing] = useState(false);
  const refreshingRef = useRef(false);
  const [lastRefreshAt, setLastRefreshAt] = useState(() => Date.now());
  const [hydrated, setHydrated] = useState(false);
  const [imported, setImported] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [databaseInfo, setDatabaseInfo] = useState<StarDirectoryPayloadLocal["counts"] | null>(null);
  const [availableWindow, setAvailableWindow] = useState<{ start: string; end: string } | null>(null);
  const [dramaAvailableWindow, setDramaAvailableWindow] = useState<{ start: string; end: string } | null>(null);

  const loadDatabase = async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const payload = await fetchStarApi({ section: "directory" }) as StarDirectoryPayloadLocal;
      const adapted = adaptStarDirectory(payload);
      setDataset(adapted);
      setDatabaseInfo(payload.counts ?? null);
      setAvailableWindow(payload.windowBounds);
      const dramaBounds = payload.dramaWindowBounds ?? payload.windowBounds;
      setDramaAvailableWindow(dramaBounds);
      setLastRefreshAt(Number.isFinite(Date.parse(payload.generatedAt)) ? Date.parse(payload.generatedAt) : Date.now());
      {
        const alignRange = (current: DateWindow, bounds: { start: string; end: string }): DateWindow => {
          if (current.preset === "custom" && current.end <= bounds.end && current.start >= bounds.start) return current;
          const end = bounds.end;
          const first = new Date(`${end}T00:00:00Z`);
          const offset = current.preset === "today" ? 0 : current.preset === "7d" ? 6 : current.preset === "14d" ? 13 : 29;
          first.setUTCDate(first.getUTCDate() - offset);
          const start = [bounds.start, first.toISOString().slice(0, 10)].sort().at(-1)!;
          return { preset: current.preset, start, end };
        };
        if (payload.windowBounds) {
          setAccountRange(current => alignRange(current, payload.windowBounds!));
          setMaterialRange(current => alignRange(current, payload.windowBounds!));
        }
        if (dramaBounds) setDramaRange(current => alignRange(current, dramaBounds));
      }
      setLogs([]);
      setSelected(null);
      setImported(true);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : "无法读取本地数据库");
      setDatabaseInfo(null);
      setAvailableWindow(null);
      setDramaAvailableWindow(null);
      setImported(false);
      setDataset({ accounts: [], groups: initialGroups, revenueRecords: [], materials: [], tasks: [] });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let stopped = false;
    void fetch("/api/settings", { cache: "no-store" }).then(async response => {
      const payload = await response.json();
      if (!response.ok || !payload.ok) throw new Error(payload.error || "设置读取失败");
      if (!stopped) setSettings(payload.settings);
    }).catch(() => { if (!stopped) push("后端设置读取失败，请刷新后重试", "error"); })
      .finally(() => { if (!stopped) setHydrated(true); });
    return () => { stopped = true; };
  }, [push]);

  useEffect(() => {
    void loadDatabase();
    if (new URLSearchParams(window.location.search).get("view") === "dramas") setPage("dramas");
  }, []);

  // Login health is live state; it must not wait for the hourly revenue cache.
  useEffect(() => {
    if (!imported) return;
    let stopped = false, busy = false, version = "";
    const controller = new AbortController();
    const poll = async () => {
      if (busy || document.hidden) return;
      busy = true;
      try {
        const response = await fetch(`/api/accounts/status-events?since=${encodeURIComponent(version)}`, { cache: "no-store", signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]) });
        if (!response.ok) return;
        const payload = await response.json();
        if (stopped || !payload.ok) return;
        version = payload.version;
        if (!payload.changed || !Array.isArray(payload.accounts)) return;
        const updates = new Map<string, { status: Account["status"]; groupId: string; lastError: string | null; lastSync: string | null }>(payload.accounts.map((row: { id: string }) => [row.id, row]));
        const apply = (account: Account): Account => {
          const current = updates.get(account.id);
          return current ? { ...account, ...current, lastError: current.lastError || undefined } : account;
        };
        setDataset(current => ({ ...current, accounts: current.accounts.map(apply) }));
        setSelected(current => current ? apply(current) : null);
        if (payload.cacheChanged) clearStarCache(["directory", "overview", "accounts"]);
      } catch { /* Keep the last known status and retry when connectivity returns. */ }
      finally { busy = false; }
    };
    void poll();
    const timer = window.setInterval(() => { void poll(); }, 10000);
    window.addEventListener("focus", poll);
    document.addEventListener("visibilitychange", poll);
    return () => { stopped = true; controller.abort(); window.clearInterval(timer); window.removeEventListener("focus", poll); document.removeEventListener("visibilitychange", poll); };
  }, [imported]);

  const { accounts, groups, materials, revenueRecords, tasks } = dataset;
  const addLog = (action: string, target: string, tone: AuditLog["tone"] = "success") => {
    setLogs((current) => [{ id: `local-${Date.now()}-${Math.random()}`, action, target, time: new Date().toISOString(), tone }, ...current]);
  };
  const patchAccounts = (fn: (account: Account) => Account) => {
    setDataset((current) => ({ ...current, accounts: current.accounts.map(fn) }));
  };
  const openAccount = (account: Account) => setSelected(accounts.find((row) => row.id === account.id) ?? account);

  const reconnect = (id: string) => {
    const account = accounts.find((item) => item.id === id);
    if (!account) return;
    setSelected(null);
    setNewAccount({ accountId: id });
  };
  const changeGroup = async (body: { action: string; groupId?: string; accountIds?: string[]; group?: AccountGroup }) => {
    try {
      const response=await fetch('/api/groups',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(20000)});
      const payload=await response.json();
      if(!response.ok || !payload.ok)throw new Error(payload.error || '分组保存失败');
      if(['save','assign','delete'].includes(body.action))clearStarCache(['directory']);
      setDataset(current=>({...current,groups:payload.groups as AccountGroup[],accounts:current.accounts.map(account=>
        body.action==='assign'&&body.accountIds?.includes(account.id)?{...account,groupId:body.groupId!}:
        body.action==='delete'&&account.groupId===body.groupId?{...account,groupId:account.status==='offline'?'group-offline':'group-default'}:account)}));
      return true;
    }catch(error){push(error instanceof Error ? error.message : '分组保存失败','error');return false;}
  };
  const assignAccount = async (accountIds: string[], groupId: string) => {
    const ok=await changeGroup({action:'assign',accountIds,groupId});
    if(ok)push('账号归组已保存；掉线账号仍禁止上传，授权恢复后使用所选目录');
    return ok;
  };
  const saveGroup = async (group: AccountGroup) => {
    const ok=await changeGroup({action:'save',group});
    if(ok)push(group.name+' 已保存到数据库');
    return ok;
  };
  const deleteGroup = async (groupId: string) => {
    const ok=await changeGroup({action:'delete',groupId});
    if(ok)push('分组已删除，原账号回到默认组；掉线账号继续隔离');
    return ok;
  };
  const refresh = async () => {
    if (refreshingRef.current) return;
    refreshingRef.current = true;
    setRefreshing(true);
    try {
      await refreshStarCache();
      await loadDatabase();
      addLog("刷新数据库", dataset.accounts.length ? `${dataset.accounts.length} 个账号` : "读取最新数据");
      push("已清除缓存，正在读取最新数据");
    } catch (error) { push(error instanceof Error ? error.message : "刷新失败", "error"); }
    finally { refreshingRef.current = false; setRefreshing(false); }
  };
  useEffect(() => {
    const timer = window.setTimeout(() => { void refresh(); }, Math.max(1000, lastRefreshAt + 60 * 60 * 1000 - Date.now()));
    return () => window.clearTimeout(timer);
  }, [lastRefreshAt]);
  const saveSettings = async (next: AppSettings) => {
    try {
      const response = await fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(next), signal: AbortSignal.timeout(15000) });
      const payload = await response.json();
      if (!response.ok || !payload.ok) throw new Error(payload.error || "设置保存失败");
      setSettings(payload.settings);
      addLog("更新运行设置", "登录态目录与运行参数");
      push("设置已保存到数据库，后续扫码任务使用新配置");
    } catch (error) { push(error instanceof Error ? error.message : "设置保存失败", "error"); }
  };
  const importData = (_incoming: DatasetSnapshot) => {
    push("当前以本地 MySQL 为数据源，文件导入不会覆盖数据库数据", "error");
  };
  const resetData = () => { void loadDatabase(); };
  const exportData = (): DatasetSnapshot => ({ version: 1, exportedAt: new Date().toISOString(), ...dataset });
  const attention = accounts.filter((account) => ["offline", "limited", "paused", "error"].includes(account.status)).length;
  const dataSource = loading ? "正在读取本地数据库" : loadError ? "数据库连接失败" : databaseInfo ? `MySQL · ${databaseInfo.accounts} 个账号` : "本地数据库";

  return <StarShell
    page={page}
    setPage={(next) => { setPage(next); setSelected(null); }}
    onRefresh={refresh}
    refreshing={refreshing}
    alertCount={attention}
    dataSource={dataSource}
  >
    {loading && <div className="flex items-center gap-3 rounded-xl border border-zinc-200 bg-white p-4 text-sm text-zinc-600 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300"><span className="h-4 w-4 animate-spin rounded-full border-2 border-zinc-300 border-t-zinc-900 dark:border-zinc-700 dark:border-t-zinc-100" />正在从本地 MySQL 读取账号与素材数据…</div>}
    {loadError && <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-300"><p className="font-medium">数据库连接失败</p><p className="mt-1 break-all text-xs">{loadError}</p><button type="button" className="mt-3 rounded-md border border-red-300 bg-white px-3 py-1.5 text-xs font-medium text-red-700 dark:border-red-800 dark:bg-red-950" onClick={() => void loadDatabase()}>重新连接</button></div>}
    {!loadError && (loading || imported) && <>
      {page === "overview" && <OverviewView days={overviewDays} onDaysChange={setOverviewDays} />}
      {page === "accounts" && <AccountsView range={accountRange} onRangeChange={setAccountRange} openAccount={openAccount} available={availableWindow} />}
      {page === "materials" && <MaterialsView range={materialRange} onRangeChange={setMaterialRange} accounts={accounts} available={availableWindow} />}
      {page === "dramas" && <DramasView range={dramaRange} onRangeChange={setDramaRange} accounts={accounts} available={dramaAvailableWindow} />}
      {page === "upload-audit" && <UploadAuditView range={auditRange} onRangeChange={setAuditRange} accounts={accounts} />}
      {page === "management" && <ManagementView accounts={accounts} groups={groups} logs={logs} onReconnect={reconnect} onOpenAccount={openAccount} onAddAccount={() => setNewAccount({ accountId: "" })} />}
      {page === "groups" && <GroupsView groups={groups} accounts={accounts} onSaveGroup={saveGroup} onDeleteGroup={deleteGroup} onAssign={assignAccount} />}
      {page === "settings" && hydrated && <SettingsView initialTab={settingsTab} settings={settings} groups={groups} imported={imported} onSave={saveSettings} onNotify={push} onImport={importData} onExport={exportData} onResetData={resetData} />}
    </>}
    {selected && <AccountDetail account={accounts.find(account => account.id === selected.id) ?? selected} window={accountRange} group={groups.find((item) => item.id === selected.groupId)} onClose={() => setSelected(null)} onReconnect={reconnect} />}
    {newAccount && <AccountEnrollment accountId={newAccount.accountId} onClose={() => setNewAccount(null)} onSettings={() => { setNewAccount(null); setSettingsTab("login"); setPage("settings"); }} onStarted={job => { setNewAccount(null); setScanJob(job); setScanVisible(true); }} />}
    {scanJob && <ScanProgress key={scanJob.id} job={scanJob} open={scanVisible} onClose={() => setScanVisible(false)} onFinished={(succeeded) => {
      addLog(succeeded ? "扫码身份与登录态验证通过" : "扫码未完成", scanJob.accountId, succeeded ? "success" : "warning");
    }} />}
  </StarShell>;
}

function ScanProgress({ job, open, onClose, onFinished }: { open: boolean; job: { id: string; accountId: string; enrollment?: boolean }; onClose: () => void; onFinished: (succeeded: boolean) => void }) {
  const [message, setMessage] = useState("请在扫码服务所在机器弹出的浏览器中扫码，完成后会验证并保存登录态。");
  const [done, setDone] = useState(false);
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    const poll = async () => {
      try {
        const response = await fetch(`/api/login/scan?job_id=${encodeURIComponent(job.id)}`, { cache: "no-store", signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]) });
        const payload = await response.json();
        if (!response.ok || !payload.ok) throw new Error(payload.error || "无法获取扫码进度");
        if (stopped) return;
        const terminal = ["succeeded", "failed", "cancelled"].includes(payload.job.state);
        setMessage(payload.job.message || "等待扫码…");
        if (terminal) { setDone(true); onFinished(payload.job.state === "succeeded"); return; }
      } catch (error) {
        if (stopped) return;
        setMessage((error instanceof Error ? error.message : "查询失败") + "；正在重试，账号状态尚未改为正常。");
      }
      if (!stopped) timer = setTimeout(poll, 3000);
    };
    void poll();
    return () => { stopped = true; clearTimeout(timer); controller.abort(); };
    // 每个任务只建立一个轮询，父组件刷新不重启它。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job.id]);
  if (!open) return null;
  return <Sheet title="账号扫码授权" description={job.accountId} onClose={onClose}>
    <div className="space-y-4"><p role="status" className="text-sm text-zinc-600 dark:text-zinc-300">{message}</p><p className="text-xs text-zinc-400">{done ? "结果已记录；展示数据将在手动或定时刷新后更新。" : "关闭面板不会中断扫码；再次点击重新授权可查看同一任务。"}</p><Button variant="outline" onClick={onClose}>{done ? "完成" : "关闭面板"}</Button></div>
  </Sheet>;
}

function AccountDetail({ account, window, group, onClose, onReconnect }: {
  account: Account;
  window: DateWindow;
  group?: AccountGroup;
  onClose: () => void;
  onReconnect: (id: string) => void;
}) {
  const { data: values, error, loading } = useStarQuery<StarAccountDetailPayload>({ section: "account-detail", accountId: account.id, start: window.start, end: window.end });
  return <Sheet title={account.name} description={`${account.platform} · ${account.handle}`} onClose={onClose}>
    <div className="space-y-5 p-5">
      {error && <p role="alert" className="text-xs text-red-600">账号详情查询失败：{error}</p>}
      <div className="flex items-center gap-3 rounded-xl border border-zinc-200 bg-zinc-50 p-4 dark:border-zinc-700 dark:bg-zinc-800"><AccountAvatar account={account} size="lg" /><div className="min-w-0 flex-1"><p className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">{account.name}</p><p className="mt-1 text-xs text-zinc-500">{compact(account.followers)} 粉丝</p></div><AccountStatus status={account.status} /></div>
      <div className="grid grid-cols-2 gap-3"><div className="rounded-xl border border-zinc-200 p-4 dark:border-zinc-700"><WalletCards className="h-4 w-4 text-zinc-400" /><p className="mt-4 text-xs text-zinc-500">区间收益</p><p className="mt-1 text-xl font-semibold text-zinc-900 dark:text-zinc-100">{loading ? "加载中…" : money(values?.revenue)}</p></div><div className="rounded-xl border border-zinc-200 p-4 dark:border-zinc-700"><CirclePlay className="h-4 w-4 text-zinc-400" /><p className="mt-4 text-xs text-zinc-500">区间播放</p><p className="mt-1 text-xl font-semibold text-zinc-900 dark:text-zinc-100">{loading ? "加载中…" : compact(values?.plays)}</p></div></div>
      <div><p className="text-xs font-semibold text-zinc-800 dark:text-zinc-200">账号信息</p><div className="mt-2 divide-y divide-zinc-100 rounded-xl border border-zinc-200 dark:divide-zinc-800 dark:border-zinc-700">{[['平台账号', account.handle], ['累计收益', money(account.totalRevenue)], ['累计播放', compact(account.totalViews)], ['关注数', compact(account.followingCount)], ['获赞数', compact(account.totalFavorited)], ['所属分组', group?.name ?? '未分组'], ['取片目录', group?.folder ?? '未设置'], ['同步成功率', account.successRate === null ? '—' : `${account.successRate.toFixed(1)}%`], ['关联任务', `${account.taskCount} 个`], ['关联素材', `${account.materialCount} 个`], ['资料更新', shortDate(account.profileUpdatedAt)], ['状态更新', shortDate(account.lastSync)]].map(([label, value]) => <div key={label} className="flex items-start justify-between gap-3 px-3 py-2.5 text-xs"><span className="text-zinc-500">{label}</span><span className="max-w-[280px] break-all text-right font-medium text-zinc-800 dark:text-zinc-200">{value}</span></div>)}</div></div>
      <div className="rounded-xl border border-zinc-200 p-3 dark:border-zinc-700"><p className="text-[10px] font-medium text-zinc-500">当前区间</p><p className="mt-1 text-xs font-medium text-zinc-800 dark:text-zinc-200">{dateWindowLabel(window)}</p><p className="mt-2 text-[10px] leading-4 text-zinc-400">收益和任务归属可在账号收益页按同一区间展开查看。</p></div>
      {values && !values.hasRecords && <p className="text-xs text-zinc-400">所选日期内尚无该账号的收益、播放日报。</p>}
      {account.signature && <div className="rounded-xl border border-zinc-200 p-3 dark:border-zinc-700"><p className="text-[10px] font-medium text-zinc-500">账号简介</p><p className="mt-2 whitespace-pre-line text-xs leading-5 text-zinc-600 dark:text-zinc-300">{account.signature}</p></div>}
      {account.lastError && <div className="flex gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs leading-5 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-300"><WifiOff className="mt-0.5 h-3.5 w-3.5 shrink-0" />{account.lastError}</div>}
      {(!account.loginBound || ["offline", "unknown", "error"].includes(account.status)) ? <Button className="w-full justify-center" onClick={() => onReconnect(account.id)}><KeyRound className="h-3.5 w-3.5" />{account.loginBound ? "重新授权" : "新增账号"}</Button> : <div className="flex items-center gap-2 rounded-lg bg-zinc-50 p-3 text-[10px] text-zinc-500 dark:bg-zinc-800"><FolderTree className="h-3.5 w-3.5" />{account.status === "unknown" ? "账号授权状态暂未提供；取片目录以所属分组配置为准。" : "按所属分组目录获取待上传素材。"}</div>}
    </div>
  </Sheet>;
}
