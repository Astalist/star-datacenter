// Read-only regression: missing period data must not become zero from lifetime totals.
const assert = require('node:assert/strict');
require('@next/env').loadEnvConfig(process.cwd(), true);
const mysql = require('mysql2/promise');
async function api(params) {
  const response = await fetch('http://127.0.0.1:3000/api/star?' + new URLSearchParams(params), { signal: AbortSignal.timeout(30000) });
  const data = await response.json();
  assert.equal(response.status, 200, data.error);
  return data;
}
(async () => {
  const db = await mysql.createConnection({ host: process.env.MYSQL_HOST, port: Number(process.env.MYSQL_PORT), user: process.env.MYSQL_USER, password: process.env.MYSQL_PASSWORD, database: process.env.MYSQL_DATABASE, dateStrings: true });
  try {
    const [[range]] = await db.execute('SELECT MIN(stat_date) start,MAX(stat_date) end FROM account_day_details WHERE is_baseline=0');
    for (const accountId of ['81221306793', '20081048595']) {
      const [[expected]] = await db.execute('SELECT COUNT(*) records_count,SUM(revenue) revenue,SUM(views) plays FROM account_day_details WHERE account_id=? AND stat_date BETWEEN ? AND ? AND is_baseline=0', [accountId, range.start, range.end]);
      const [list, detail, sources] = await Promise.all([
        api({ section: 'accounts', q: accountId, ...range }),
        api({ section: 'account-detail', accountId, ...range }),
        api({ section: 'account-contributions', accountId, ...range }),
      ]);
      const row = list.accounts.find(row => row.id === accountId);
      assert.ok(row, 'account remains visible');
      assert.equal(row.hasPeriodData, Number(expected.records_count) > 0);
      assert.equal(detail.hasRecords, row.hasPeriodData);
      assert.equal(sources.hasRecords, row.hasPeriodData);
      assert.equal(row.periodRevenue, expected.revenue === null ? null : Number(expected.revenue));
      assert.equal(row.periodPlays, expected.plays === null ? null : Number(expected.plays));
      assert.equal(detail.revenue, row.periodRevenue);
      assert.notEqual(row.name, '—', 'scan profile remains available');
      assert.equal(row.status, 'online', 'financial missingness does not change authorization');
      console.log('PASS missing-data consistency:', row.name, row.periodRevenue, row.periodPlays);
    }
    const [[zero]] = await db.execute('SELECT account_id,SUM(revenue) revenue FROM account_day_details WHERE stat_date=? AND is_baseline=0 GROUP BY account_id HAVING SUM(revenue)=0 LIMIT 1', [range.end]);
    assert.ok(zero, 'known zero-revenue account fixture exists');
    const result = await api({ section: 'accounts', q: zero.account_id, start: range.end, end: range.end });
    const row = result.accounts.find(row => row.id === zero.account_id);
    assert.equal(row.periodRevenue, 0);
    assert.equal(row.hasPeriodData, true);
    console.log('PASS observed zero remains zero');
  } finally { await db.end(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
