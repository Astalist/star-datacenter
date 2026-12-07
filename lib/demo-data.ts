export type AccountStatus = "online" | "offline" | "limited" | "paused" | "error" | "unknown";
export type PresetRange = "today" | "7d" | "14d" | "30d";
export type DateRange = PresetRange | "custom";
export type Platform = "抖音" | "快手" | "视频号" | "小红书";

export interface DateWindow {
  preset: DateRange;
  start: string;
  end: string;
}

export interface AccountGroup {
  profileRoot?: string;
  uploadState?: string;
  uploadMessage?: string;
  uploadRequested?: boolean;
  pendingProfiles?: number;
  systemType?: 'default' | 'offline' | null;
  id: string;
  name: string;
  description: string;
  folder: string;
  filePattern: string;
  recursive: boolean;
  isDefault: boolean;
  createdAt: string;
}

export interface Account {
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
  region: string;
  groupId: string;
  totalRevenue: number | null;
  totalViews: number | null;
  followers: number | null;
  taskCount: number;
  materialCount: number;
  successRate: number | null;
  lastSync: string | null;
  lastError?: string;
  failedUploads: number | null;
  color: string;
}

export interface Task {
  id: string;
  name: string;
  status: "running" | "queued" | "completed" | "failed";
  accountIds: string[];
  materialId: string;
  createdAt: string;
}

export interface Material {
  id: string;
  title: string;
  code: string;
  taskId: string;
  taskName: string;
  accountIds: string[];
  type: "短视频" | "图文" | "直播切片" | null;
  duration: string;
  uploads: number | null;
  successRate: number | null;
  views: number | null;
  revenue: number | null;
  createdAt: string | null;
  color: string;
}

/** 账号每日收益的原始记录。收益页和素材页都通过它计算任意日期区间。 */
export interface RevenueRecord {
  id: string;
  accountId: string;
  itemId: string;
  date: string;
  revenue: number;
  plays: number;
}

export interface TrendPoint {
  date: string;
  revenue: number;
  plays: number;
}

export interface AppSettings {
  loginProfileRoot: string;
  scanServiceUrl: string;
  downloadDir: string;
  concurrency: number;
  uploadTimeout: number;
  retryLimit: number;
  retryInterval: number;
  autoRetry: boolean;
  sendCallback: boolean;
  callbackUrl: string;
  keepLocalFiles: boolean;
}

export interface AuditLog {
  id: string;
  action: string;
  target: string;
  time: string;
  tone: "success" | "warning";
}

export interface DatasetSnapshot {
  version: 1;
  exportedAt: string;
  accounts: Account[];
  groups: AccountGroup[];
  revenueRecords: RevenueRecord[];
  materials: Material[];
  tasks: Task[];
}

const accountRows: Array<[string, string, Platform, AccountStatus, string, number, number, string]> = [
  ["nova-01", "新星计划·林夏", "抖音", "online", "上海", 128400, 3260, "violet"],
  ["nova-02", "城市漫游指南", "抖音", "online", "杭州", 86400, 2440, "blue"],
  ["nova-03", "周末放映室", "视频号", "offline", "北京", 56200, 0, "rose"],
  ["nova-04", "小满的生活簿", "小红书", "online", "广州", 73400, 1985, "amber"],
  ["nova-05", "晚风研究所", "快手", "online", "成都", 117600, 2150, "emerald"],
  ["nova-06", "星河观察局", "抖音", "limited", "深圳", 45200, 0, "orange"],
  ["nova-07", "一只栗子呀", "小红书", "online", "南京", 98600, 1720, "pink"],
  ["nova-08", "今日灵感手册", "视频号", "online", "武汉", 68300, 1460, "cyan"],
  ["nova-09", "去野吧青年", "快手", "offline", "重庆", 32900, 0, "indigo"],
  ["nova-10", "轻量生活家", "抖音", "online", "苏州", 149200, 2840, "teal"],
  ["nova-11", "镜头里的远方", "抖音", "paused", "西安", 77100, 0, "slate"],
  ["nova-12", "有风的小院", "小红书", "online", "厦门", 41600, 1190, "lime"],
];

export const initialGroups: AccountGroup[] = [
  {
    id: "group-default",
    name: "默认账号组",
    description: "常规账号统一从这里读取待上传视频",
    folder: "D:\\StarDataCenter\\groups\\default",
    filePattern: "*.mp4,*.mov",
    recursive: false,
    isDefault: true,
    createdAt: dateAgo(45, 9),
  },
  {
    id: "group-night",
    name: "夜间内容专组",
    description: "夜间任务的账号从独立目录取片",
    folder: "D:\\StarDataCenter\\groups\\night",
    filePattern: "*.mp4",
    recursive: true,
    isDefault: false,
    createdAt: dateAgo(12, 14),
  },
  {
    id: "group-test",
    name: "新品测试组",
    description: "新品测试账号使用单独的测试素材目录",
    folder: "D:\\StarDataCenter\\groups\\new-product",
    filePattern: "*.mp4,*.mov,*.m4v",
    recursive: false,
    isDefault: false,
    createdAt: dateAgo(5, 11),
  },
];

export const accounts: Account[] = accountRows.map(([id, name, platform, status, region, followers, revenueToday, color], index) => ({
  id,
  name,
  handle: `@${name.replace(/[·｜]/g, "_")}`,
  platform,
  status,
  loginBound: false,
  totalRevenue: null,
  totalViews: null,
  region,
  groupId: index === 8 || index === 9 ? "group-night" : index === 10 ? "group-test" : "group-default",
  followers,
  taskCount: 3 + (index % 5),
  materialCount: 2 + (index % 4),
  successRate: status === "online" ? 96.2 + (index % 4) * 0.7 : status === "offline" ? 81.4 : status === "limited" ? 87.3 : 90.1,
  lastSync: dateAgo(index === 2 ? 1 : 0, 10 + (index % 4)),
  lastError: status === "offline" ? "登录凭证已失效，需要重新授权" : status === "limited" ? "平台接口限流，等待恢复后自动重试" : undefined,
  failedUploads: revenueToday === 0 ? 2 + (index % 3) : 0,
  color,
}));

const taskRows: Array<[string, string, Task["status"], string]> = [
  ["task-201", "晨间通勤计划", "completed", "mat-101"], ["task-202", "周末灵感补给", "queued", "mat-102"],
  ["task-203", "城市小店探访", "completed", "mat-103"], ["task-204", "秋日生活方式", "running", "mat-104"],
  ["task-205", "轻量生活清单", "completed", "mat-105"], ["task-206", "户外装备测评", "completed", "mat-106"],
  ["task-207", "城市夜游企划", "failed", "mat-107"], ["task-208", "断舍离记录", "completed", "mat-108"],
];

export const tasks: Task[] = taskRows.map(([id, name, status, materialId], index) => ({
  id,
  name,
  status,
  materialId,
  createdAt: dateAgo(index + 1, 9 + (index % 6)),
  accountIds: accounts.filter((_, accountIndex) => (accountIndex + index) % 3 !== 0).map((account) => account.id),
}));

const materialRows: Array<[string, string, string, string, Material["type"], string, number, number, number, number, string]> = [
  ["mat-101", "城市醒来之前", "CITY-AM-17", "晨间通勤计划", "短视频", "00:42", 8, 98.4, 682400, 12680, "violet"],
  ["mat-102", "周末去哪儿｜杭州篇", "WEEKEND-HZ", "周末灵感补给", "短视频", "01:08", 6, 96.2, 484100, 9280, "blue"],
  ["mat-103", "小城咖啡地图", "COFFEE-03", "城市小店探访", "图文", "—", 5, 100, 293600, 7150, "amber"],
  ["mat-104", "把秋天装进通勤包", "AUTUMN-BAG", "秋日生活方式", "短视频", "00:36", 7, 94.7, 386200, 6640, "rose"],
  ["mat-105", "五分钟晚餐", "DINNER-5MIN", "轻量生活清单", "短视频", "00:55", 6, 92.8, 219800, 4930, "emerald"],
  ["mat-106", "周末露营装备复盘", "CAMP-GEAR", "户外装备测评", "直播切片", "01:34", 4, 88.1, 146900, 3610, "cyan"],
  ["mat-107", "一个人的城市夜游", "NIGHT-CITY", "城市夜游企划", "图文", "—", 5, 97.5, 324700, 5840, "indigo"],
  ["mat-108", "搬家断舍离记录", "MOVE-LIGHT", "断舍离记录", "短视频", "00:48", 3, 91.6, 112300, 2680, "orange"],
];

export const materials: Material[] = materialRows.map(([id, title, code, taskName, type, duration, uploads, successRate, views, revenue, color], index) => ({
  id,
  title,
  code,
  taskName,
  type,
  duration,
  uploads,
  successRate,
  views,
  revenue,
  taskId: tasks[index].id,
  accountIds: tasks[index].accountIds,
  createdAt: dateAgo(index + 2, 11),
  color,
}));

export const trends: TrendPoint[] = Array.from({ length: 90 }, (_, index) => {
  const date = new Date();
  date.setDate(date.getDate() - (89 - index));
  const wave = Math.sin(index / 4.2) * 1260 + Math.cos(index / 8) * 720;
  return {
    date: toDateKey(date),
    revenue: Math.round(17800 + index * 31 + wave + (index % 7 === 0 ? 2100 : 0)),
    plays: 930000 + index * 1150 + Math.round(wave * 21),
  };
});

export const revenueRecords: RevenueRecord[] = trends.flatMap((point, dayIndex) => {
  const weights = accounts.map((account, accountIndex) => 1.1 + (accountIndex % 5) * 0.11 + ((dayIndex + accountIndex * 3) % 7) * 0.035);
  const totalWeight = weights.reduce((sum, value) => sum + value, 0);
  let allocated = 0;
  return accounts.map((account, accountIndex) => {
    const isLast = accountIndex === accounts.length - 1;
    const revenue = isLast ? Math.max(0, point.revenue - allocated) : Math.round(point.revenue * weights[accountIndex] / totalWeight);
    allocated += revenue;
    return {
      id: `${point.date}-${account.id}`,
      accountId: account.id,
      itemId: `${point.date}-${account.id}`,
      date: point.date,
      revenue,
      plays: Math.round(point.plays * weights[accountIndex] / totalWeight),
    };
  });
});

export const initialSettings: AppSettings = {
  loginProfileRoot: "",
  scanServiceUrl: "http://127.0.0.1:18765",
  downloadDir: "D:\\StarDataCenter\\downloads",
  concurrency: 4,
  uploadTimeout: 180,
  retryLimit: 3,
  retryInterval: 15,
  autoRetry: true,
  sendCallback: true,
  callbackUrl: "https://api.example.com/star/callback",
  keepLocalFiles: true,
};

export const logs: AuditLog[] = [
  { id: "log-1", action: "账号轮询", target: "12 个账号", time: dateAgo(0, 10), tone: "success" },
  { id: "log-2", action: "账号重新授权", target: "默认账号组 · 2 个账号", time: dateAgo(0, 9), tone: "success" },
  { id: "log-3", action: "登录失效", target: "周末放映室", time: dateAgo(1, 21), tone: "warning" },
  { id: "log-4", action: "收益数据同步", target: "全部在线账号", time: dateAgo(1, 6), tone: "success" },
];

export const rangeLabels: Record<PresetRange, string> = {
  today: "今日",
  "7d": "近 7 天",
  "14d": "近 14 天",
  "30d": "近 30 天",
};

export function dateAgo(days: number, hour = 10) {
  const date = new Date();
  date.setDate(date.getDate() - days);
  date.setHours(hour, 0, 0, 0);
  return date.toISOString();
}

export function toDateKey(date: Date) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function makeDateWindow(range: PresetRange): DateWindow {
  const end = new Date();
  const start = new Date();
  const offset = range === "today" ? 0 : range === "7d" ? 6 : range === "14d" ? 13 : 29;
  start.setDate(start.getDate() - offset);
  return { preset: range, start: toDateKey(start), end: toDateKey(end) };
}

export function normalizeWindow(window: DateWindow): DateWindow {
  if (window.start <= window.end) return window;
  return { ...window, start: window.end, end: window.start };
}

export function dateWindowLabel(window: DateWindow) {
  if (window.preset !== "custom") return rangeLabels[window.preset];
  return `${window.start.replaceAll("-", "/")} - ${window.end.replaceAll("-", "/")}`;
}

export function rangeDays(window: DateWindow) {
  const start = new Date(`${window.start}T00:00:00`);
  const end = new Date(`${window.end}T00:00:00`);
  return Math.max(1, Math.round((end.getTime() - start.getTime()) / 86_400_000) + 1);
}

export function recordsInWindow(records: RevenueRecord[], window: DateWindow) {
  return records.filter((record) => record.date >= window.start && record.date <= window.end);
}

export function accountRevenue(accountId: string, window: DateWindow, records: RevenueRecord[]) {
  return recordsInWindow(records, window).reduce((result, record) => {
    if (record.accountId !== accountId) return result;
    result.revenue += record.revenue;
    result.plays += record.plays;
    return result;
  }, { revenue: 0, plays: 0 });
}

export function aggregateTrend(records: RevenueRecord[], window: DateWindow): TrendPoint[] {
  const grouped = new Map<string, TrendPoint>();
  for (const record of recordsInWindow(records, window)) {
    const point = grouped.get(record.date) ?? { date: record.date, revenue: 0, plays: 0 };
    point.revenue += record.revenue;
    point.plays += record.plays;
    grouped.set(record.date, point);
  }
  return Array.from(grouped.values()).sort((a, b) => a.date.localeCompare(b.date));
}

export function itemRevenue(itemId: string, window: DateWindow, records: RevenueRecord[]) {
  return recordsInWindow(records, window).reduce((result, record) => {
    if (record.itemId !== itemId) return result;
    result.revenue += record.revenue;
    result.plays += record.plays;
    return result;
  }, { revenue: 0, plays: 0 });
}
