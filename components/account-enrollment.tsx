"use client";
import { useEffect, useRef, useState } from "react";
import { KeyRound, Settings2 } from "lucide-react";
import { Sheet } from "./views/shared";
import { Button } from "./ui/button";

export function AccountEnrollment({ accountId, onClose, onSettings, onStarted }: {
  accountId: string; onClose: () => void; onSettings: () => void;
  onStarted: (job: { id: string; accountId: string; enrollment: boolean }) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [ready, setReady] = useState(false);
  const [root, setRoot] = useState("");
  const [needsSettings, setNeedsSettings] = useState(false);
  const requestKey = useRef("");
  useEffect(() => {
    const controller = new AbortController();
    requestKey.current = crypto.randomUUID();
    void fetch("/api/login/scan/new", { cache: "no-store", signal: controller.signal }).then(async response => {
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error(result.error || "无法读取扫码设置");
      setRoot(result.profileRoot);
      setReady(result.ready);
      setNeedsSettings(!result.profileRoot || !result.serviceUrl);
      if (!result.ready) setError(result.message);
    }).catch(e => { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "读取扫码设置失败"); });
    return () => controller.abort();
  }, []);
  const start = async () => {
    if (busy) return;
    setBusy(true); setError("");
    try {
      const response = await fetch("/api/login/scan/new", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ account_id: accountId, idempotency_key: requestKey.current }), signal: AbortSignal.timeout(20000) });
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error(result.error || "无法启动新增扫码");
      onStarted({ id: result.job.id, accountId: accountId || "扫码后自动识别", enrollment: result.job.mode === "enroll" });
    } catch (e) { setError(e instanceof Error ? e.message : "启动失败，请重试"); }
    finally { setBusy(false); }
  };
  return <Sheet title={accountId ? "账号授权" : "新增账号"} description={accountId ? "为已有账号绑定新的本机登录态" : "扫码识别账号并保存登录态"} onClose={() => { if (!busy) onClose(); }}>
    <div className="space-y-5 p-5">
      <div className="rounded-xl border border-zinc-200 p-4 dark:border-zinc-700"><p className="text-xs text-zinc-500">{accountId ? "当前账号 ID" : "账号 ID"}</p><p className="mt-2 break-all text-sm font-medium">{accountId || "扫码后自动识别"}</p><p className="mt-2 text-xs leading-5 text-zinc-500">{accountId ? "请扫码登录此抖音号。验证通过后替换旧登录态，保留原账号与历史收益。" : "使用手机扫码，验证通过后加入账号管理；已有账号会更新授权。"}</p></div>
      <div><p className="text-xs font-medium">登录态保存位置</p><p className="mt-2 break-all text-xs text-zinc-500">{root || "尚未配置"}</p><p className="mt-2 text-[11px] leading-5 text-zinc-400">扫码会使用临时浏览器端口。新登录态验证、精简并保存后，才清理旧目录。</p></div>
      {error && <p role="alert" className="rounded-lg bg-amber-50 p-3 text-xs leading-5 text-amber-700 dark:bg-amber-950 dark:text-amber-300">{error}</p>}
      <div className="flex flex-wrap gap-2"><Button disabled={!ready || busy} onClick={() => void start()}><KeyRound className="h-3.5 w-3.5" />{busy ? "正在启动…" : "开始扫码"}</Button><Button variant="outline" disabled={busy} onClick={onSettings}><Settings2 className="h-3.5 w-3.5" />{needsSettings ? "去配置登录态目录" : "修改登录态设置"}</Button></div>
    </div>
  </Sheet>;
}
