import mysql from 'mysql2/promise';

process.loadEnvFile('.env.local');
const config = (prefix) => {
  const read = (field) => { const value = process.env[prefix + '_' + field]; if (!value) throw new Error('Missing ' + prefix + '_' + field); return value; };
  return { host: read('HOST'), port: Number(read('PORT')), user: read('USER'), password: read('PASSWORD'), database: read('DATABASE'), charset: 'utf8mb4', dateStrings: true, supportBigNumbers: true, bigNumberStrings: true, timezone: '+08:00', connectTimeout: 15000 };
};
const localConfig = config('MYSQL');
if (localConfig.database !== 'mydb') throw new Error('Repair is scoped to mydb');
const local = await mysql.createConnection(localConfig);
const source = await mysql.createConnection(config('SOURCE_DORIS'));
const accountSource = await mysql.createConnection(config('SOURCE_ACCOUNT'));
async function insert(table, columns, rows) {
  for (let i = 0; i < rows.length; i += 1000) {
    const batch = rows.slice(i, i + 1000).map(row => columns.map(column => row[column] ?? null));
    await local.query('INSERT IGNORE INTO ' + table + ' (' + columns.join(',') + ') VALUES ?', [batch]);
  }
}
try {
  const [[{ cutoff }]] = await local.query('SELECT MAX(stat_date) cutoff FROM star_material_report');
  const date = new Date(cutoff + 'T00:00:00Z'); date.setUTCDate(date.getUTCDate() - 14);
  const baseline = date.toISOString().slice(0, 10);
  // 只保存一个期初累计快照，而不是把更早的每日历史都导入。
  console.log('Reading opening balances', baseline);
  const [opening] = await source.query({ sql: 'SELECT CAST(item_id AS CHAR) item_id,MAX(reward_amount) reward_amount,MAX(view_count) view_count,MAX(etl_time) etl_time FROM dwd_tiktok_star_material_report WHERE stat_date<=? GROUP BY item_id HAVING MAX(reward_amount)<>0 OR MAX(view_count)<>0', timeout: 45000 }, [baseline]);
  await local.beginTransaction();
  for (let i = 0; i < opening.length; i += 2500) {
    const batch = opening.slice(i, i + 2500).map(r => [r.item_id, baseline, r.reward_amount, r.view_count, r.etl_time]);
    await local.query('INSERT INTO star_material_report (item_id,stat_date,reward_amount,view_count,etl_time) VALUES ? AS incoming ON DUPLICATE KEY UPDATE reward_amount=incoming.reward_amount,view_count=incoming.view_count', [batch]);
  }
  await local.commit();
  console.log('Opening balances stored', opening.length);
  const [missing] = await local.query('SELECT x.item_id FROM (SELECT item_id,COALESCE(MAX(reward_amount),0)-COALESCE(MAX(CASE WHEN stat_date<=? THEN reward_amount END),0) revenue,COALESCE(MAX(view_count),0)-COALESCE(MAX(CASE WHEN stat_date<=? THEN view_count END),0) plays FROM star_material_report WHERE stat_date<=? GROUP BY item_id) x LEFT JOIN star_task_material m ON m.item_id=x.item_id WHERE m.item_id IS NULL AND (x.revenue<>0 OR x.plays<>0)', [baseline, baseline, cutoff]);
  console.log('Missing active material mappings', missing.length);
  const materialColumns = 'aweme_id,task_id,item_id,title,url,video_id,author_id,bind_time,core_user_id,star_task_item_id,platform_source,publish_time,status,task_category,star_task_id,fetched_at,etl_time,review_struct_status_desc,remark,duration'.split(',');
  const awemeColumns = 'aweme_id,task_id,drama_name,name,start_time,end_time,etl_time'.split(',');
  const taskColumns = 'task_id,drama_name,name,status,start_time,end_time,gmt_create,gmt_modified,source_synced_at'.split(',');
  const taskIds = new Set(); let materialRows = 0;
  for (let i = 0; i < missing.length; i += 800) {
    const ids = missing.slice(i, i + 800).map(r => r.item_id);
    const [rows] = await source.query({ sql: 'SELECT ' + materialColumns.join(',') + ' FROM dwd_tiktok_star_task_material WHERE item_id IN (?)', timeout: 20000 }, [ids]);
    await local.beginTransaction();
    await insert('star_task_material', materialColumns, rows);
    await local.commit();
    for (const row of rows) taskIds.add(row.task_id);
    materialRows += rows.length;
    console.log('Material mappings checked', Math.min(i + 800, missing.length), '/', missing.length, 'received', materialRows);
  }
  const tasks = [...taskIds];
  for (let i = 0; i < tasks.length; i += 500) {
    const ids = tasks.slice(i, i + 500);
    const [awemeRows] = await source.query('SELECT ' + awemeColumns.join(',') + ' FROM dwd_tiktok_star_aweme_task WHERE task_id IN (?)', [ids]);
    const [taskRows] = await accountSource.query('SELECT ' + taskColumns.filter(c => c !== 'source_synced_at').join(',') + ' FROM tiktok_star_task WHERE task_id IN (?)', [ids]);
    await local.beginTransaction();
    await insert('star_aweme_task', awemeColumns, awemeRows);
    await insert('star_task', taskColumns, taskRows.map(row => ({ ...row, source_synced_at: new Date() })));
    await local.commit();
  }
  console.log('Repair complete', JSON.stringify({ cutoff, baseline, materialRows, taskIds: tasks.length }));
} catch (error) { await local.rollback(); throw error; }
finally { await local.end(); await source.end(); await accountSource.end(); }
