import type {
  Account,
  AccountGroup,
  AccountStatus,
  Material,
  RevenueRecord,
  Task,
} from "./demo-data";
import type { StarDirectoryPayload } from "./star-api";

export interface StarApiAccount {
  id: string;
  aweme_id: string;
  nick_name: string | null;
  follow_count: number | null;
  head_img_url: string | null;
  account_signature: string | null;
  type: number | null;
  pay_type: string | null;
  is_star: number | null;
  star_mt_type: string | null;
  is_deleted: number;
  gmt_create: string;
  gmt_modified: string;
}

export interface StarApiAssignedTask {
  aweme_id: string;
  task_id: string;
  drama_name: string | null;
  name: string | null;
  start_time: string | null;
  end_time: string | null;
}

export interface StarApiTask {
  task_id: string;
  drama_name: string | null;
  name: string | null;
  status: number;
  start_time: string | null;
  end_time: string | null;
}

export interface StarApiMaterial {
  aweme_id: string;
  task_id: string;
  item_id: string;
  title: string | null;
  url: string | null;
  video_id: string | null;
  publish_time: string | null;
  status: number | null;
  review_struct_status_desc: string | null;
  duration: number | string | null;
}

export interface StarApiReport {
  item_id: string;
  reward_amount: number | string | null;
  views: number | string | null;
  reward_date: string | null;
  etl_time?: string | null;
}

export interface StarApiPayload {
  ok: boolean;
  queryError?: string | null;
  source?: string;
  generatedAt?: string;
  counts?: { accounts: number; tasks: number; awemeTasks: number; materials: number; reports: number };
  accounts?: StarApiAccount[];
  assignedTasks?: StarApiAssignedTask[];
  tasks?: StarApiTask[];
  materials?: StarApiMaterial[];
  reports?: StarApiReport[];
  error?: string;
}

export type StarDirectoryPayloadLocal = StarDirectoryPayload;

export interface DatabaseDataset {
  accounts: Account[];
  groups: AccountGroup[];
  materials: Material[];
  tasks: Task[];
  revenueRecords: RevenueRecord[];
}

const colors = ["violet", "blue", "rose", "amber", "emerald", "orange", "pink", "cyan", "indigo", "teal", "slate", "lime"];
const datePart = (value: string | null) => value ? value.slice(0, 10) : null;
const cleanId = (value: string) => value.trim();
const numeric = (value: number | string | null | undefined) => {
  if (value === null || value === undefined) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
};

function materialDuration(value: number | string | null) {
  const milliseconds = numeric(value);
  if (milliseconds === null || milliseconds <= 0) return "—";
  const seconds = Math.round(milliseconds / 1000);
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

export function adaptStarDatabase(payload: StarApiPayload): DatabaseDataset {
  const accountsRaw = payload.accounts ?? [];
  const assignedTasksRaw = payload.assignedTasks ?? [];
  const tasksRaw = payload.tasks ?? [];
  const materialsRaw = payload.materials ?? [];
  const reportsRaw = payload.reports ?? [];
  const reportsByItem = new Map<string, StarApiReport[]>();
  for (const report of reportsRaw) {
    const itemId = cleanId(report.item_id);
    const list = reportsByItem.get(itemId) ?? [];
    const date = datePart(report.reward_date);
    const existingIndex = list.findIndex((item) => datePart(item.reward_date) === date);
    if (existingIndex === -1) {
      list.push(report);
    } else if ((report.etl_time ?? "") > (list[existingIndex].etl_time ?? "")) {
      list[existingIndex] = report;
    }
    reportsByItem.set(itemId, list);
  }
  for (const list of reportsByItem.values()) {
    list.sort((a, b) => (datePart(a.reward_date) ?? "").localeCompare(datePart(b.reward_date) ?? ""));
  }
  const latestReportByItem = new Map<string, StarApiReport>();
  for (const [itemId, list] of reportsByItem) {
    const latest = list.at(-1);
    if (latest) latestReportByItem.set(itemId, latest);
  }
  const accountIdsByItem = new Map<string, Set<string>>();
  const materialIdByTaskAndAccount = new Map<string, string>();
  for (const item of materialsRaw) {
    const itemId = cleanId(item.item_id);
    const accountId = cleanId(item.aweme_id);
    const accountsForItem = accountIdsByItem.get(itemId) ?? new Set<string>();
    accountsForItem.add(accountId);
    accountIdsByItem.set(itemId, accountsForItem);
    materialIdByTaskAndAccount.set(`${cleanId(item.task_id)}:${accountId}`, itemId);
  }
  const taskMeta = new Map<string, StarApiTask | StarApiAssignedTask>([
    ...tasksRaw.map((item) => [cleanId(item.task_id), item] as const),
    ...assignedTasksRaw.map((item) => [cleanId(item.task_id), item] as const),
  ]);

  const groups: AccountGroup[] = [{
    id: "group-default",
    name: "默认账号组",
    description: "数据库账号默认归入此组；可在账号分组中单独调整取片目录",
    folder: "D:\\StarDataCenter\\groups\\default",
    filePattern: "*.mp4,*.mov",
    recursive: false,
    isDefault: true,
    createdAt: new Date().toISOString(),
  }];

  const seenAccountIds = new Set<string>();
  const accounts: Account[] = accountsRaw.map((account, index): Account | null => {
    const awemeId = cleanId(account.aweme_id);
    if (seenAccountIds.has(awemeId)) return null;
    seenAccountIds.add(awemeId);
    const assigned = assignedTasksRaw.filter((item) => cleanId(item.aweme_id) === awemeId);
    const ownedMaterials = materialsRaw.filter((item) => cleanId(item.aweme_id) === awemeId);
    const status: AccountStatus = "unknown";
    return {
      id: awemeId || `account-${account.id}`,
      name: account.nick_name?.trim() || `账号 ${awemeId || account.id}`,
      handle: awemeId ? `@${awemeId}` : "—",
      platform: "抖音" as const,
      status,
      loginBound: false,
      totalRevenue: null,
      totalViews: null,
      region: "—",
      groupId: "group-default",
      followers: account.follow_count,
      taskCount: new Set(assigned.map((item) => item.task_id)).size,
      materialCount: new Set(ownedMaterials.map((item) => item.item_id)).size,
      successRate: null,
      lastSync: account.gmt_modified,
      lastError: account.is_deleted ? "来源账号已标记为删除" : undefined,
      failedUploads: null,
      color: colors[index % colors.length],
    };
  }).filter((account): account is Account => Boolean(account && !account.id.startsWith("account-")));

  const validAccountIds = new Set(accounts.map((account) => account.id));
  const materials: Material[] = materialsRaw
    .filter((item) => validAccountIds.has(cleanId(item.aweme_id)))
    .map((item, index): Material | null => {
      const report = latestReportByItem.get(cleanId(item.item_id));
      const materialAccounts = Array.from(accountIdsByItem.get(cleanId(item.item_id)) ?? []).filter((id) => validAccountIds.has(id));
      if (!materialAccounts.length) return null;
      const title = item.title?.trim() || `素材 ${item.item_id}`;
      return {
        id: cleanId(item.item_id),
        title,
        code: cleanId(item.item_id),
        taskId: cleanId(item.task_id),
        taskName: taskMeta.get(cleanId(item.task_id))?.name || taskMeta.get(cleanId(item.task_id))?.drama_name || "—",
        accountIds: materialAccounts,
        type: null,
        duration: materialDuration(item.duration),
        uploads: 1,
        successRate: null,
        views: numeric(report?.views) ?? 0,
        revenue: numeric(report?.reward_amount) ?? 0,
        createdAt: item.publish_time,
        color: colors[index % colors.length],
      };
    }).filter((item): item is Material => Boolean(item));

  const taskIds = new Set<string>([
    ...assignedTasksRaw.map((item) => cleanId(item.task_id)),
    ...materials.map((item) => item.taskId),
  ]);
  const tasks: Task[] = Array.from(taskIds).map((taskId) => {
    const meta = taskMeta.get(taskId);
    const taskMaterials = materials.filter((item) => item.taskId === taskId);
    const taskAccounts = assignedTasksRaw.filter((item) => cleanId(item.task_id) === taskId).map((item) => cleanId(item.aweme_id));
    return {
      id: taskId,
      name: meta?.name?.trim() || meta?.drama_name?.trim() || `任务 ${taskId}`,
      status: taskMaterials.length ? "completed" : "queued",
      accountIds: Array.from(new Set([...taskAccounts, ...taskMaterials.flatMap((item) => item.accountIds)])),
      materialId: taskMaterials[0]?.id ?? "",
      createdAt: meta?.start_time ?? taskMaterials[0]?.createdAt ?? new Date().toISOString(),
    };
  });

  const revenueRecords: RevenueRecord[] = [];
  const validItemIds = new Set(materials.map((item) => item.id));
  for (const itemId of validItemIds) {
    const reports = reportsByItem.get(itemId);
    if (!reports?.length) continue;
    const candidates = assignedTasksRaw
      .filter((task) => Boolean(materialIdByTaskAndAccount.get(`${cleanId(task.task_id)}:${cleanId(task.aweme_id)}`) === itemId))
      .map((task) => cleanId(task.aweme_id))
      .filter((accountId) => validAccountIds.has(accountId));
    const itemAccounts = Array.from(accountIdsByItem.get(itemId) ?? []).filter((id) => validAccountIds.has(id));
    const inferredAccount = Array.from(new Set([...candidates, ...itemAccounts]));
    if (!inferredAccount.length) continue;

    // 日报字段是累计快照。第一条作为区间起点基线，之后每条只记录较前一日的增量。
    // 因此同一素材多日数据不会重复求和，且从任意日期筛选时仍能得到正确增量。
    let previousRevenue = 0;
    let previousPlays = 0;
    reports.forEach((report, index) => {
      const date = datePart(report.reward_date);
      if (!date) return;
      const revenue = numeric(report.reward_amount) ?? previousRevenue;
      const plays = numeric(report.views) ?? previousPlays;
      for (const accountId of inferredAccount) {
        revenueRecords.push({
          id: `${itemId}-${accountId}-${date}`,
          accountId,
          itemId,
          date,
          revenue: index === 0 ? Math.max(0, revenue) : Math.max(0, revenue - previousRevenue),
          plays: index === 0 ? Math.max(0, plays) : Math.max(0, plays - previousPlays),
        });
      }
      previousRevenue = revenue;
      previousPlays = plays;
    });
  }

  return { accounts, groups, materials, tasks, revenueRecords };
}

/** 仅加载账号目录；收益、素材和筛选结果由各自接口按需返回。 */
export function adaptStarDirectory(payload: StarDirectoryPayloadLocal): DatabaseDataset {
  const groups: AccountGroup[] = payload.groups ?? [{
    id: "group-default",
    name: "默认账号组",
    description: "数据库账号默认归入此组；可在账号分组中单独调整取片目录",
    folder: "D:\\StarDataCenter\\groups\\default",
    filePattern: "*.mp4,*.mov",
    recursive: false,
    isDefault: true,
    createdAt: new Date().toISOString(),
  }];
  const accounts: Account[] = payload.accounts.map((account, index) => ({
    id: account.id,
    name: account.name,
    handle: account.handle,
    platform: account.platform,
    status: account.status,
    loginBound: account.loginBound,
    avatarUrl: account.avatarUrl, signature: account.signature,
    followingCount: account.followingCount, totalFavorited: account.totalFavorited,
    profileUpdatedAt: account.profileUpdatedAt,
    region: account.region ?? "—",
    groupId: account.groupId ?? "group-default",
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
  }));
  return { accounts, groups, materials: [], tasks: [], revenueRecords: [] };
}
