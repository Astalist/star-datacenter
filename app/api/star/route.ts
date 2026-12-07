import { readGroups } from "@/lib/account-groups";
import { loginError, requireSameOrigin } from "@/lib/account-login";
import type { RowDataPacket } from "mysql2/promise";
import { queryRows } from "@/lib/mysql";
import type { AccountStatus, Platform } from "@/lib/demo-data";
import type { StarDirectoryAccount, StarMaterialResult, StarWindow } from "@/lib/star-api";
import { readAuditSnapshot } from "@/lib/upload-audit";
import { cachedStarResponse, invalidateStarServerCache } from "@/lib/star-server-cache";
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
interface Row extends RowDataPacket { [key: string]: any }
class InvalidQuery extends Error {}
const n = (value: unknown) => Number(value ?? 0);
const nullable = (value: unknown) => value == null ? null : Number(value);
const statuses = new Set(["online", "offline", "limited", "paused", "error", "unknown"]);
const statusSql = "CASE WHEN a.account_status IN ('online','offline','limited','paused','error','unknown') THEN a.account_status ELSE 'unknown' END";
const base = () => ({ ok: true as const, source: "mydb" as const, generatedAt: new Date().toISOString() });
function integer(value: string | null, fallback: number, min: number, max: number) {
  const parsed = Number.parseInt(value ?? "", 10);
  return Number.isFinite(parsed) ? Math.min(max, Math.max(min, parsed)) : fallback;
}
function parseDate(value: string | null, fallback: string) {
  if (!value) return fallback;
  const date = new Date(`${value}T00:00:00Z`);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || Number.isNaN(date.getTime()) || date.toISOString().slice(0, 10) !== value) throw new InvalidQuery("日期无效，应为 YYYY-MM-DD");
  return value;
}
function shift(date: string, days: number) {
  const value = new Date(`${date}T00:00:00Z`);
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}
async function bounds(): Promise<StarWindow | null> {
  const [row] = await queryRows<Row>("SELECT MIN(stat_date) first, MAX(stat_date) last FROM account_day_details WHERE is_baseline=0");
  return row?.first ? { start: row.first, end: row.last } : null;
}
// Aggregate the same daily increments as account/material pages; names are metadata.
const dramaDailyCte = `WITH relevant_tasks AS (
  SELECT DISTINCT task_id FROM star_drama_task_account_day WHERE stat_date BETWEEN ? AND ?
), task_names AS (
  SELECT d.task_id,IF(COUNT(DISTINCT d.drama_name)=1,MAX(d.drama_name),NULL) drama_name
  FROM relevant_tasks r JOIN star_drama_live_item d ON d.task_id=r.task_id GROUP BY d.task_id
), drama_daily AS (
  SELECT d.*,COALESCE(t.drama_name,m.drama_name) drama_name
  FROM star_drama_task_account_day d
  LEFT JOIN task_names t ON t.task_id=d.task_id
  LEFT JOIN star_drama_task_map m ON m.task_id=d.task_id
  WHERE d.stat_date BETWEEN ? AND ?
)`;
function requestedWindow(params: URLSearchParams, range: StarWindow): StarWindow {
  const a = parseDate(params.get("start"), range.end), b = parseDate(params.get("end"), range.end);
  const result = { start: a < b ? a : b, end: a < b ? b : a };
  if (result.start < range.start || result.end > range.end) throw new InvalidQuery(`当前可查询日期为 ${range.start} 至 ${range.end}`);
  return result;
}
// Account identity and business metrics come from account_info, independently of browser authorization.
// Stored profile metadata remains readable even when an account has never been scanned locally.
const nicknameSql = "COALESCE(NULLIF(profile.nickname,''),NULLIF(historical_profile.nick_name,''))";
const storedProfileJoin = `LEFT JOIN (
  SELECT aweme_id,nick_name,head_img_url,account_signature,gmt_modified,
    ROW_NUMBER() OVER(PARTITION BY aweme_id ORDER BY gmt_modified DESC,id DESC) metadata_rank
  FROM star_account_info
) historical_profile ON historical_profile.aweme_id=a.account_id AND historical_profile.metadata_rank=1`;
const profileColumnsSql = `${nicknameSql} nickname,
  COALESCE(NULLIF(profile.avatar_url,''),NULLIF(historical_profile.head_img_url,'')) avatar_url,
  COALESCE(profile.signature,historical_profile.account_signature) signature,
  profile.region,profile.following_count,profile.total_favorited,
  COALESCE(profile.collected_at,historical_profile.gmt_modified) profile_updated_at`;
const directorySql = `SELECT a.*,g.group_key,COALESCE(m.material_count,0) material_count,
  ${profileColumnsSql},
  EXISTS(SELECT 1 FROM account_login_binding b WHERE b.account_id=a.account_id AND b.enabled=1) login_bound,
  CASE WHEN e.status<>'online' THEN e.message END last_error,e.observed_at status_updated_at
  FROM account_info a
  LEFT JOIN account_upload_group g ON g.id=a.account_group AND g.deleted=0
  LEFT JOIN account_profile profile ON profile.account_id=a.account_id
  ${storedProfileJoin}
  LEFT JOIN (SELECT account_id,COUNT(DISTINCT material_id) material_count FROM material_day_details GROUP BY account_id) m ON m.account_id=a.account_id
  LEFT JOIN account_status_event e ON e.id=(SELECT id FROM account_status_event WHERE account_id=a.account_id AND applied=1 ORDER BY observed_at DESC,id DESC LIMIT 1)`;
function mapDirectory(row: Row): StarDirectoryAccount {
  return { id: row.account_id, groupId: row.group_key || "group-default", name: row.nickname || ("账号 " + row.account_id), handle: row.account_id, platform: (row.platform ?? "—") as Platform,
    avatarUrl: row.avatar_url || null, signature: row.signature ?? null, region: row.region || "—",
    followingCount: nullable(row.following_count), totalFavorited: nullable(row.total_favorited),
    profileUpdatedAt: row.profile_updated_at ? row.profile_updated_at.replace(" ", "T") + "Z" : null,
    status: (statuses.has(row.account_status) ? row.account_status : "unknown") as AccountStatus,
    loginBound: Number(row.login_bound) === 1,
    totalRevenue: nullable(row.total_revenue), totalViews: nullable(row.total_views),
    followers: nullable(row.total_follows), taskCount: n(row.total_tasks), materialCount: n(row.material_count),
    lastSync: row.status_updated_at ? row.status_updated_at.replace(" ", "T") + "Z" : null, lastError: row.last_error || null };
}
async function directory(range: StarWindow | null) {
  const [rows, counts] = await Promise.all([
    queryRows<Row>(`${directorySql} ORDER BY a.account_id`),
    queryRows<Row>("SELECT COUNT(*) reports,COUNT(DISTINCT material_id) materials,COUNT(DISTINCT task_id) tasks FROM material_day_details"),
  ]);
  return { ...base(), section: "directory", groups: await readGroups(), windowBounds: range, dramaWindowBounds: range,
    counts: { accounts: rows.length, tasks: n(counts[0]?.tasks), awemeTasks: rows.reduce((sum, a) => sum + n(a.total_tasks), 0), materials: n(counts[0]?.materials), reports: n(counts[0]?.reports) }, accounts: rows.map(mapDirectory) };
}
async function overview(range: StarWindow, days: number) {
  const window = { start: [range.start, shift(range.end, 1 - days)].sort().at(-1)!, end: range.end };
  const [totals, points, states, counts] = await Promise.all([
    queryRows<Row>("SELECT SUM(total_revenue) revenue,SUM(total_views) plays FROM account_info"),
    queryRows<Row>("SELECT stat_date date,SUM(revenue) revenue,SUM(views) plays FROM account_day_details FORCE INDEX(idx_account_period_cover) WHERE stat_date BETWEEN ? AND ? AND is_baseline=0 GROUP BY stat_date ORDER BY stat_date", [window.start, window.end]),
    queryRows<Row>(`SELECT ${statusSql} status,COUNT(*) count FROM account_info a GROUP BY status`),
    queryRows<Row>("SELECT COUNT(DISTINCT material_id) materials,COUNT(DISTINCT task_id) tasks FROM material_day_details"),
  ]);
  const byDate = new Map(points.map(p => [p.date, p]));
  const trend = [];
  for (let date = window.start; date <= window.end; date = shift(date, 1)) {
    const p = byDate.get(date);
    trend.push({ date, revenue: n(p?.revenue), plays: n(p?.plays) });
  }
  const count = (status: string) => n(states.find(s => s.status === status)?.count);
  return { ...base(), section: "overview", window, stats: {
    revenue: nullable(totals[0]?.revenue), plays: nullable(totals[0]?.plays),
    periodRevenue: Number(trend.reduce((sum, p) => sum + p.revenue, 0).toFixed(3)), periodPlays: trend.reduce((sum, p) => sum + p.plays, 0), dailyRevenue: trend.at(-1)?.revenue ?? 0,
    totalAccounts: states.reduce((sum, s) => sum + n(s.count), 0), onlineAccounts: count("online"), offlineAccounts: count("offline"), limitedAccounts: count("limited"), pausedAccounts: count("paused"), errorAccounts: count("error"), unknownAccounts: count("unknown"), materialCount: n(counts[0]?.materials), taskCount: n(counts[0]?.tasks),
  }, trend };
}
function pageOptions(params: URLSearchParams) {
  return { page: integer(params.get("page"), 1, 1, 100000), pageSize: integer(params.get("pageSize"), 25, 10, 50) };
}
function pagination(total: number, page: number, pageSize: number) {
  return { total, page, pageSize, pageCount: Math.max(1, Math.ceil(total / pageSize)) };
}
async function accounts(params: URLSearchParams, window: StarWindow) {
  const q = (params.get("q") ?? "").trim().slice(0, 100), platform = params.get("platform") ?? "全部平台", status = params.get("status") ?? "全部状态";
  const { page, pageSize } = pageOptions(params);
  // 新表金额已是元且已做差；直接 SUM，不再 /1000 或取历史 MAX。
  const cte = `WITH period AS (SELECT account_id,SUM(revenue) revenue,SUM(views) plays FROM account_day_details FORCE INDEX(idx_account_period_cover) WHERE stat_date BETWEEN ? AND ? AND is_baseline=0 GROUP BY account_id),
    filtered AS (SELECT a.*,g.group_key,${statusSql} normalized_status,EXISTS(SELECT 1 FROM account_login_binding b WHERE b.account_id=a.account_id AND b.enabled=1) login_bound,
      ${profileColumnsSql},
      p.account_id IS NOT NULL has_period_data,
      p.revenue period_revenue,p.plays period_plays
      FROM account_info a LEFT JOIN period p ON p.account_id=a.account_id
      LEFT JOIN account_profile profile ON profile.account_id=a.account_id
      ${storedProfileJoin}
      LEFT JOIN account_upload_group g ON g.id=a.account_group AND g.deleted=0
      WHERE (?='' OR a.account_id LIKE ? OR ${nicknameSql} LIKE ?) AND (?='全部平台' OR a.platform=?) AND (?='全部状态' OR ${statusSql}=?))`;
  const args = [window.start, window.end, q, `%${q}%`, `%${q}%`, platform, platform, status, status];
  const sort = params.get("sort") === "followers" ? "total_follows" : params.get("sort") === "plays" ? "period_plays" : "period_revenue";
  const rows = await queryRows<Row>(`${cte} SELECT *,COUNT(*) OVER() total,SUM(period_revenue) OVER() revenue,SUM(period_plays) OVER() plays,SUM(normalized_status='online') OVER() online,SUM(normalized_status='offline') OVER() offline,SUM(normalized_status='unknown') OVER() unknown FROM filtered ORDER BY ${sort} DESC,account_id LIMIT ? OFFSET ?`, [...args, pageSize, (page - 1) * pageSize]);
  let sum = rows[0];
  if (!sum) [sum] = await queryRows<Row>(`${cte} SELECT COUNT(*) total,SUM(period_revenue) revenue,SUM(period_plays) plays,SUM(normalized_status='online') online,SUM(normalized_status='offline') offline,SUM(normalized_status='unknown') unknown FROM filtered`, args);
  const counts = rows.length ? await queryRows<Row>(`SELECT account_id,COUNT(DISTINCT material_id) material_count FROM material_day_details WHERE account_id IN (${rows.map(() => "?").join(",")}) GROUP BY account_id`, rows.map(r => r.account_id)) : [];
  const materialCounts = new Map(counts.map(r => [r.account_id, r.material_count]));
  rows.forEach(r => { r.material_count = materialCounts.get(r.account_id) ?? 0; });
  return { ...base(), section: "accounts", window, pagination: pagination(n(sum.total), page, pageSize), metrics: { revenue: nullable(sum.revenue), plays: nullable(sum.plays), onlineAccounts: n(sum.online), offlineAccounts: n(sum.offline), unknownAccounts: n(sum.unknown), totalAccounts: n(sum.total) },
    accounts: rows.map(row => ({ ...mapDirectory(row), hasPeriodData: Number(row.has_period_data) === 1, periodRevenue: nullable(row.period_revenue), periodPlays: nullable(row.period_plays) })) };
}
async function materials(params: URLSearchParams, window: StarWindow) {
  const q = (params.get("q") ?? "").trim().slice(0, 100), type = params.get("type") ?? "全部类型";
  const { page, pageSize } = pageOptions(params);
  const sort = params.get("sort") === "plays" ? "period_plays" : "period_revenue";
  // Restrict aggregation to observed, non-baseline rows in the selected date range.
  // This lets MySQL seek by stat_date instead of scanning all historical materials.
  const searchFilter = q ? " AND (material_id LIKE ? OR task_id LIKE ? OR account_id LIKE ?)" : "";
  const where = `stat_date BETWEEN ? AND ? AND is_baseline=0${searchFilter} AND (? IN ('全部类型','unknown'))`;
  const sums = `IF(COUNT(cumulative_revenue)=0,NULL,SUM(COALESCE(revenue,0))) period_revenue,
    IF(COUNT(cumulative_views)=0,NULL,SUM(COALESCE(views,0))) period_plays`;
  const args = q ? [window.start, window.end, `%${q}%`, `%${q}%`, `%${q}%`, type] : [window.start, window.end, type];
  const exactAccount = /^\d{1,64}$/.test(q) && (await queryRows<Row>("SELECT account_id FROM account_info WHERE account_id=?", [q])).length > 0;
  const source = exactAccount ? "material_day_details FORCE INDEX(idx_material_account)" : q ? "material_day_details FORCE INDEX(idx_material_date)" : "material_day_details FORCE INDEX(idx_material_period_cover)";
  const queryWhere = exactAccount ? "account_id=? AND stat_date BETWEEN ? AND ? AND is_baseline=0 AND (? IN ('全部类型','unknown'))" : where;
  const queryArgs = exactAccount ? [q, window.start, window.end, type] : args;
  const pageRowsWithSummary = await queryRows<Row>(`WITH grouped AS (
      SELECT material_id,${sums} FROM ${source} WHERE ${queryWhere} GROUP BY material_id
    ), totals AS (
      SELECT COUNT(*) total,SUM(period_revenue) period_revenue,SUM(period_plays) period_plays FROM grouped
    ), page_rows AS (
      SELECT material_id,period_revenue,period_plays FROM grouped ORDER BY ${sort} DESC,material_id LIMIT ? OFFSET ?
    )
    SELECT page_rows.material_id,page_rows.period_revenue,page_rows.period_plays,
      totals.total,totals.period_revenue total_revenue,totals.period_plays total_plays
    FROM totals LEFT JOIN page_rows ON TRUE ORDER BY page_rows.${sort} DESC,page_rows.material_id`, [...queryArgs, pageSize, (page - 1) * pageSize]);
  const summaryRow = pageRowsWithSummary[0];
  const rows = pageRowsWithSummary.filter(row => row.material_id !== null);
  const sumRevenue = summaryRow?.total_revenue, sumPlays = summaryRow?.total_plays;
  const meta = rows.length ? await queryRows<Row>(`SELECT m.material_id,MAX(m.account_id) account_id,MAX(m.task_id) task_id,
    MAX(d.title) title,MAX(d.task_name) task_name,MAX(d.published_at) published_at
    FROM material_day_details m LEFT JOIN star_drama_live_item d ON d.account_id=m.account_id AND d.item_id=m.material_id
    WHERE m.material_id IN (${rows.map(() => "?").join(",")}) AND m.stat_date<=? GROUP BY m.material_id`, [...rows.map(r => r.material_id), window.end]) : [];
  const byId = new Map(meta.map(r => [r.material_id, r]));
  return { ...base(), section: "materials", window, pagination: pagination(n(summaryRow?.total), page, pageSize), metrics: { revenue: nullable(sumRevenue), plays: nullable(sumPlays), linkedAccounts: new Set(meta.map(r => r.account_id)).size },
    materials: rows.map((row): StarMaterialResult => {
      const m = byId.get(row.material_id)!;
      return { id: row.material_id, title: m.title || "—", code: row.material_id, taskId: m.task_id, taskName: m.task_name || "—", accountIds: [m.account_id], type: null, duration: "—", uploads: null, successRate: null, createdAt: m.published_at || null, views: nullable(row.period_plays), revenue: nullable(row.period_revenue), periodRevenue: nullable(row.period_revenue), periodPlays: nullable(row.period_plays) };
    }) };
}

async function dramas(params: URLSearchParams, window: StarWindow) {
  const q = (params.get("q") ?? "").trim().slice(0, 100);
  const { page, pageSize } = pageOptions(params);
  const rows = await queryRows<Row>(`${dramaDailyCte}, drama_period AS (
      SELECT d.drama_name,COUNT(DISTINCT d.task_id) task_count,COUNT(DISTINCT d.account_id) account_count,
        SUM(d.revenue) revenue,SUM(d.views) plays
      FROM drama_daily d
      GROUP BY d.drama_name
    )
    SELECT drama_name,account_count,task_count,revenue,plays,
      COUNT(*) OVER() total,SUM(revenue) OVER() all_revenue,SUM(plays) OVER() all_plays,
      SUM(IF(drama_name IS NULL,revenue,0)) OVER() unknown_revenue,
      SUM(IF(drama_name IS NULL,task_count,0)) OVER() unknown_tasks
    FROM drama_period WHERE (?='' OR drama_name LIKE ? OR (drama_name IS NULL AND ?='剧名待补'))
    ORDER BY (drama_name IS NULL) DESC,revenue DESC,drama_name LIMIT ? OFFSET ?`,
    [window.start, window.end, window.start, window.end, q, `%${q}%`, q, pageSize, (page - 1) * pageSize]);
  let summary = rows[0];
  if (!summary) {
    [summary] = await queryRows<Row>(`${dramaDailyCte}, drama_period AS (
      SELECT d.drama_name,COUNT(DISTINCT d.task_id) task_count,SUM(d.revenue) revenue,SUM(d.views) plays
      FROM drama_daily d GROUP BY d.drama_name
    ) SELECT COUNT(*) total,SUM(revenue) all_revenue,SUM(plays) all_plays,
      SUM(IF(drama_name IS NULL,revenue,0)) unknown_revenue,SUM(IF(drama_name IS NULL,task_count,0)) unknown_tasks
      FROM drama_period WHERE (?='' OR drama_name LIKE ? OR (drama_name IS NULL AND ?='剧名待补'))`,
      [window.start, window.end, window.start, window.end, q, `%${q}%`, q]);
  }
  const [collection] = await queryRows<Row>(`SELECT r.run_id,r.status,r.started_at,r.finished_at,r.eligible_accounts,r.requested_accounts,r.request_count,
    TIMESTAMPDIFF(SECOND,r.started_at,r.finished_at) duration_seconds,
    (SELECT COUNT(DISTINCT ar.account_id) FROM star_drama_live_account_run ar
      JOIN star_drama_live_run rr ON rr.run_id=ar.run_id JOIN account_login_binding b ON b.account_id=ar.account_id AND b.enabled=1
      WHERE ar.status='complete' AND ((r.mode='weekly_full' AND rr.run_id=r.run_id)
        OR (r.mode='hourly' AND rr.published_through=r.published_through AND rr.mode='hourly'))) successful_accounts,
    (SELECT COUNT(*) FROM star_drama_live_account_run ar WHERE ar.run_id=r.run_id AND ar.status IN ('complete','partial')) completed_accounts
    FROM star_drama_live_run r ORDER BY r.started_at DESC LIMIT 1`);
  const accountIssues = collection ? await queryRows<Row>(`SELECT ar.account_id,p.nickname,ar.status,ar.error_code
    FROM star_drama_live_account_run ar LEFT JOIN account_profile p ON p.account_id=ar.account_id
    WHERE ar.run_id=? AND ar.status IN ('failed','partial') ORDER BY ar.account_id`, [collection.run_id]) : [];
  return { ...base(), section: "dramas", window, pagination: pagination(n(summary?.total), page, pageSize),
    collection: collection ? { status: collection.status, startedAt: collection.started_at,
      finishedAt: collection.finished_at, eligibleAccounts: n(collection.eligible_accounts),
      requestedAccounts: n(collection.requested_accounts), completedAccounts: n(collection.completed_accounts),
      successfulAccounts: n(collection.successful_accounts), requestCount: n(collection.request_count),
      durationSeconds: nullable(collection.duration_seconds),
      failedAccounts: accountIssues.filter(row => row.status === 'failed').map(row => ({ id: row.account_id, name: row.nickname || row.account_id, errorCode: row.error_code })),
      partialAccounts: accountIssues.filter(row => row.status === 'partial').map(row => ({ id: row.account_id, name: row.nickname || row.account_id, errorCode: row.error_code })) } : null,
    metrics: { revenue: nullable(summary?.all_revenue), plays: nullable(summary?.all_plays), unknownRevenue: nullable(summary?.unknown_revenue), unknownTasks: n(summary?.unknown_tasks) },
    dramas: rows.map(row => ({ id: row.drama_name ?? "__unknown__", name: row.drama_name ?? "剧名待补",
      taskCount: n(row.task_count), accountCount: n(row.account_count), revenue: nullable(row.revenue), plays: nullable(row.plays) })) };
}

async function dramaAccounts(params: URLSearchParams, window: StarWindow) {
  const dramaId = (params.get("dramaId") ?? "").trim();
  if (!dramaId || dramaId.length > 255) throw new InvalidQuery("缺少或无效的剧名");
  const unknown = dramaId === "__unknown__";
  const rows = await queryRows<Row>(`${dramaDailyCte} SELECT d.account_id,COUNT(DISTINCT d.task_id) task_count,
      SUM(d.revenue) revenue,SUM(d.views) plays
    FROM drama_daily d
    WHERE ${unknown ? "d.drama_name IS NULL" : "d.drama_name=?"}
    GROUP BY d.account_id ORDER BY revenue DESC,d.account_id`,
    unknown ? [window.start, window.end, window.start, window.end] : [window.start, window.end, window.start, window.end, dramaId]);
  return { ...base(), section: "drama-accounts", window, dramaId,
    accounts: rows.map(row => ({ id: row.account_id, taskCount: n(row.task_count), revenue: nullable(row.revenue), plays: nullable(row.plays) })) };
}

async function accountDetail(params: URLSearchParams, window: StarWindow, contributions: boolean) {
  const accountId = (params.get("accountId") ?? "").trim();
  if (!accountId || accountId.length > 64) throw new InvalidQuery("缺少或无效的账号 ID");
  if (contributions) {
    const [coverage] = await queryRows<Row>("SELECT COUNT(*) records_count,COUNT(revenue) revenue_count FROM account_day_details WHERE account_id=? AND stat_date BETWEEN ? AND ? AND is_baseline=0", [accountId, window.start, window.end]);
    const rows = await queryRows<Row>(`SELECT p.*,d.title,d.task_name,d.published_at FROM (
      SELECT material_id,task_id,SUM(revenue) revenue,SUM(views) plays FROM account_day_details
      WHERE account_id=? AND stat_date BETWEEN ? AND ? AND is_baseline=0 GROUP BY material_id,task_id HAVING SUM(revenue)<>0
    ) p LEFT JOIN star_drama_live_item d ON d.account_id=? AND d.item_id=p.material_id
      ORDER BY revenue DESC,material_id`, [accountId, window.start, window.end, accountId]);
    return { ...base(), section: "account-contributions", window, accountId, hasRecords: n(coverage?.records_count) > 0, hasRevenueData: n(coverage?.revenue_count) > 0, contributions: rows.map(r => ({ id: r.material_id, code: r.material_id, title: r.title || "—", taskId: r.task_id, taskName: r.task_name || "—", duration: "—", publishTime: r.published_at || null, revenue: nullable(r.revenue), plays: nullable(r.plays) })) };
  }
  const [row] = await queryRows<Row>("SELECT COUNT(*) records_count,SUM(revenue) revenue,SUM(views) plays FROM account_day_details WHERE account_id=? AND stat_date BETWEEN ? AND ? AND is_baseline=0", [accountId, window.start, window.end]);
  return { ...base(), section: "account-detail", window, accountId, hasRecords: n(row?.records_count) > 0, revenue: nullable(row?.revenue), plays: nullable(row?.plays) };
}

async function uploadAudit(params: URLSearchParams, window: StarWindow) {
  const accountId = (params.get("accountId") ?? "").trim();
  const snapshot = await readAuditSnapshot();
  const rows = snapshot.filter(row => row.stat_date >= window.start && row.stat_date <= window.end &&
    (!accountId || row.account_id === accountId))
    .sort((a, b) => b.stat_date.localeCompare(a.stat_date) || a.account_id.localeCompare(b.account_id));
  const sum = (field: keyof typeof rows[number]) => rows.reduce((total, row) => total + Number(row[field] ?? 0), 0);
  const uploaded = sum("uploaded_count");
  return { ...base(), section: "upload-audit", window,
    summary: { uploadedCount: uploaded, normalCount: sum("normal_count"),
      reviewingCount: sum("reviewing_count"), rejectedCount: sum("rejected_count"),
      reducedCount: sum("reduced_count"), privateCount: sum("private_count"),
      deletedCount: sum("deleted_count"), pendingCount: sum("pending_count"),
      accounts: new Set(rows.map(row => row.account_id)).size,
      passRate: uploaded ? sum("normal_count") / uploaded : null,
      checkedAt: rows.map(row => row.checked_at).sort().at(-1) ?? null,
      finalRows: rows.filter(row => Number(row.is_final) === 1).length },
    rows: rows.map(row => ({ date: row.stat_date, accountId: row.account_id,
      uploaded: row.uploaded_count, normal: row.normal_count, reviewing: row.reviewing_count,
      rejected: row.rejected_count, reduced: row.reduced_count, private: row.private_count,
      deleted: row.deleted_count, pending: row.pending_count, passRate: row.pass_rate,
      checkedAt: row.checked_at, finalizedAt: row.finalized_at,
      isFinal: Number(row.is_final) === 1, errorCode: row.error_code })) };
}
export async function GET(request: Request) {
  try {
    const params = new URL(request.url).searchParams;
    const section = params.get("section") ?? "directory";
    const result = await cachedStarResponse("drama-daily-v4:" + params.toString(), section, async () => {
      if (section === "upload-audit") {
        const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai" }).format(new Date());
        const start = parseDate(params.get("start"), shift(today, -13));
        const end = parseDate(params.get("end"), today);
        const window = requestedWindow(new URLSearchParams({ start, end }), { start, end });
        return uploadAudit(params, window);
      }
      if (section === "dramas" || section === "drama-accounts") {
        const range = await bounds();
        if (!range) throw new InvalidQuery("数据库中暂无非基线日报");
        const window = requestedWindow(params, range);
        return section === "dramas" ? dramas(params, window) : dramaAccounts(params, window);
      }
      const range = await bounds();
      if (section === "directory") return directory(range);
      if (!range) throw new InvalidQuery("数据库中暂无非基线日报");
      if (section === "overview") return overview(range, integer(params.get("days"), 14, 7, 30));
      const window = requestedWindow(params, range);
      if (section === "accounts") return accounts(params, window);
      if (section === "materials") return materials(params, window);
      if (section === "account-contributions" || section === "account-detail") return accountDetail(params, window, section === "account-contributions");
      throw new InvalidQuery("未知查询页面");
    });
    return Response.json(result, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    if (error instanceof InvalidQuery) return Response.json({ ok: false, error: error.message }, { status: error.message === "数据库中暂无非基线日报" ? 503 : 400 });
    console.error("Star database query failed", error instanceof Error ? error.message : "unknown");
    return Response.json({ ok: false, error: "数据库查询失败，请检查服务日志" }, { status: 503 });
  }
}

export async function POST(request: Request) {
  try {
    requireSameOrigin(request);
    invalidateStarServerCache();
    return Response.json({ ok: true });
  } catch (error) { return loginError(error); }
}
