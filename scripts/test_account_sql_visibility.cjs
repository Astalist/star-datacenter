// Read-only regression: database records remain visible without any scanner/browser login binding.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
require('@next/env').loadEnvConfig(process.cwd(), true);
const mysql = require('mysql2/promise');
const number = value => value == null ? null : Number(value);
async function api(params) {
  const response = await fetch('http://127.0.0.1:3000/api/star?' + new URLSearchParams(params), { signal: AbortSignal.timeout(30000) });
  const data = await response.json();
  assert.equal(response.status, 200, data.error);
  assert.equal(data.ok, true);
  return data;
}
function loadAdapter(file) {
  const exports = {};
  const code = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  vm.runInNewContext(code, { exports, Map, Set });
  return exports;
}
(async () => {
  const db = await mysql.createConnection({ host: process.env.MYSQL_HOST, port: Number(process.env.MYSQL_PORT),
    user: process.env.MYSQL_USER, password: process.env.MYSQL_PASSWORD, database: process.env.MYSQL_DATABASE, dateStrings: true });
  try {
    const [stored] = await db.execute('SELECT * FROM account_info');
    const directory = await api({ section: 'directory' });
    assert.equal(directory.accounts.length, stored.length);
    assert.equal(new Set(directory.accounts.map(a => a.id)).size, stored.length, 'metadata duplicates must not duplicate accounts');
    const rows = new Map(directory.accounts.map(a => [a.id, a]));
    for (const source of stored) {
      const row = rows.get(source.account_id);
      assert.ok(row, 'missing stored account ' + source.account_id);
      assert.equal(row.totalRevenue, number(source.total_revenue));
      assert.equal(row.totalViews, number(source.total_views));
      assert.equal(row.followers, number(source.total_follows));
      assert.equal(row.taskCount, Number(source.total_tasks));
      assert.equal(row.status, source.account_status);
      assert.equal(row.platform, source.platform ?? '—');
    }
    const { adaptStarDirectory } = loadAdapter('lib/database-adapter.ts');
    const { toAccount } = loadAdapter('lib/star-api.ts');
    for (const row of adaptStarDirectory(directory).accounts) {
      assert.equal(row.totalRevenue, rows.get(row.id).totalRevenue);
      assert.equal(row.totalViews, rows.get(row.id).totalViews);
    }
    assert.ok(directory.accounts.every(a => a.name && a.name !== '—'), 'all stored account names are available');
    console.log('PASS all account_info records and metrics survive frontend mapping, including unbound accounts');
    const offline = directory.accounts.filter(a => a.status === 'offline' && !a.loginBound && a.totalRevenue > 0 && a.name !== '—')
      .sort((a, b) => b.totalRevenue - a.totalRevenue)[0];
    assert.ok(offline, 'expected an offline/unbound account with stored data');
    const [metadata] = await db.execute('SELECT nick_name FROM star_account_info WHERE aweme_id=? ORDER BY gmt_modified DESC,id DESC LIMIT 1', [offline.id]);
    assert.equal(offline.name, metadata[0].nick_name);
    const converted = toAccount(offline, 0);
    assert.equal(converted.totalRevenue, offline.totalRevenue);
    assert.equal(converted.totalViews, offline.totalViews);
    const range = directory.windowBounds;
    const list = await api({ section: 'accounts', q: offline.id, ...range });
    const row = list.accounts.find(a => a.id === offline.id);
    assert.ok(row);
    assert.equal(row.totalRevenue, offline.totalRevenue);
    assert.equal(row.totalViews, offline.totalViews);
    assert.equal(row.name, offline.name);
    assert.equal(row.loginBound, false);
    const byName = await api({ section: 'accounts', q: offline.name, ...range });
    assert.ok(byName.accounts.some(a => a.id === offline.id), 'stored nickname must be searchable before scan');
    const [[expected]] = await db.execute('SELECT COUNT(*) records_count,SUM(revenue) revenue,SUM(views) plays FROM account_day_details WHERE account_id=? AND stat_date BETWEEN ? AND ? AND is_baseline=0', [offline.id, range.start, range.end]);
    assert.equal(row.periodRevenue, number(expected.revenue));
    assert.equal(row.periodPlays, number(expected.plays));
    const detail = await api({ section: 'account-detail', accountId: offline.id, ...range });
    assert.equal(detail.revenue, number(expected.revenue));
    assert.equal(detail.plays, number(expected.plays));
    const [[withoutDaily]] = await db.execute('SELECT a.account_id,a.total_revenue FROM account_info a WHERE a.total_revenue IS NOT NULL AND NOT EXISTS(SELECT 1 FROM account_day_details d WHERE d.account_id=a.account_id AND d.stat_date BETWEEN ? AND ? AND d.is_baseline=0) LIMIT 1', [range.start, range.end]);
    if (withoutDaily) {
      const missing = await api({ section: 'accounts', q: withoutDaily.account_id, ...range });
      const record = missing.accounts.find(a => a.id === withoutDaily.account_id);
      assert.equal(record.totalRevenue, Number(withoutDaily.total_revenue));
      assert.equal(record.periodRevenue, null, 'lifetime totals must not replace missing period data');
    }
    const sources = await api({ section: 'account-contributions', accountId: offline.id, ...range });
    assert.equal(sources.hasRecords, Number(expected.records_count) > 0);
    if (sources.contributions.length) {
      const material = await api({ section: 'materials', q: sources.contributions[0].id, ...range });
      const found = material.materials.find(m => m.id === sources.contributions[0].id);
      assert.ok(found, 'offline account material must remain queryable');
      assert.ok(found.accountIds.includes(offline.id));
    }
    console.log('PASS offline account history, materials and stored-name search; lifetime and period amounts remain separate');
    const overview = await api({ section: 'overview', days: '30' });
    const [[total]] = await db.execute('SELECT SUM(total_revenue) revenue,SUM(total_views) plays FROM account_info');
    assert.equal(overview.stats.totalAccounts, stored.length);
    assert.equal(overview.stats.revenue, number(total.revenue));
    assert.equal(overview.stats.plays, number(total.plays));
    console.log(JSON.stringify({ result: 'PASS', accounts: stored.length,
      offline: directory.accounts.filter(a => a.status === 'offline').length,
      example: { id: offline.id, name: offline.name, cumulativeRevenue: offline.totalRevenue, periodRevenue: row.periodRevenue },
      checks: ['all account_info metrics', 'no scan binding required', 'stored nickname and search', 'frontend adapters', 'period/detail/material queries', 'overview includes offline accounts'] }));
  } finally { await db.end(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
