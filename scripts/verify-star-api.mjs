import assert from 'node:assert/strict';
import mysql from 'mysql2/promise';

process.loadEnvFile('.env.local');
const db = await mysql.createConnection({ host: process.env.MYSQL_HOST, port: Number(process.env.MYSQL_PORT), user: process.env.MYSQL_USER, password: process.env.MYSQL_PASSWORD, database: process.env.MYSQL_DATABASE, dateStrings: true, supportBigNumbers: true, bigNumberStrings: true });
const results = [];
async function api(params, status = 200) {
  const start = Date.now();
  const response = await fetch('http://127.0.0.1:3000/api/star?' + new URLSearchParams(params), { signal: AbortSignal.timeout(25000) });
  const data = await response.json();
  assert.equal(response.status, status, data.error);
  results.push({ section: params.section, start: params.start, q: params.q, page: params.page, ms: Date.now() - start, status });
  console.log('PASS', JSON.stringify(results.at(-1)));
  return data;
}
const close = (a, b) => assert.ok(Math.abs(Number(a) - Number(b)) < 0.00001, 'Mismatch: ' + a + ' != ' + b);
try {
  const directory = await api({ section: 'directory' });
  const { start, end } = directory.windowBounds;
  const full = await api({ section: 'overview', start, end });
  const single = await api({ section: 'overview', start: end, end });
  // The business daily table already stores day deltas in yuan.  The legacy
  // source table is not the current source, so do not mix units or snapshots.
  const [expected] = await db.execute('SELECT COALESCE(SUM(revenue),0) revenue FROM account_day_details WHERE stat_date=? AND is_baseline=0', [end]);
  close(single.stats.dailyRevenue, expected[0].revenue);
  close(full.trend.at(-1).revenue, single.stats.dailyRevenue);
  close(full.trend.reduce((sum, point) => sum + point.revenue, 0), full.stats.periodRevenue);
  // The overview API intentionally renders the latest 14 calendar days.
  assert.equal(full.trend.length, 14);
  const filter = { start, end, page: '1', pageSize: '10', sort: 'revenue' };
  const accounts = await api({ section: 'accounts', ...filter });
  assert.equal(accounts.accounts.length, 10);
  assert.ok(accounts.accounts.every((row, i, rows) => i === 0 || row.periodRevenue <= rows[i - 1].periodRevenue));
  const account = accounts.accounts[0];
  const detail = await api({ section: 'account-detail', start, end, accountId: account.id });
  close(account.periodRevenue, detail.revenue);
  const filtered = await api({ section: 'accounts', ...filter, q: account.id });
  assert.ok(filtered.accounts.some(row => row.id === account.id));
  const second = await api({ section: 'accounts', ...filter, page: '2' });
  assert.ok(second.accounts.every(row => !accounts.accounts.some(first => first.id === row.id)));
  assert.equal((await api({ section: 'accounts', ...filter, platform: '快手' })).pagination.total, 0);
  assert.equal((await api({ section: 'accounts', ...filter, status: 'online' })).metrics.offlineAccounts, 0);
  assert.equal((await api({ section: 'accounts', ...filter, q: "' OR 1=1 --" })).pagination.total, 0);
  const materials = await api({ section: 'materials', ...filter });
  assert.equal(materials.materials.length, 10);
  assert.ok(materials.materials.every((row, i, rows) => i === 0 || row.periodRevenue <= rows[i - 1].periodRevenue));
  const material = materials.materials[0];
  const oneMaterial = await api({ section: 'materials', ...filter, q: material.id });
  assert.equal(oneMaterial.pagination.total, 1);
  close(oneMaterial.metrics.revenue, material.periodRevenue);
  const [materialExpected] = await db.execute('SELECT COALESCE(SUM(revenue),0) revenue FROM material_day_details WHERE material_id=? AND stat_date BETWEEN ? AND ? AND is_baseline=0', [material.id, start, end]);
  close(material.periodRevenue, materialExpected[0].revenue);
  const taskSearch = await api({ section: 'materials', ...filter, q: material.taskId });
  assert.ok(taskSearch.materials.some(row => row.taskId === material.taskId));
  const materialToday = await api({ section: 'materials', ...filter, start: end });
  assert.notEqual(materialToday.metrics.revenue, materials.metrics.revenue);
  const drama = await api({ section: 'dramas', ...filter });
  close(drama.metrics.revenue, accounts.metrics.revenue);
  close(drama.metrics.plays, accounts.metrics.plays);
  const oneDrama = await api({ section: 'dramas', ...filter, start: end });
  const oneAccounts = await api({ section: 'accounts', ...filter, start: end });
  close(oneDrama.metrics.revenue, oneAccounts.metrics.revenue);
  close(oneDrama.metrics.plays, oneAccounts.metrics.plays);
  // Overview is a trailing-window view and intentionally ignores a start
  // argument.  Validate dates on a date-window endpoint instead.
  await api({ section: 'accounts', start: '2026-02-30', end }, 400);
  await api({ section: 'accounts', start: '2099-01-01', end: '2099-01-02' }, 400);
  console.log('VERIFIED', JSON.stringify({ requests: results.length, window: { start, end }, todayRevenue: single.stats.dailyRevenue, periodRevenue: full.stats.periodRevenue, accounts: accounts.pagination.total, materials: materials.pagination.total }));
} finally { await db.end(); }
