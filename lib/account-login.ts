import { randomUUID, timingSafeEqual } from "node:crypto";
import path from "node:path";
import type { PoolConnection, RowDataPacket } from "mysql2/promise";
import { queryRows, withTransaction } from "./mysql";
import { readRuntimeSettings } from "./runtime-settings";
import { syncAccountGroup } from "./account-groups";
import { ensureGroupManager } from "./group-manager";
import { invalidateStarServerCache } from "./star-server-cache";

interface Row extends RowDataPacket { [key: string]: any }
export class LoginError extends Error {
  constructor(message: string, public status = 400, public code = "login_error") { super(message); }
}
export interface ScanJob {
  id: string; account_id: string; expected_user_id: string; verified_user_id?: string;
  state: string; message: string; error_code?: string;
  mode?: string; business_account_id?: string; verified_account_id?: string; registered_account_id?: string;
  account_profile?: Record<string, unknown> | null;
  profile_path?: string;
  auth_invalid?: boolean;
  finished_at?: string;
}
const terminal = new Set(["succeeded", "failed", "cancelled"]);
const dbDate = (date: Date) => date.toISOString().replace("T", " ").replace("Z", "");
export function requireToken(request: Request, variable: string) {
  const token = process.env[variable];
  if (!token) throw new LoginError(`尚未配置 ${variable}`, 503);
  const expected = Buffer.from(`Bearer ${token}`), given = Buffer.from(request.headers.get("authorization") ?? "");
  if (expected.length !== given.length || !timingSafeEqual(expected, given)) throw new LoginError("未授权", 401);
}
export function requireSameOrigin(request: Request) {
  const origin = request.headers.get("origin");
  const target = new URL(request.url);
  // Next 开发服务可能把 request.url 规范化为 localhost，保留客户端原始 Host 比较。
  const host = request.headers.get("host") || target.host;
  let source: URL | null = null;
  try { source = origin ? new URL(origin) : null; } catch { /* 拒绝无效 Origin */ }
  if (!source || source.host !== host || !["http:", "https:"].includes(source.protocol) || source.protocol !== target.protocol) throw new LoginError("仅接受中台页面发起的操作", 403);
}
export async function bodyObject(request: Request, maxLength = 8192) {
  const text = await request.text();
  if (text.length > maxLength) throw new LoginError("请求过大", 413);
  try {
    const value = JSON.parse(text);
    if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error();
    return value as Record<string, unknown>;
  } catch { throw new LoginError("请求必须为 JSON 对象"); }
}
export function identifier(value: unknown, field: string, max = 64) {
  if (typeof value !== "string" || !value.trim() || value.length > max) throw new LoginError(`${field} 必须为有效字符串`);
  return value.trim();
}
async function scanRequest(path: string, body?: object, serviceUrl?: string, timeoutMs = 10000) {
  const url = serviceUrl || process.env.SCAN_SERVICE_URL, token = process.env.SCAN_SERVICE_TOKEN;
  if (!url || !token) throw new LoginError("扫码服务尚未配置；需要部署扫码服务、登录态目录及账号映射", 503);
  let response: Response;
  try {
    response = await fetch(`${url.replace(/\/$/, "")}${path}`, { method: body ? "POST" : "GET", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined, cache: "no-store", signal: AbortSignal.timeout(timeoutMs) });
  } catch { throw new LoginError("无法连接扫码服务，请检查服务是否启动", 503); }
  let payload;
  try { payload = await response.json(); } catch { throw new LoginError("扫码服务返回了无效响应", 502); }
  if (!response.ok || !payload.ok) throw new LoginError(payload.error?.message || "扫码服务调用失败", response.status >= 500 ? 502 : response.status, payload.error?.code || "scan_error");
  return payload;
}

export async function enrollmentSettings() {
  const settings = await readRuntimeSettings();
  const ready = Boolean(settings.loginProfileRoot && settings.scanServiceUrl && process.env.SCAN_SERVICE_TOKEN);
  return { profileRoot: settings.loginProfileRoot, serviceUrl: settings.scanServiceUrl, ready,
    message: !settings.loginProfileRoot ? "请先设置登录态根目录" : !settings.scanServiceUrl ? "请先设置扫码服务地址" : !process.env.SCAN_SERVICE_TOKEN ? "扫码服务尚未配置密钥，请完成服务部署" : "" };
}

export async function uploadAccounts() {
  const settings = await readRuntimeSettings();
  if (!settings.loginProfileRoot) throw new LoginError("请先配置登录态根目录", 409);
  const payload = await scanRequest("/api/login/scan", undefined, settings.scanServiceUrl);
  if (!Array.isArray(payload.accounts)) throw new LoginError("扫码账号列表无效", 502);
  const bindings = await queryRows<Row>(`SELECT b.account_id,b.scan_account_id,b.expected_user_id,b.profile_path,b.profile_action,b.profile_revision,b.profile_error,a.account_status,p.nickname,g.group_key,g.name group_name,g.folder,g.profile_root,g.file_pattern,g.recursive_enabled,g.system_type,g.deleted,
    EXISTS(SELECT 1 FROM account_scan_job j WHERE j.account_id=b.account_id AND j.state NOT IN ('succeeded','failed','cancelled')) scan_busy
    FROM account_login_binding b JOIN account_info a ON a.account_id=b.account_id
    LEFT JOIN account_profile p ON p.account_id=b.account_id LEFT JOIN account_upload_group g ON g.id=a.account_group WHERE b.enabled=1 ORDER BY b.account_id`);
  
  const accounts = bindings.map(binding => {
    const scan = payload.accounts.find((row: any) => row.id === binding.scan_account_id);
    const paths = path.win32.isAbsolute(binding.profile_root || settings.loginProfileRoot) ? path.win32 : path.posix;
    const folder = scan?.profile_directory;
    const validFolder = typeof folder === "string" && folder !== "." && folder !== ".." && folder.length > 0 && !/[\\/:]/.test(folder);
    const expectedPath = validFolder && binding.profile_root ? paths.join(binding.profile_root,folder) : "";
    const normalizePath = (p: string) => paths.normalize(p).toLowerCase();
    const pathMatches = expectedPath && binding.profile_path && scan?.profile_path && normalizePath(binding.profile_path) === normalizePath(expectedPath) && normalizePath(scan.profile_path) === normalizePath(expectedPath);
    const valid = scan?.user_id === binding.expected_user_id && validFolder && pathMatches;
    const busy = Number(binding.scan_busy) === 1 || Boolean(scan?.active_job_id);
    const reason = (binding.account_status === "offline" || binding.system_type === "offline") ? "登录态已失效，请重新授权" : binding.profile_action !== "none" ? (binding.profile_error || "登录态正在迁移或清理") : scan && (!folder || !scan.profile_path) ? "扫码服务尚未加载新版配置，请重启扫码服务" : !valid ? "扫码绑定或目录配置不一致" : !scan.enabled ? "扫码账号已停用" : busy ? "账号正在扫码" : binding.account_status === "paused" ? "账号已暂停" : !binding.group_key || Number(binding.deleted)===1 || !binding.folder ? "尚未配置有效上传分组目录" : "";
    return { accountId: binding.account_id, name: binding.nickname || scan?.name || binding.account_id,
      expectedUserId: binding.expected_user_id, profileRevision: Number(binding.profile_revision), port: valid ? scan.port : null,
      profilePath: valid ? expectedPath : null,
      status: binding.account_status, group: {id:binding.group_key,name:binding.group_name,folder:binding.folder,profileRoot:binding.profile_root,filePattern:binding.file_pattern,recursive:Number(binding.recursive_enabled)===1,systemType:binding.system_type}, ready: !reason, reason };
  });
  return { accounts, profileRoot: settings.loginProfileRoot };
}
async function lockAccount(connection: PoolConnection, accountId: string) {
  const [rows] = await connection.execute<Row[]>("SELECT account_id FROM account_info WHERE account_id=? FOR UPDATE", [accountId]);
  if (!rows.length) throw new LoginError("账号不存在", 404);
}
// 与授权结果同一事务保存；只接收 Python 身份验证后返回的公开资料。
export async function saveAccountProfile(connection: PoolConnection, accountId: string, uid: string, profile: Record<string, unknown> | null | undefined) {
  if (!profile) return; // 兼容旧扫码服务，不清空已有数据。
  if (profile.account_id !== accountId || profile.user_id !== uid) throw new LoginError("账号资料身份与登录态不一致", 409, "profile_identity_mismatch");
  const captured = new Date(String(profile.collected_at ?? ""));
  if (!Number.isFinite(captured.getTime()) || captured.getTime() > Date.now() + 60000) throw new LoginError("账号资料时间无效", 409);
  const collectedAt = dbDate(captured);
  await lockAccount(connection, accountId);
  const [previous] = await connection.execute<Row[]>("SELECT collected_at FROM account_profile WHERE account_id=? FOR UPDATE", [accountId]);
  if (previous[0] && previous[0].collected_at > collectedAt) return;
  const text = (key: string, max: number) => typeof profile[key] === "string" ? (profile[key] as string).slice(0, max) : null;
  const count = (key: string) => { const value = profile[key]; return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null; };
  let avatar = text("avatar_url", 2048);
  try { if (avatar && !["http:", "https:"].includes(new URL(avatar).protocol)) avatar = null; } catch { avatar = null; }
  await connection.execute(`INSERT INTO account_profile(account_id,nickname,avatar_url,signature,region,following_count,total_favorited,collected_at)
    VALUES(?,?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE
    nickname=COALESCE(VALUES(nickname),nickname),avatar_url=COALESCE(VALUES(avatar_url),avatar_url),
    signature=COALESCE(VALUES(signature),signature),region=COALESCE(VALUES(region),region),
    following_count=COALESCE(VALUES(following_count),following_count),total_favorited=COALESCE(VALUES(total_favorited),total_favorited),collected_at=VALUES(collected_at)`,
    [accountId,text("nickname",255)?.trim() || null,avatar,text("signature",2000),text("region",255),count("following_count"),count("total_favorited"),collectedAt]);
  const followers = count("followers");
  if (followers !== null) await connection.execute("UPDATE account_info SET total_follows=? WHERE account_id=?", [followers,accountId]);
}
interface StatusEvent { eventId: string; accountId: string; status: string; source: string; code: string; message: string; observedAt: string }
// 调用方先锁 account_info；重复或更早的事件只留痕，不覆盖更新的状态。
async function applyEvent(connection: PoolConnection, event: StatusEvent, eligible = true) {
  const [duplicate] = await connection.execute<Row[]>("SELECT * FROM account_status_event WHERE event_id=?", [event.eventId]);
  if (duplicate.length) {
    if (duplicate[0].account_id !== event.accountId || duplicate[0].status !== event.status) throw new LoginError("事件 ID 已被其他事件使用", 409);
    return Boolean(duplicate[0].applied);
  }
  const [latest] = await connection.execute<Row[]>("SELECT event_id,observed_at FROM account_status_event WHERE account_id=? AND applied=1 ORDER BY observed_at DESC,id DESC LIMIT 1", [event.accountId]);
  const ownScanRecovery = event.eventId.startsWith("scan:") && latest[0]?.event_id === `scan-invalid:${event.eventId.slice(5)}` && event.observedAt === latest[0].observed_at;
  const applied = eligible && (!latest[0] || event.observedAt > latest[0].observed_at || ownScanRecovery);
  await connection.execute("INSERT INTO account_status_event(event_id,account_id,status,source,error_code,message,observed_at,applied) VALUES(?,?,?,?,?,?,?,?)", [event.eventId, event.accountId, event.status, event.source, event.code, event.message, event.observedAt, applied]);
  if (applied) {
    await connection.execute("UPDATE account_info SET account_status=? WHERE account_id=?", [event.status, event.accountId]);
    await syncAccountGroup(connection,event.accountId,event.status,event.source, event.source === "collector" || event.source === "verifier");
  }
  return applied;
}
export async function startScan(accountId: string) {
  return startNewScan(accountId, randomUUID());
}

export async function startNewScan(accountId: string, requestId: string) {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(requestId)) throw new LoginError("无效新增请求 ID");
  const settings = await readRuntimeSettings();
  if (!settings.loginProfileRoot) throw new LoginError("请先在其他设置 → 账号登录态中设置登录态根目录", 409, "profile_root_missing");
  const stored = await withTransaction(async c => {
    const [defaults]=await c.execute<Row[]>("SELECT profile_root FROM account_upload_group WHERE id=1 FOR SHARE");
    if (defaults[0]?.profile_root) settings.loginProfileRoot=defaults[0].profile_root;
    if (accountId) await lockAccount(c, accountId);
    const [previous] = await c.execute<Row[]>("SELECT * FROM account_scan_job WHERE id=? FOR UPDATE", [requestId]);
    if (previous[0]) {
      if (previous[0].mode !== "enroll" || previous[0].requested_account_id !== accountId) throw new LoginError("请求 ID 已用于其他任务", 409);
      return previous[0];
    }
    if (accountId) {
      const [active] = await c.execute<Row[]>("SELECT * FROM account_scan_job WHERE requested_account_id=? AND mode='enroll' AND state NOT IN ('succeeded','failed','cancelled') ORDER BY requested_at DESC LIMIT 1", [accountId]);
      if (active[0]) return active[0];
    }
    const row = { id: requestId, account_id: accountId, requested_account_id: accountId, scan_account_id: "enroll:" + requestId, expected_user_id: "", mode: "enroll", state: "pending", service_url: settings.scanServiceUrl, login_profile_root: settings.loginProfileRoot, requested_at: dbDate(new Date()) };
    await c.execute("INSERT INTO account_scan_job(id,account_id,scan_account_id,expected_user_id,mode,state,message,requested_at,service_url,login_profile_root,requested_account_id) VALUES(?,?,?,?,?,?,'等待新增账号扫码',?,?,?,?)", [row.id,row.account_id,row.scan_account_id,row.expected_user_id,row.mode,row.state,row.requested_at,row.service_url,row.login_profile_root,row.requested_account_id]);
    return row;
  });
  if (terminal.has(stored.state)) return stored;
  // 先记录待办再调用，快速回调也能找到任务；重试复用请求 ID。
  try {
    const { job } = await scanRequest("/api/login/scan/new", { account_id: stored.account_id, idempotency_key: stored.id, profile_root: stored.login_profile_root }, stored.service_url);
    if (!job || job.id !== stored.id || job.account_id !== stored.scan_account_id || job.mode !== "enroll" || job.business_account_id !== stored.account_id) throw new LoginError("新增扫码任务身份不匹配", 409);
    return { id: stored.id, account_id: stored.account_id, mode: "enroll", state: "pending", message: "请在新打开的浏览器中扫码" };
  } catch (error) {
    if (error instanceof LoginError && error.status < 500) {
      await withTransaction(async c => { await c.execute("UPDATE account_scan_job SET state='failed',message=?,finished_at=? WHERE id=? AND state='pending'", [error.message,dbDate(new Date()),stored.id]); });
    }
    throw error;
  }
}
async function saveScanLocation(c:PoolConnection,accountId:string,stored:Row,remote:ScanJob) {
  if(!remote.profile_path)throw new LoginError("扫码服务未提供新登录态目录",409);
  const paths=path.win32.isAbsolute(stored.login_profile_root)?path.win32:path.posix;
  const actual=paths.resolve(remote.profile_path),root=paths.resolve(stored.login_profile_root);
  if(paths.dirname(actual).toLowerCase()!==root.toLowerCase()||!paths.basename(actual).startsWith("edge-"))throw new LoginError("扫码登录态目录与默认组不一致",409);
  await c.execute("UPDATE account_login_binding SET profile_path=?,profile_action='none',desired_profile_root='',profile_error='',profile_revision=profile_revision+1 WHERE account_id=?",[actual,accountId]);
}
async function finishEnrollment(stored: Row, remote: ScanJob) {
  if (remote.mode !== "enroll" || remote.business_account_id !== stored.requested_account_id) throw new LoginError("新增账号任务不匹配", 409);
  const staged = await withTransaction(async c => {
    let targetId = stored.account_id;
    if (remote.state === "succeeded") {
      targetId = identifier(remote.verified_account_id, "扫码账号 ID");
      const uid = identifier(remote.verified_user_id, "扫码用户 ID", 128);
      if (stored.requested_account_id && stored.requested_account_id !== targetId) throw new LoginError("扫码账号与目标账号不一致", 409);
      // 只创建缺失的基础账号；保留已有收益、分组和历史数据。
      await c.execute("INSERT INTO account_info(account_id,total_tasks,account_status,account_group,platform) VALUES(?,0,'offline',0,'抖音') ON DUPLICATE KEY UPDATE account_id=VALUES(account_id)", [targetId]);
      await lockAccount(c, targetId);
      const [conflicts] = await c.execute<Row[]>("SELECT * FROM account_login_binding WHERE account_id=? OR scan_account_id=? OR expected_user_id=? FOR UPDATE", [targetId,uid,uid]);
      if (conflicts.some(b => b.account_id !== targetId)) throw new LoginError("该抖音身份已绑定其他账号", 409, "binding_conflict");
      const [current] = await c.execute<Row[]>("SELECT * FROM account_scan_job WHERE id=? FOR UPDATE", [stored.id]);
      if (terminal.has(current[0].state)) return current[0];
      if (current[0].state !== "committing") {
        await c.execute("INSERT INTO account_login_binding(account_id,scan_account_id,expected_user_id,enabled) VALUES(?,?,?,1) ON DUPLICATE KEY UPDATE scan_account_id=VALUES(scan_account_id),expected_user_id=VALUES(expected_user_id),enabled=1", [targetId,uid,uid]);
        await saveAccountProfile(c, targetId, uid, remote.account_profile);
        await saveScanLocation(c,targetId,stored,remote);
        await c.execute("UPDATE account_scan_job SET account_id=?,state='committing',message='身份已验证，正在保存登录态' WHERE id=?", [targetId,stored.id]);
      }
      return { ...stored, account_id: targetId, state: "committing", message: "身份已验证，正在保存登录态", verified_user_id: uid };
    } else {
      const [current] = await c.execute<Row[]>("SELECT * FROM account_scan_job WHERE id=? FOR UPDATE", [stored.id]);
      if (terminal.has(current[0].state)) return current[0];
    }
    const message = String(remote.message ?? "").slice(0,500);
    await c.execute("UPDATE account_scan_job SET account_id=?,state=?,message=?,error_code=?,finished_at=? WHERE id=?", [targetId,remote.state,message,String(remote.error_code ?? "").slice(0,64),terminal.has(remote.state) ? dbDate(new Date()) : null,stored.id]);
    return { ...stored, account_id: targetId, state: remote.state, message };
  });
  if (staged.state !== "committing") return staged;
  const targetId = staged.account_id;
  const uid = identifier(remote.verified_user_id, "扫码用户 ID", 128);
  const committed = await scanRequest(`/api/login/scan/${encodeURIComponent(stored.id)}/commit`, { account_id: targetId, user_id: uid }, stored.service_url, 60000);
  if (committed.job?.registered_account_id !== uid) throw new LoginError("扫码服务没有确认新登录态登记", 502);
  return withTransaction(async c => {
    await lockAccount(c,targetId);
    const [current] = await c.execute<Row[]>("SELECT * FROM account_scan_job WHERE id=? FOR UPDATE", [stored.id]);
    if (terminal.has(current[0].state)) return current[0];
    const completedAt = new Date(remote.finished_at ?? "");
    await applyEvent(c, { eventId: "scan:" + stored.id, accountId: targetId, status: "online", source: "scan", code: "verified", message: "账号登录态验证通过", observedAt: Number.isFinite(completedAt.getTime()) ? dbDate(completedAt) : stored.requested_at });
    await c.execute("UPDATE account_scan_job SET state='succeeded',message='账号登录态验证通过',error_code='',finished_at=? WHERE id=?", [dbDate(new Date()),stored.id]);
    return { ...stored, account_id: targetId, state: "succeeded", message: "账号登录态验证通过" };
  });
}
export async function syncScan(jobId: string) {
  const [stored] = await queryRows<Row>("SELECT * FROM account_scan_job WHERE id=?", [jobId]);
  if (!stored) throw new LoginError("扫码任务不存在", 404);
  if (terminal.has(stored.state)) return stored;
  let remote: ScanJob;
  try { remote = (await scanRequest(`/api/login/scan/status?job_id=${encodeURIComponent(jobId)}`, undefined, stored.service_url)).job; }
  catch (error) {
    if (!(error instanceof LoginError) || error.status !== 404) throw error;
    remote = { id: jobId, account_id: stored.scan_account_id, expected_user_id: stored.expected_user_id, mode: stored.mode, business_account_id: stored.requested_account_id, state: "failed", error_code: "service_restarted", message: "扫码服务已重启，任务丢失，请重新扫码" };
  }
  if (!remote || remote.id !== jobId || remote.account_id !== stored.scan_account_id || remote.expected_user_id !== stored.expected_user_id) throw new LoginError("扫码任务身份不匹配", 409);
  if (!["queued", "pending", "waiting_scan", "verifying", "succeeded", "failed", "cancelled", "running"].includes(remote.state)) throw new LoginError("未知扫码任务状态", 502);
  if (stored.mode === "enroll") {
    try { return await finishEnrollment(stored, remote); }
    catch (error) {
      if (!(error instanceof LoginError) || error.status !== 409 || stored.state === "committing" || !["binding_conflict", "account_mismatch", "profile_identity_mismatch", "login_error"].includes(error.code)) throw error;
      await withTransaction(async c => { await c.execute("UPDATE account_scan_job SET state='failed',message=?,error_code=?,finished_at=? WHERE id=? AND state NOT IN ('succeeded','failed','cancelled')", [error.message,error.code,dbDate(new Date()),stored.id]); });
      return { ...stored,state: "failed",message: error.message,error_code: error.code };
    }
  }
  if (remote.state === "succeeded" && remote.verified_user_id !== stored.expected_user_id) throw new LoginError("登录态验证账号不匹配", 409);
  return withTransaction(async connection => {
    await lockAccount(connection, stored.account_id);
    const [current] = await connection.execute<Row[]>("SELECT * FROM account_scan_job WHERE id=? FOR UPDATE", [jobId]);
    if (terminal.has(current[0].state)) return current[0];
    const done = terminal.has(remote.state), message = String(remote.message ?? "").slice(0, 500);
    if (remote.auth_invalid === true) {
      await applyEvent(connection, { eventId: `scan-invalid:${jobId}`, accountId: stored.account_id, status: "offline", source: "verifier", code: "auth_invalid", message: "扫码检查发现原登录态失效，等待重新授权", observedAt: stored.requested_at });
    }
    if (remote.state === "succeeded") {
      // 用发起时刻排序，防止旧扫码结果覆盖扫码期间更新的上传异常。
      await saveAccountProfile(connection, stored.account_id, stored.expected_user_id, remote.account_profile);
      const applied = await applyEvent(connection, { eventId: `scan:${jobId}`, accountId: stored.account_id, status: "online", source: "scan", code: "verified", message, observedAt: stored.requested_at });
      if(applied) await saveScanLocation(connection,stored.account_id,stored,remote);
    }
    await connection.execute("UPDATE account_scan_job SET state=?,message=?,error_code=?,finished_at=? WHERE id=?", [remote.state, message, String(remote.error_code ?? "").slice(0, 64), done ? dbDate(new Date()) : null, jobId]);
    return { ...stored, state: remote.state, message, error_code: remote.error_code ?? "" };
  });
}
export async function reportUpload(body: Record<string, unknown>) {
  const accountId = identifier(body.account_id, "account_id"), eventId = identifier(body.event_id, "event_id", 100), event = identifier(body.event, "event");
  const source = body.source === undefined ? "uploader" : identifier(body.source, "source");
  if (!["uploader", "collector", "verifier"].includes(source)) throw new LoginError("不支持的状态来源");
  const states: Record<string, string> = { auth_invalid: "offline", rate_limited: "limited", upload_error: "error", paused: "paused", auth_verified: "online" };
  if (!states[event]) throw new LoginError("不支持的上传状态事件");
  if (source !== "uploader" && !["auth_invalid", "auth_verified"].includes(event)) throw new LoginError("该来源只接受明确的登录校验结果");
  if (source !== "uploader" && (!Number.isSafeInteger(body.profile_revision) || Number(body.profile_revision) < 0)) throw new LoginError("缺少登录态版本");
  if (typeof body.observed_at !== "string" || !/(Z|[+-]\d{2}:\d{2})$/.test(body.observed_at)) throw new LoginError("observed_at 必须携带时区");
  const time = new Date(body.observed_at);
  if (!Number.isFinite(time.getTime()) || time.getTime() > Date.now() + 60000) throw new LoginError("observed_at 无效或超前");
  const result = await withTransaction(async connection => {
    await lockAccount(connection, accountId);
    const [bindings] = await connection.execute<Row[]>("SELECT b.expected_user_id,b.profile_action,b.profile_revision,a.account_status,a.account_group FROM account_login_binding b JOIN account_info a ON a.account_id=b.account_id WHERE b.account_id=? AND b.enabled=1", [accountId]);
    const binding = bindings[0];
    let eligible = true;
    if (source !== "uploader" || body.profile_revision !== undefined) {
      const expectedUid = identifier(body.expected_user_id, "expected_user_id", 128);
      eligible = Boolean(binding && binding.expected_user_id === expectedUid &&
        Number(binding.profile_revision) === body.profile_revision && binding.profile_action === "none");
    }
    if (event === "auth_verified") {
      const uid = identifier(body.verified_user_id, "verified_user_id", 128);
      if (!bindings[0] || bindings[0].expected_user_id !== uid) throw new LoginError("上传校验的账号身份与绑定不一致", 409);
      if(bindings[0].profile_action!=="none"||bindings[0].account_status==="offline"||Number(bindings[0].account_group)===2)throw new LoginError("账号登录态已进入清理或隔离状态，请重新扫码",409);
    }
    const applied = await applyEvent(connection, { eventId: `${source === "uploader" ? "upload" : source}:${eventId}`, accountId, status: states[event], source, code: event, message: typeof body.message === "string" ? body.message.slice(0, 500) : "", observedAt: dbDate(time) }, eligible);
    return { applied, statusChanged: applied && binding?.account_status !== states[event] };
  });
  if (result.statusChanged) invalidateStarServerCache(["directory", "overview", "accounts"]);
  if(source==="uploader"&&event==="auth_invalid"&&result.applied&&process.env.STAR_GROUP_MANAGER_DISABLED!=="1")await ensureGroupManager();
  return { ok: true, applied: result.applied };
}

const accountStatusState = globalThis as typeof globalThis & {
  starAccountStatusSnapshot?: Map<string, string>;
};
const knownAccountStatus = accountStatusState.starAccountStatusSnapshot ??= new Map();

export async function accountStatusSnapshot(since: string | null) {
  const [latest] = await queryRows<Row>("SELECT COALESCE(MAX(id),0) version FROM account_status_event WHERE applied=1");
  const version = String(latest.version);
  if (since === version) return { ok: true, changed: false, version };
  const rows = await queryRows<Row>(`SELECT a.account_id,a.account_status,g.group_key,e.message,e.status event_status,e.observed_at
    FROM account_info a LEFT JOIN account_upload_group g ON g.id=a.account_group
    LEFT JOIN account_status_event e ON e.id=(SELECT MAX(x.id) FROM account_status_event x WHERE x.account_id=a.account_id AND x.applied=1)`);
  let cacheChanged = false;
  const currentIds = new Set<string>();
  for (const row of rows) {
    const id = String(row.account_id);
    currentIds.add(id);
    const fingerprint = JSON.stringify([row.account_status, row.group_key, row.event_status === "online" ? null : row.message || null]);
    const previous = knownAccountStatus.get(id);
    if (previous !== undefined && previous !== fingerprint) cacheChanged = true;
    knownAccountStatus.set(id, fingerprint);
  }
  for (const id of knownAccountStatus.keys()) {
    if (!currentIds.has(id)) { knownAccountStatus.delete(id); cacheChanged = true; }
  }
  if (cacheChanged) invalidateStarServerCache(["directory", "overview", "accounts"]);
  return { ok: true, changed: true, cacheChanged, version, accounts: rows.map(row => ({ id: row.account_id, status: row.account_status,
    groupId: row.group_key, lastError: row.event_status === "online" ? null : row.message || null,
    lastSync: row.observed_at ? row.observed_at.replace(" ", "T") + "Z" : null })) };
}
export function loginError(error: unknown) {
  if (error instanceof LoginError) return Response.json({ ok: false, error: error.message, code: error.code }, { status: error.status });
  console.error("Account login operation failed", error instanceof Error ? error.message : "unknown");
  return Response.json({ ok: false, error: "账号服务操作失败" }, { status: 503 });
}
