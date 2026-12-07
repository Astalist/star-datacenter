import path from "node:path";
import { updateDefaultProfileRoot } from "./account-groups";
import { ensureGroupManager } from "./group-manager";
import type { RowDataPacket } from "mysql2/promise";
import { initialSettings, type AppSettings } from "./demo-data";
import { queryRows, withTransaction } from "./mysql";

// 以命名空间保存设置，后续新增参数不需要不断给业务表加列。
export async function readRuntimeSettings(): Promise<AppSettings> {
  const [row] = await queryRows<RowDataPacket>("SELECT value_json FROM app_settings WHERE namespace='runtime'");
  const saved = row ? (typeof row.value_json === "string" ? JSON.parse(row.value_json) : row.value_json) : {};
  const [group]=await queryRows<RowDataPacket>("SELECT profile_root FROM account_upload_group WHERE id=1");
  return { ...initialSettings, ...saved, ...(group?.profile_root ? {loginProfileRoot:group.profile_root} : {}) };
}
export function validateRuntimeSettings(value: Record<string, unknown>): AppSettings {
  const string = (name: string, max = 1024) => {
    if (typeof value[name] !== "string" || value[name].length > max) throw new Error(`${name} 格式无效`);
    return value[name].trim();
  };
  const number = (name: string, min: number, max: number) => {
    const n = value[name];
    if (typeof n !== "number" || !Number.isInteger(n) || n < min || n > max) throw new Error(`${name} 应为 ${min} 至 ${max} 的整数`);
    return n;
  };
  const boolean = (name: string) => { if (typeof value[name] !== "boolean") throw new Error(`${name} 应为开关值`); return value[name] as boolean; };
  const loginProfileRoot = string("loginProfileRoot");
  if (loginProfileRoot && !path.win32.isAbsolute(loginProfileRoot) && !path.posix.isAbsolute(loginProfileRoot)) throw new Error("登录态根目录必须是绝对路径");
  const scanServiceUrl = string("scanServiceUrl", 500);
  if (scanServiceUrl) {
    let url: URL;
    try { url = new URL(scanServiceUrl); } catch { throw new Error("扫码服务地址不是有效 URL"); }
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash || url.pathname !== "/") throw new Error("扫码服务地址只填写 http/https 主机与端口");
  }
  return { loginProfileRoot, scanServiceUrl: scanServiceUrl.replace(/\/$/, ""), downloadDir: string("downloadDir"), callbackUrl: string("callbackUrl"), concurrency: number("concurrency", 1, 100), uploadTimeout: number("uploadTimeout", 1, 86400), retryLimit: number("retryLimit", 0, 100), retryInterval: number("retryInterval", 0, 1440), autoRetry: boolean("autoRetry"), sendCallback: boolean("sendCallback"), keepLocalFiles: boolean("keepLocalFiles") };
}
export async function saveRuntimeSettings(settings: AppSettings) {
  await withTransaction(async c => {
    await updateDefaultProfileRoot(c,settings.loginProfileRoot);
    await c.execute("INSERT INTO app_settings(namespace,value_json) VALUES('runtime',?) ON DUPLICATE KEY UPDATE value_json=VALUES(value_json)", [JSON.stringify(settings)]);
  });
  if(process.env.STAR_GROUP_MANAGER_DISABLED!=="1")await ensureGroupManager();
}
