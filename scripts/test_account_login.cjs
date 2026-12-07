let defaultProfileRoot;
process.env.STAR_GROUP_MANAGER_DISABLED='1';
// Real MySQL transactions with a temporary account; platform/browser requests are mocked.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const ts = require('typescript');
require('@next/env').loadEnvConfig(process.cwd(), true);
const dir = path.resolve('.tools/login-tests');
fs.mkdirSync(dir, { recursive: true });
for (const file of ['account-login', 'group-manager','account-groups', 'mysql', 'runtime-settings', 'demo-data']) {
  const code = fs.readFileSync(`lib/${file}.ts`, 'utf8');
  fs.writeFileSync(path.join(dir, file + '.js'), ts.transpileModule(code, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText);
}
const api = require(path.join(dir, 'account-login.js'));
const db = require(path.join(dir, 'mysql.js'));
const settings = require(path.join(dir, 'runtime-settings.js'));
const id = 'test-login-' + randomUUID();
const uid = 'test-uid-' + randomUUID();
let remote, calls = [];
const realFetch = global.fetch;
process.env.SCAN_SERVICE_TOKEN = 'test-only';
settings.readRuntimeSettings = async () => ({ loginProfileRoot: 'D:\\test-profiles', scanServiceUrl: 'http://127.0.0.1:18765' });
global.fetch = async (url, options) => {
  calls.push({ url, options });
  if (options.method === 'POST') {
    assert.equal(JSON.parse(options.body).profile_root,defaultProfileRoot);
    remote = { id: randomUUID(), account_id: uid, expected_user_id: uid, state: 'waiting_scan', message: 'waiting' };
  }
  return Response.json({ ok: true, job: remote });
};
const state = async () => (await db.queryRows('SELECT account_status FROM account_info WHERE account_id=?', [id]))[0].account_status;
const upload = (event, time, eventId = randomUUID()) => api.reportUpload({ account_id: id, event, observed_at: time.toISOString(), event_id: eventId, message: 'test' });
(async () => {
  try {
    defaultProfileRoot=(await db.queryRows("SELECT profile_root FROM account_upload_group WHERE id=1"))[0].profile_root;
    await db.withTransaction(async c => {
      await c.execute("INSERT INTO account_info(account_id,account_status) VALUES(?,'offline')", [id]);
      await c.execute('INSERT INTO account_login_binding(account_id,scan_account_id,expected_user_id) VALUES(?,?,?)', [id, uid, uid]);
    });
    const job = await api.startScan(id);
    assert.equal(await state(), 'offline', 'starting scan must not mark online');
    assert.equal((await api.startScan(id)).id, job.id, 'duplicate start resumes existing job');
    assert.equal(calls.filter(c => c.options.method === 'POST').length, 1);
    await api.syncScan(job.id);
    assert.equal(await state(), 'offline');
    remote = { ...remote, state: 'succeeded', verified_user_id: 'WRONG' };
    await assert.rejects(api.syncScan(job.id), /不匹配/);
    assert.equal(await state(), 'offline');
    remote.verified_user_id = uid;
    remote.account_profile = { account_id: id, user_id: uid, nickname: '重新授权更新', followers: 99, collected_at: new Date().toISOString() };
    await api.syncScan(job.id);
    assert.equal(await state(), 'online');
    assert.equal((await db.queryRows('SELECT nickname FROM account_profile WHERE account_id=?',[id]))[0].nickname, '重新授权更新');
    assert.equal(Number((await db.queryRows('SELECT total_follows FROM account_info WHERE account_id=?',[id]))[0].total_follows), 99);
    await new Promise(r => setTimeout(r, 10));
    const invalidTime = new Date(), eventId = randomUUID();
    await upload('auth_invalid', invalidTime, eventId);
    await upload('auth_invalid', invalidTime, eventId);
    assert.equal(Number((await db.queryRows('SELECT COUNT(*) n FROM account_status_event WHERE event_id=?', ['upload:' + eventId]))[0].n), 1);
    assert.equal(await state(), 'offline');
    await upload('upload_error', new Date(invalidTime.getTime() - 10000));
    assert.equal(await state(), 'offline', 'late old event cannot replace current status');
    const second = await api.startScan(id);
    await new Promise(r => setTimeout(r, 10));
    await upload('upload_error', new Date());
    remote = { ...remote, state: 'succeeded', verified_user_id: uid };
    await api.syncScan(second.id);
    assert.equal(await state(), 'error', 'old scan success cannot overwrite newer uploader error');
    await assert.rejects(api.reportUpload({ account_id: id, event_id: randomUUID(), event: 'auth_verified', observed_at: new Date().toISOString(), verified_user_id: 'wrong' }), /不一致/);
    // Collector and standalone verification share the same durable account status.
    await db.withTransaction(async c => {
      await c.execute("UPDATE account_info SET account_status='online',account_group=1 WHERE account_id=?",[id]);
      await c.execute("UPDATE account_login_binding SET profile_revision=11,profile_path=?,profile_action='none' WHERE account_id=?",[path.win32.join(defaultProfileRoot,'edge-test-status'),id]);
    });
    const beforeSnapshot=await api.accountStatusSnapshot(null);
    global.starApiResponseCache={generation:0,entries:new Map([['old-online',{}]]),pending:new Map()};
    await new Promise(r=>setTimeout(r,10));
    const collectionEvent={account_id:id,event_id:randomUUID(),event:'auth_invalid',source:'collector',profile_revision:11,expected_user_id:uid,observed_at:new Date().toISOString(),message:'采集确认登录失效'};
    assert.equal((await api.reportUpload(collectionEvent)).applied,true);
    assert.equal((await api.reportUpload(collectionEvent)).applied,true);
    assert.equal(await state(),'offline');
    assert.equal(global.starApiResponseCache.entries.size,0,'status change invalidates the revenue/directory response cache');
    let binding=(await db.queryRows('SELECT profile_revision,profile_path,profile_action FROM account_login_binding WHERE account_id=?',[id]))[0];
    assert.equal(binding.profile_action,'none','background auth check must preserve browser files');
    assert.equal(Number((await db.queryRows('SELECT account_group FROM account_info WHERE account_id=?',[id]))[0].account_group),2);
    assert.equal(Number((await db.queryRows('SELECT COUNT(*) n FROM account_status_event WHERE event_id=?',['collector:'+collectionEvent.event_id]))[0].n),1);
    const changed=await api.accountStatusSnapshot(beforeSnapshot.version);
    assert.equal(changed.changed,true);
    assert.equal(changed.accounts.find(a=>a.id===id).status,'offline');
    assert.equal((await api.accountStatusSnapshot(changed.version)).changed,false);
    await new Promise(r=>setTimeout(r,10));
    const recovered=await api.startScan(id);
    remote={...remote,state:'succeeded',verified_user_id:uid,profile_path:path.win32.join(defaultProfileRoot,'edge-test-status')};
    await api.syncScan(recovered.id);
    assert.equal(await state(),'online');
    binding=(await db.queryRows('SELECT profile_revision FROM account_login_binding WHERE account_id=?',[id]))[0];
    assert.equal(Number(binding.profile_revision),12);
    assert.equal((await api.reportUpload({...collectionEvent,event_id:randomUUID(),observed_at:new Date().toISOString()})).applied,false,'old profile version cannot invalidate a newly scanned login');
    assert.equal(await state(),'online');
    await assert.rejects(api.reportUpload({...collectionEvent,event_id:randomUUID(),event:'upload_error',profile_revision:12}),/明确的登录校验/);
    await new Promise(r=>setTimeout(r,10));
    assert.equal((await api.reportUpload({...collectionEvent,event_id:randomUUID(),source:'verifier',profile_revision:12,observed_at:new Date().toISOString()})).applied,true);
    assert.equal(await state(),'offline');
    await new Promise(r=>setTimeout(r,10));
    const pendingRecovery=await api.startScan(id);
    remote={...remote,auth_invalid:true};
    await api.syncScan(pendingRecovery.id);
    assert.equal(await state(),'offline','scan detects expired saved session before user reauthorizes');
    remote={...remote,state:'succeeded',verified_user_id:uid,profile_path:path.win32.join(defaultProfileRoot,'edge-test-status')};
    await api.syncScan(pendingRecovery.id);
    assert.equal(await state(),'online','successful reauthorization supersedes the same scan job expiry');
    process.env.UPLOAD_STATUS_TOKEN = 'private-test';
    assert.throws(() => api.requireToken(new Request('http://localhost'), 'UPLOAD_STATUS_TOKEN'), /未授权/);
    assert.throws(() => api.requireSameOrigin(new Request('http://localhost', { headers: { Origin: 'http://evil.example' } })), /中台页面/);
    const defaults = require(path.join(dir, 'demo-data.js')).initialSettings;
    assert.throws(() => settings.validateRuntimeSettings({ ...defaults, loginProfileRoot: 'relative/path' }), /绝对路径/);
    assert.throws(() => settings.validateRuntimeSettings({ ...defaults, scanServiceUrl: 'http://user:password@localhost' }), /主机与端口/);
    console.log('PASS: scan identity, uploader/collector/verifier status, cache invalidation, idempotency, stale profile protection, preserved profiles, polling, auth, settings validation');
  } finally {
    global.fetch = realFetch;
    await db.withTransaction(async c => {
      for (const table of ['account_status_event', 'account_scan_job', 'account_login_binding', 'account_profile', 'account_group_assignment', 'account_info']) await c.execute(`DELETE FROM ${table} WHERE account_id=?`, [id]);
    });
    await global.starMysqlPool?.end();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
