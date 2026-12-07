import type { AccountGroup, Account, AccountStatus, Material, Platform } from "./demo-data";

export interface StarWindow {
  start: string;
  end: string;
}

export interface StarPagination {
  page: number;
  pageSize: number;
  total: number;
  pageCount: number;
}

export interface StarDirectoryAccount {
  groupId?: string;
  id: string;
  name: string;
  handle: string;
  platform: Platform;
  status: AccountStatus;
  loginBound: boolean;
  avatarUrl?: string | null;
  signature?: string | null;
  followingCount?: number | null;
  totalFavorited?: number | null;
  profileUpdatedAt?: string | null;
  totalRevenue: number | null;
  totalViews: number | null;
  followers: number | null;
  taskCount: number;
  materialCount: number;
  lastSync: string | null;
  lastError: string | null;
  region?: string;
}

export interface StarDirectoryPayload {
  groups?: AccountGroup[];
  ok: true;
  section: "directory";
  source: "mydb";
  generatedAt: string;
  counts: {
    accounts: number;
    tasks: number;
    awemeTasks: number;
    materials: number;
    reports: number;
  };
  windowBounds: StarWindow | null;
  dramaWindowBounds: StarWindow;
  accounts: StarDirectoryAccount[];
}

export interface StarOverviewStats {
  periodRevenue: number | null;
  periodPlays: number | null;
  dailyRevenue: number;
  revenue: number | null;
  plays: number | null;
  totalAccounts: number;
  onlineAccounts: number;
  offlineAccounts: number;
  limitedAccounts: number;
  pausedAccounts: number;
  unknownAccounts: number;
  materialCount: number;
  taskCount: number;
}

export interface StarTrendPoint {
  date: string;
  revenue: number;
  plays: number;
}

export interface StarOverviewPayload {
  ok: true;
  section: "overview";
  source: "mydb";
  generatedAt: string;
  window: StarWindow;
  stats: StarOverviewStats;
  trend: StarTrendPoint[];
}

export interface StarMaterialContribution {
  id: string;
  title: string;
  code: string;
  taskId: string;
  taskName: string;
  duration: string;
  publishTime: string | null;
  revenue: number | null;
  plays: number | null;
}

export interface StarAccountResult extends StarDirectoryAccount {
  hasPeriodData: boolean;
  periodRevenue: number | null;
  periodPlays: number | null;
}

export interface StarAccountsPayload {
  ok: true;
  section: "accounts";
  source: "mydb";
  generatedAt: string;
  window: StarWindow;
  pagination: StarPagination;
  metrics: {
    revenue: number | null;
    plays: number | null;
    onlineAccounts: number;
    offlineAccounts: number;
    unknownAccounts: number;
    totalAccounts: number;
  };
  accounts: StarAccountResult[];
}

export interface StarMaterialResult {
  id: string;
  title: string;
  code: string;
  taskId: string;
  taskName: string;
  accountIds: string[];
  type: Material["type"];
  duration: string;
  uploads: number | null;
  successRate: number | null;
  views: number | null;
  revenue: number | null;
  createdAt: string | null;
  periodRevenue: number | null;
  periodPlays: number | null;
}

export interface StarMaterialsPayload {
  ok: true;
  section: "materials";
  source: "mydb";
  generatedAt: string;
  window: StarWindow;
  pagination: StarPagination;
  metrics: {
    revenue: number | null;
    plays: number | null;
    linkedAccounts: number;
  };
  materials: StarMaterialResult[];
}

export interface StarDramaResult {
  id: string;
  name: string;
  taskCount: number;
  accountCount: number;
  revenue: number | null;
  plays: number | null;
}

export interface StarDramasPayload {
  ok: true;
  section: "dramas";
  window: StarWindow;
  pagination: StarPagination;
  metrics: { revenue: number | null; plays: number | null; unknownRevenue: number | null; unknownTasks: number };
  collection: { status: string; startedAt: string; finishedAt: string | null; eligibleAccounts: number; requestedAccounts: number; completedAccounts: number; successfulAccounts: number; requestCount: number; durationSeconds: number | null; failedAccounts: Array<{ id: string; name: string; errorCode: string | null }>; partialAccounts: Array<{ id: string; name: string; errorCode: string | null }> } | null;
  dramas: StarDramaResult[];
}

export interface StarDramaAccountsPayload {
  ok: true;
  section: "drama-accounts";
  window: StarWindow;
  dramaId: string;
  accounts: Array<{ id: string; revenue: number | null; plays: number | null; taskCount: number }>;
}

export interface StarAccountDetailPayload {
  ok: true;
  section: "account-detail";
  hasRecords: boolean;
  generatedAt: string;
  window: StarWindow;
  accountId: string;
  revenue: number | null;
  plays: number | null;
}

export interface UploadAuditSnapshot {
  stat_date: string;
  account_id: string;
  uploaded_count: number;
  normal_count: number;
  reviewing_count: number;
  rejected_count: number;
  reduced_count: number;
  private_count: number;
  deleted_count: number;
  pending_count: number;
  pass_rate: number | null;
  checked_at: string;
  finalized_at: string | null;
  is_final: number;
  error_code: string | null;
}

export interface StarUploadAuditPayload {
  ok: true;
  section: "upload-audit";
  window: StarWindow;
  summary: {
    uploadedCount: number; normalCount: number; reviewingCount: number;
    rejectedCount: number; reducedCount: number; privateCount: number;
    deletedCount: number; pendingCount: number; accounts: number;
    passRate: number | null; checkedAt: string | null; finalRows: number;
  };
  rows: Array<{
    date: string; accountId: string; uploaded: number; normal: number;
    reviewing: number; rejected: number; reduced: number; private: number;
    deleted: number; pending: number; passRate: number | null;
    checkedAt: string; finalizedAt: string | null; isFinal: boolean;
    errorCode: string | null;
  }>;
}

export interface StarContributionsPayload {
  hasRecords: boolean;
  hasRevenueData: boolean;
  ok: true;
  section: "account-contributions";
  accountId: string;
  window: StarWindow;
  contributions: StarMaterialContribution[];
}

export type StarApiPayload =
  | StarContributionsPayload
  | StarDirectoryPayload
  | StarOverviewPayload
  | StarAccountsPayload
  | StarMaterialsPayload
  | StarDramasPayload
  | StarDramaAccountsPayload
  | StarAccountDetailPayload
  | StarUploadAuditPayload;

export interface StarApiErrorPayload {
  ok: false;
  error: string;
}

const colors = ["violet", "blue", "rose", "amber", "emerald", "orange", "pink", "cyan", "indigo", "teal", "slate", "lime"];

export function toAccount(account: StarDirectoryAccount, index: number, groupId = "group-default"): Account {
  return {
    id: account.id,
    name: account.name,
    handle: account.handle,
    platform: account.platform,
    status: account.status,
    loginBound: account.loginBound,
    avatarUrl: account.avatarUrl, signature: account.signature,
    followingCount: account.followingCount, totalFavorited: account.totalFavorited,
    profileUpdatedAt: account.profileUpdatedAt,
    region: account.region || "—",
    groupId: account.groupId ?? groupId,
    totalRevenue: account.totalRevenue,
    totalViews: account.totalViews,
    followers: account.followers,
    taskCount: account.taskCount,
    materialCount: account.materialCount,
    successRate: null,
    lastSync: account.lastSync,
    lastError: account.lastError ?? undefined,
    failedUploads: null,
    color: colors[index % colors.length],
  };
}

export function toMaterial(item: StarMaterialResult): Material {
  return {
    id: item.id,
    title: item.title,
    code: item.code,
    taskId: item.taskId,
    taskName: item.taskName,
    accountIds: item.accountIds,
    type: item.type,
    duration: item.duration,
    uploads: item.uploads,
    successRate: item.successRate,
    views: item.views,
    revenue: item.revenue,
    createdAt: item.createdAt,
    color: `violet`,
  };
}

const cacheTtl = 60 * 60 * 1000;
const sessionPrefix = "star-response-v4:";
const responseCache = new Map<string, { data: StarApiPayload; expires: number }>();
const pendingRequests = new Map<string, Promise<StarApiPayload>>();
let cacheGeneration = 0;
const cacheSectionGenerations = new Map<string, number>();
const cacheKey = (params: Record<string, string | number>) => JSON.stringify(Object.entries(params).sort(([a], [b]) => a.localeCompare(b)));
const sectionForKey = (key: string) => {
  try {
    const entries = JSON.parse(key) as Array<[string, string | number]>;
    return String(entries.find(([name]) => name === "section")?.[1] ?? "directory");
  } catch { return "directory"; }
};

export function cachedStarApi<T extends StarApiPayload>(params: Record<string, string | number>): T | null {
  const key = cacheKey(params);
  const entry = responseCache.get(key);
  if (entry?.expires && entry.expires > Date.now()) return entry.data as T;
  responseCache.delete(key);
  if (typeof window === "undefined") return null;
  try {
    const saved = window.sessionStorage.getItem(sessionPrefix + key);
    if (!saved) return null;
    const restored = JSON.parse(saved) as { data: T; expires: number };
    if (restored.expires <= Date.now()) { window.sessionStorage.removeItem(sessionPrefix + key); return null; }
    responseCache.set(key, restored);
    return restored.data;
  } catch { return null; }
}

export function clearStarCache(sections?: readonly string[]) {
  if (sections) {
    const invalidated = new Set(sections);
    for (const section of invalidated) cacheSectionGenerations.set(section, (cacheSectionGenerations.get(section) ?? 0) + 1);
    for (const key of responseCache.keys()) if (invalidated.has(sectionForKey(key))) responseCache.delete(key);
    for (const key of pendingRequests.keys()) if (invalidated.has(sectionForKey(key))) pendingRequests.delete(key);
    if (typeof window !== "undefined") {
      try {
        for (let i = window.sessionStorage.length - 1; i >= 0; i--) {
          const key = window.sessionStorage.key(i);
          if (key?.startsWith(sessionPrefix) && invalidated.has(sectionForKey(key.slice(sessionPrefix.length)))) window.sessionStorage.removeItem(key);
        }
      } catch { /* Keep the in-memory reset if storage is unavailable. */ }
      window.dispatchEvent(new CustomEvent("star-data-refresh", { detail: { sections: [...invalidated] } }));
    }
    return;
  }

  cacheGeneration++;
  responseCache.clear();
  pendingRequests.clear();
  if (typeof window !== "undefined") {
    try {
      for (let i = window.sessionStorage.length - 1; i >= 0; i--) {
        const key = window.sessionStorage.key(i);
        if (key?.startsWith(sessionPrefix)) window.sessionStorage.removeItem(key);
      }
    } catch { /* Keep the in-memory reset if storage is unavailable. */ }
    window.dispatchEvent(new Event("star-data-refresh"));
  }
}

export async function refreshStarCache() {
  const response = await fetch("/api/star", { method: "POST", cache: "no-store" });
  if (!response.ok) throw new Error("无法清除服务端缓存，请稍后重试");
  clearStarCache();
}

/** 同一筛选条件缓存一小时，共享进行中的请求；刷新时旧请求不能回填缓存。 */
export async function fetchStarApi<T extends StarApiPayload>(params: Record<string, string | number>, signal?: AbortSignal): Promise<T> {
  if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
  const cached = cachedStarApi<T>(params);
  if (cached) return cached;
  const key = cacheKey(params);
  let pending = pendingRequests.get(key);
  if (!pending) {
    const generation = cacheGeneration;
    const section = String(params.section ?? "directory");
    const sectionGeneration = cacheSectionGenerations.get(section) ?? 0;
    pending = requestStarApi(params).then((data) => {
      if (generation === cacheGeneration && sectionGeneration === (cacheSectionGenerations.get(section) ?? 0)) {
        if (responseCache.size >= 100) responseCache.delete(responseCache.keys().next().value!);
        const entry = { data, expires: Date.now() + cacheTtl };
        responseCache.set(key, entry);
        if (typeof window !== "undefined") {
          try {
            const saved = JSON.stringify(entry);
            if (saved.length < 300_000) window.sessionStorage.setItem(sessionPrefix + key, saved);
          } catch { /* The memory cache still works when storage is full. */ }
        }
      }
      return data;
    }).finally(() => { if (pendingRequests.get(key) === pending) pendingRequests.delete(key); });
    pendingRequests.set(key, pending);
  }
  const data = await pending;
  if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
  return data as T;
}

async function requestStarApi(params: Record<string, string | number>): Promise<StarApiPayload> {
  const search = new URLSearchParams(Object.entries(params).map(([key, value]) => [key, String(value)]));
  const response = await fetch(`/api/star?${search.toString()}`, { cache: "no-store", signal: AbortSignal.timeout(195000) });
  const payload = await response.json() as StarApiPayload | StarApiErrorPayload;
  if (!response.ok || !payload.ok) {
    throw new Error("error" in payload ? payload.error : `接口返回 ${response.status}`);
  }
  return payload;
}
