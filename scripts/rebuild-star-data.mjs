import { readFile } from "node:fs/promises";
import mysql from "mysql2/promise";

const WRITE_BATCH_SIZE = 2500;
const REPORT_DATE_WINDOW_DAYS = 14;
const MATERIAL_LOOKBACK_DAYS = 14;

function required(name) {
  const value = process.env[name]?.trim();
  if (!value) throw new Error(`缺少环境变量 ${name}`);
  return value;
}

function localConfig() {
  return {
    host: required("MYSQL_HOST"), port: Number(required("MYSQL_PORT")),
    user: required("MYSQL_USER"), password: required("MYSQL_PASSWORD"),
    database: required("MYSQL_DATABASE"), charset: "utf8mb4", dateStrings: true,
    supportBigNumbers: true, bigNumberStrings: true, timezone: "+08:00",
  };
}

function sourceConfigs() {
  const connection = (prefix) => ({
    host: required(prefix + "_HOST"), port: Number(required(prefix + "_PORT")),
    user: required(prefix + "_USER"), password: required(prefix + "_PASSWORD"), database: required(prefix + "_DATABASE"),
    charset: "utf8mb4", dateStrings: true, supportBigNumbers: true, bigNumberStrings: true, connectTimeout: 15000,
  });
  return { account: connection("SOURCE_ACCOUNT"), doris: connection("SOURCE_DORIS") };
}

async function batchedInsert(connection, table, columns, rows) {
  if (!rows.length) return;
  const quoted = columns.map((column) => `\`${column}\``).join(",");
  const placeholder = `(${columns.map(() => "?").join(",")})`;
  for (let start = 0; start < rows.length; start += WRITE_BATCH_SIZE) {
    const batch = rows.slice(start, start + WRITE_BATCH_SIZE);
    await connection.query(`INSERT INTO \`${table}\` (${quoted}) VALUES ${batch.map(() => placeholder).join(",")}`, batch.flat());
  }
}

async function tableCount(connection, table) {
  const [rows] = await connection.query(`SELECT COUNT(*) AS count FROM \`${table}\``);
  return Number(rows[0].count);
}

async function main() {
  const envFile = await readFile(".env.local", "utf8");
  for (const line of envFile.split(/\r?\n/)) {
    const match = line.match(/^([A-Z0-9_]+)=(.*)$/);
    if (match && process.env[match[1]] === undefined) process.env[match[1]] = match[2];
  }
  if (localConfig().database !== "mydb") throw new Error("重建目标必须为 mydb");
  const doris = await mysql.createConnection(sourceConfigs().doris);
  const accountDb = await mysql.createConnection(sourceConfigs().account);
  const local = await mysql.createConnection(localConfig());
  try {
    const [tables] = await local.query("SHOW TABLES FROM ?? LIKE 'star_%'", [localConfig().database]);
    console.log("LOCAL_TABLES_BEFORE", JSON.stringify(tables));
    const [dates] = await doris.query("SELECT MAX(stat_date) AS cutoff FROM dwd_tiktok_star_material_report");
    const cutoff = dates[0].cutoff;
    console.log("DORIS_CUTOFF", cutoff);
    const [accountRows] = await accountDb.query("SELECT CAST(id AS CHAR) id,aweme_id,nick_name,follow_count,head_img_url,account_signature,type,pay_type,is_star,star_mt_type,is_deleted,gmt_create,gmt_modified FROM tiktok_account_info");
    const [awemeTasks] = await doris.query("SELECT aweme_id,CAST(task_id AS CHAR) task_id,drama_name,name,start_time,end_time,etl_time FROM dwd_tiktok_star_aweme_task WHERE start_time >= DATE_SUB(?,INTERVAL ? DAY)", [cutoff, MATERIAL_LOOKBACK_DAYS]);
    const taskIds = Array.from(new Set(awemeTasks.map((row) => row.task_id)));
    const [taskRows] = taskIds.length
      ? await accountDb.query("SELECT CAST(task_id AS CHAR) task_id,drama_name,name,status,start_time,end_time,gmt_create,gmt_modified FROM tiktok_star_task WHERE task_id IN (?)", [taskIds])
      : [[]];
    const [materials] = await doris.query("SELECT aweme_id,CAST(task_id AS CHAR) task_id,CAST(item_id AS CHAR) item_id,title,url,video_id,CAST(author_id AS CHAR) author_id,bind_time,CAST(core_user_id AS CHAR) core_user_id,CAST(star_task_item_id AS CHAR) star_task_item_id,platform_source,publish_time,status,task_category,CAST(star_task_id AS CHAR) star_task_id,fetched_at,etl_time,review_struct_status_desc,remark,duration FROM dwd_tiktok_star_task_material WHERE publish_time >= DATE_SUB(?,INTERVAL ? DAY)", [cutoff, MATERIAL_LOOKBACK_DAYS]);
    const [reports] = await doris.query("SELECT CAST(item_id AS CHAR) item_id,stat_date,CAST(reward_amount AS DOUBLE) reward_amount,CAST(view_count AS DOUBLE) view_count,etl_time FROM dwd_tiktok_star_material_report WHERE stat_date >= DATE_SUB(?,INTERVAL ? DAY) AND stat_date <= ?", [cutoff, REPORT_DATE_WINDOW_DAYS, cutoff]);
    console.log("SOURCE_ROWS", JSON.stringify({ accounts: accountRows.length, tasks: taskRows.length, awemeTasks: awemeTasks.length, materials: materials.length, reports: reports.length }));
    await local.beginTransaction();
    for (const table of ["star_account_info", "star_task", "star_aweme_task", "star_task_material", "star_material_report"]) await local.query(`DROP TABLE IF EXISTS \`${table}\``);
    await local.query("CREATE TABLE star_account_info (id BIGINT NOT NULL,aweme_id VARCHAR(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,nick_name VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,follow_count INT NULL,head_img_url VARCHAR(500) NULL,account_signature VARCHAR(1000) NULL,type INT NULL,pay_type VARCHAR(50) NULL,is_star INT NULL,star_mt_type VARCHAR(50) NULL,is_deleted TINYINT NOT NULL DEFAULT 0,gmt_create DATETIME NOT NULL,gmt_modified DATETIME NOT NULL,source_synced_at DATETIME NOT NULL,PRIMARY KEY (id),KEY idx_star_account_aweme_id (aweme_id),KEY idx_star_account_deleted (is_deleted)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
    await local.query("CREATE TABLE star_task (task_id BIGINT NOT NULL,drama_name VARCHAR(255) NULL,name VARCHAR(500) NULL,status INT NULL,start_time DATETIME NULL,end_time DATETIME NULL,gmt_create DATETIME NULL,gmt_modified DATETIME NULL,source_synced_at DATETIME NOT NULL,PRIMARY KEY (task_id),KEY idx_star_task_start (start_time)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
    await local.query("CREATE TABLE star_aweme_task (aweme_id VARCHAR(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,task_id BIGINT NOT NULL,drama_name VARCHAR(255) NULL,name VARCHAR(500) NULL,start_time DATETIME NULL,end_time DATETIME NULL,etl_time DATETIME NOT NULL,PRIMARY KEY (aweme_id,task_id),KEY idx_star_aweme_task_task (task_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
    await local.query("CREATE TABLE star_task_material (aweme_id VARCHAR(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,task_id BIGINT NOT NULL,item_id BIGINT NOT NULL,title TEXT NULL,url TEXT NULL,video_id VARCHAR(128) NULL,author_id BIGINT NULL,bind_time DATETIME NULL,core_user_id BIGINT NULL,star_task_item_id BIGINT NULL,platform_source INT NULL,publish_time DATETIME NULL,status INT NULL,task_category INT NULL,star_task_id BIGINT NULL,fetched_at VARCHAR(64) NULL,etl_time DATETIME NOT NULL,review_struct_status_desc VARCHAR(200) NULL,remark TEXT NULL,duration BIGINT NULL,PRIMARY KEY (aweme_id,task_id,item_id),KEY idx_star_material_item (item_id),KEY idx_star_material_publish (publish_time),KEY idx_star_material_task (task_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
    await local.query("CREATE TABLE star_material_report (item_id BIGINT NOT NULL,stat_date DATE NOT NULL,reward_amount BIGINT NULL,view_count BIGINT NULL,etl_time DATETIME NOT NULL,PRIMARY KEY (item_id,stat_date),KEY idx_star_report_date (stat_date),KEY idx_star_report_date_cover (stat_date,item_id,reward_amount,view_count)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
    const synced = new Date().toISOString().slice(0,19).replace("T"," ");
    await batchedInsert(local,"star_account_info",["id","aweme_id","nick_name","follow_count","head_img_url","account_signature","type","pay_type","is_star","star_mt_type","is_deleted","gmt_create","gmt_modified","source_synced_at"],accountRows.map((r)=>[r.id,r.aweme_id,r.nick_name,r.follow_count,r.head_img_url,r.account_signature,r.type,r.pay_type,r.is_star,r.star_mt_type,r.is_deleted,r.gmt_create,r.gmt_modified,synced]));
    console.log("WROTE_ACCOUNTS",await tableCount(local,"star_account_info"));
    await batchedInsert(local,"star_task",["task_id","drama_name","name","status","start_time","end_time","gmt_create","gmt_modified","source_synced_at"],taskRows.map((r)=>[r.task_id,r.drama_name,r.name,r.status,r.start_time,r.end_time,r.gmt_create,r.gmt_modified,synced]));
    console.log("WROTE_TASKS",await tableCount(local,"star_task"));
    await batchedInsert(local,"star_aweme_task",["aweme_id","task_id","drama_name","name","start_time","end_time","etl_time"],awemeTasks.map((r)=>[r.aweme_id,r.task_id,r.drama_name,r.name,r.start_time,r.end_time,r.etl_time]));
    console.log("WROTE_AWEME_TASKS",await tableCount(local,"star_aweme_task"));
    await batchedInsert(local,"star_task_material",["aweme_id","task_id","item_id","title","url","video_id","author_id","bind_time","core_user_id","star_task_item_id","platform_source","publish_time","status","task_category","star_task_id","fetched_at","etl_time","review_struct_status_desc","remark","duration"],materials.map((r)=>[r.aweme_id,r.task_id,r.item_id,r.title,r.url,r.video_id,r.author_id,r.bind_time,r.core_user_id,r.star_task_item_id,r.platform_source,r.publish_time,r.status,r.task_category,r.star_task_id,r.fetched_at,r.etl_time,r.review_struct_status_desc,r.remark,r.duration]));
    console.log("WROTE_MATERIALS",await tableCount(local,"star_task_material"));
    await batchedInsert(local,"star_material_report",["item_id","stat_date","reward_amount","view_count","etl_time"],reports.map((r)=>[r.item_id,r.stat_date,r.reward_amount,r.view_count,r.etl_time]));
    console.log("WROTE_REPORTS",await tableCount(local,"star_material_report"));
    await local.commit();
    console.log("COMPLETE",cutoff);
  } catch (error) {
    await local.rollback();
    throw error;
  } finally {
    await local.end(); await accountDb.end(); await doris.end();
  }
}
await main();
// 14 天指收益观察区间；期初累计与有增量的旧素材归属同样不可缺少。
await import("./repair-star-window.mjs");
