import assert from 'node:assert/strict';
import { writeFile, mkdir } from 'node:fs/promises';
import mysql from 'mysql2/promise';

process.loadEnvFile('.env.local');
const config = (prefix) => ({ host: process.env[prefix + '_HOST'], port: Number(process.env[prefix + '_PORT']), user: process.env[prefix + '_USER'], password: process.env[prefix + '_PASSWORD'], database: process.env[prefix + '_DATABASE'], dateStrings: true, supportBigNumbers: true, bigNumberStrings: true, connectTimeout: 15000 });
const local = await mysql.createConnection(config('MYSQL'));
const source = await mysql.createConnection(config('SOURCE_DORIS'));
const timings = [];
const equal = (actual, expected, label) => assert.ok(Math.abs(Number(actual) - Number(expected)) < 0.000001, label + ': ' + actual + ' != ' + expected);
async function api(params) {
  const start = Date.now();
  const response = await fetch('http://127.0.0.1:3000/api/star?' + new URLSearchParams(params), { signal: AbortSignal.timeout(23000) });
  const body = await response.json();
  assert.equal(response.status, 200, body.error);
  timings.push({ ...params, ms: Date.now() - start });
  console.log('API', JSON.stringify(timings.at(-1)));
  return body;
}
try {
  const [[{ end }]] = await local.query('SELECT MAX(stat_date) end FROM star_material_report');
  const cursor = new Date(end + 'T00:00:00Z'); cursor.setUTCDate(cursor.getUTCDate() - 14);
  const dates = [];
  for (let i = 0; i < 15; i++) { dates.push(cursor.toISOString().slice(0, 10)); cursor.setUTCDate(cursor.getUTCDate() + 1); }
  const start = dates[1];
  // 独立使用用户提供的“每日截止日期 + MAX 累计 + LAG”SQL 对照源库。
  const sequence = dates.map(() => 'SELECT CAST(? AS DATE) cutoff_date').join(' UNION ALL ');
  const trendSql = 'WITH date_seq AS (' + sequence + '), t AS (SELECT d.cutoff_date,r.item_id,MAX(r.reward_amount) amount FROM date_seq d JOIN dwd_tiktok_star_material_report r ON r.stat_date<=d.cutoff_date GROUP BY d.cutoff_date,r.item_id), daily AS (SELECT cutoff_date,SUM(amount)/1000 cumulative FROM t GROUP BY cutoff_date) SELECT CAST(cutoff_date AS CHAR) date,cumulative,cumulative-LAG(cumulative) OVER (ORDER BY cutoff_date) revenue FROM daily ORDER BY cutoff_date';
  const [sourceTrend] = await source.query({ sql: trendSql, timeout: 45000 }, dates);
  console.log('SOURCE_TREND', JSON.stringify(sourceTrend));
  const overview = await api({ section: 'overview' });
  assert.equal(overview.trend.length, 14);
  equal(overview.stats.revenue, sourceTrend.at(-1).cumulative, 'Cumulative revenue');
  equal(overview.stats.dailyRevenue, sourceTrend.at(-1).revenue, 'Latest daily revenue');
  equal(overview.stats.periodRevenue, Number(sourceTrend.at(-1).cumulative) - Number(sourceTrend[0].cumulative), '14-day revenue');
  overview.trend.forEach((point, i) => { assert.equal(point.date, sourceTrend[i + 1].date); equal(point.revenue, sourceTrend[i + 1].revenue, 'Daily ' + point.date); });
  const joinedSql = (report, material) => 'WITH cum AS (SELECT item_id,(COALESCE(MAX(reward_amount),0)-COALESCE(MAX(CASE WHEN stat_date<? THEN reward_amount END),0))/1000 revenue FROM ' + report + ' WHERE stat_date<=? GROUP BY item_id) SELECT CAST(c.item_id AS CHAR) item_id,c.revenue,m.aweme_id,CAST(m.task_id AS CHAR) task_id FROM cum c LEFT JOIN ' + material + ' m ON m.item_id=c.item_id WHERE c.revenue<>0';
  const [remoteItems] = await source.query({ sql: joinedSql('dwd_tiktok_star_material_report','dwd_tiktok_star_task_material'), timeout: 30000 }, [start, end]);
  const [localItems] = await local.query({ sql: joinedSql('star_material_report','star_task_material'), timeout: 30000 }, [start, end]);
  const keyed = rows => rows.map(r => [r.item_id,r.aweme_id,r.task_id,Math.round(Number(r.revenue)*1000000)].join('|')).sort();
  assert.deepEqual(keyed(localItems), keyed(remoteItems), 'Every earning material/account/task association must match the source');
  console.log('ALL_SOURCE_RELATIONS_MATCH', remoteItems.length);
  const materialMap = new Map(), accountMap = new Map(), seen = new Set();
  for (const row of remoteItems) {
    materialMap.set(row.item_id, Number(row.revenue));
    const key = row.aweme_id + ':' + row.item_id;
    if (row.aweme_id && !seen.has(key)) { accountMap.set(row.aweme_id, (accountMap.get(row.aweme_id) ?? 0) + Number(row.revenue)); seen.add(key); }
  }
  const accounts = await api({ section: 'accounts', start, end, pageSize: '50' });
  const materials = await api({ section: 'materials', start, end, pageSize: '50' });
  equal(accounts.metrics.revenue, [...accountMap.values()].reduce((a,b)=>a+b,0), 'Account total vs source account attribution');
  equal(materials.metrics.revenue, [...materialMap.values()].reduce((a,b)=>a+b,0), 'Material total vs source');
  for (const row of accounts.accounts) equal(row.periodRevenue, accountMap.get(row.id) ?? 0, 'Account ' + row.id);
  for (const row of materials.materials) equal(row.periodRevenue, materialMap.get(row.id) ?? 0, 'Material ' + row.id);
  const materialIds = [...materialMap.keys()];
  for (const index of [0,Math.floor(materialIds.length/2),materialIds.length-1]) {
    const id = materialIds[index]; const result = await api({ section: 'materials', start, end, q: id, pageSize: '10' });
    const row = result.materials.find(r => r.id === id); assert.ok(row, 'Missing material ' + id); equal(row.periodRevenue, materialMap.get(id), 'Searched material ' + id);
  }
  const topAccount = accounts.accounts[0];
  const detail = await api({ section: 'account-detail', start, end, accountId: topAccount.id });
  equal(detail.revenue, accountMap.get(topAccount.id), 'Account drawer');
  const today = await api({ section: 'materials', start: end, end, pageSize: '10' });
  equal(today.metrics.revenue, overview.stats.dailyRevenue, 'Today material vs overview');
  const multiOwner = [...materialMap.keys()].filter(id => new Set(remoteItems.filter(r => r.item_id===id).map(r => r.aweme_id)).size>1);
  const result = { verifiedAt: new Date().toISOString(), window:{start,end}, cumulative:overview.stats.revenue, daily:overview.stats.dailyRevenue, period:overview.stats.periodRevenue, accounts:accounts.metrics.revenue, materials:materials.metrics.revenue, earningMaterials:materialMap.size, matchedRelations:remoteItems.length, sharedEarningMaterials:multiOwner.map(id=>({id,revenue:materialMap.get(id),accounts:remoteItems.filter(r=>r.item_id===id).map(r=>r.aweme_id)})), topAccount:{id:topAccount.id,name:topAccount.name,revenue:topAccount.periodRevenue}, timings };
  await mkdir('.tools',{recursive:true}); await writeFile('.tools/source-reconciliation.json',JSON.stringify(result,null,2));
  console.log('SOURCE_RECONCILIATION_PASSED',JSON.stringify(result));
} finally { await local.end(); await source.end(); }
