import { readFile } from "node:fs/promises";
import path from "node:path";
import mysql from "mysql2/promise";

const root = path.resolve(import.meta.dirname, "..");
const env = Object.fromEntries((await readFile(path.join(root, ".env.local"), "utf8"))
  .split(/\r?\n/).filter(line => /^[A-Z_]+=/.test(line))
  .map(line => { const split = line.indexOf("="); return [line.slice(0, split), line.slice(split + 1).trim().replace(/^(["'])(.*)\1$/, "$2")]; }));
const db = await mysql.createConnection({ host: env.MYSQL_HOST, port: Number(env.MYSQL_PORT), user: env.MYSQL_USER,
  password: env.MYSQL_PASSWORD, database: env.MYSQL_DATABASE, charset: "utf8mb4", dateStrings: true,
  supportBigNumbers: true, bigNumberStrings: true });

const priorities = { unknown: 99, ori_tasks: 3, star_aweme_task: 2, star_task: 1, manual: 0 };
const found = new Map();
function offer(taskId, name, source) {
  const id = String(taskId ?? "").trim();
  const drama = String(name ?? "").trim();
  if (!id || !drama || drama.length > 255) return;
  const prior = found.get(id);
  if (!prior || priorities[source] < priorities[prior.source]) found.set(id, { drama, source });
  else if (prior.source === source && prior.drama !== drama) found.set(id, { drama: "", source });
}
function bracketed(name) {
  const matches = [...String(name ?? "").matchAll(/《([^《》]{1,150})》/g)].map(m => m[1].trim());
  return new Set(matches).size === 1 ? matches[0] : "";
}
try {
  for (const statement of (await readFile(path.join(root, "sql/drama-task-map-schema.sql"), "utf8")).split(";")) {
    if (statement.trim()) await db.query(statement);
  }
  await db.query("INSERT IGNORE INTO star_drama_task_map (task_id) SELECT DISTINCT task_id FROM material_day_details WHERE task_id<>''");
  await db.query("UPDATE star_drama_task_map SET drama_name=NULL,source='unknown' WHERE source='upload_cache'");

  const [taskRows] = await db.query("SELECT CAST(task_id AS CHAR) task_id,drama_name FROM star_task WHERE drama_name IS NOT NULL AND TRIM(drama_name)<>''");
  for (const row of taskRows) offer(row.task_id, row.drama_name, "star_task");
  const [awemeRows] = await db.query("SELECT CAST(task_id AS CHAR) task_id,MIN(drama_name) drama_name FROM star_aweme_task WHERE drama_name IS NOT NULL AND TRIM(drama_name)<>'' GROUP BY task_id HAVING COUNT(DISTINCT drama_name)=1");
  for (const row of awemeRows) offer(row.task_id, row.drama_name, "star_aweme_task");

  const [rawRows] = await db.query("SELECT task_id,raw_json FROM ori_star_raw_record WHERE api_code='tasks' AND task_id IS NOT NULL");
  for (const row of rawRows) {
    try { const item = JSON.parse(row.raw_json); offer(row.task_id, bracketed(item.name), "ori_tasks"); } catch { /* Invalid archived JSON cannot establish a drama. */ }
  }

  const candidates = [...found].filter(([, value]) => value.drama);
  for (let offset = 0; offset < candidates.length; offset += 500) {
    const batch = candidates.slice(offset, offset + 500);
    const values = batch.map(([id, value]) => [id, value.drama, value.source]);
    await db.query(`INSERT INTO star_drama_task_map (task_id,drama_name,source) VALUES ${batch.map(() => "(?,?,?)").join(",")}
      ON DUPLICATE KEY UPDATE
      drama_name=IF(source='manual' OR FIELD(source,'star_task','star_aweme_task','ori_tasks','unknown') < FIELD(VALUES(source),'star_task','star_aweme_task','ori_tasks','unknown'),drama_name,VALUES(drama_name)),
      source=IF(source='manual' OR FIELD(source,'star_task','star_aweme_task','ori_tasks','unknown') < FIELD(VALUES(source),'star_task','star_aweme_task','ori_tasks','unknown'),source,VALUES(source))`, values.flat());
  }
  const [[coverage]] = await db.query("SELECT COUNT(*) tasks,SUM(drama_name IS NOT NULL) named,SUM(drama_name IS NULL) unknown FROM star_drama_task_map");
  if (process.argv.includes("--map-only")) {
    console.log(JSON.stringify({ ...coverage, candidates: candidates.length }));
  } else {
    const day = process.argv.find(arg => arg.startsWith("--date="))?.slice(7);
    if (day && !/^\d{4}-\d{2}-\d{2}$/.test(day)) throw new Error("--date must be YYYY-MM-DD");
    const [dates] = await db.query(`SELECT DISTINCT stat_date FROM material_day_details WHERE is_baseline=0 ${day ? "AND stat_date=?" : ""} ORDER BY stat_date`, day ? [day] : []);
    for (const { stat_date } of dates) {
      await db.beginTransaction();
      try {
        await db.query("DELETE FROM star_drama_task_account_day WHERE stat_date=?", [stat_date]);
        await db.query(`INSERT INTO star_drama_task_account_day (stat_date,task_id,account_id,revenue,views)
          SELECT stat_date,task_id,account_id,SUM(revenue),SUM(views)
          FROM material_day_details FORCE INDEX(idx_material_date)
          WHERE stat_date=? AND is_baseline=0 GROUP BY stat_date,task_id,account_id`, [stat_date]);
        await db.commit();
        console.log(`Synced ${stat_date}`);
      } catch (error) { await db.rollback(); throw error; }
    }
    const [[rollup]] = await db.query("SELECT COUNT(*) rows_count,MIN(stat_date) first_date,MAX(stat_date) last_date FROM star_drama_task_account_day");
    console.log(JSON.stringify({ ...coverage, candidates: candidates.length, rollup }));
  }
} finally { await db.end(); }
