let defaultProfileRoot;
process.env.STAR_GROUP_MANAGER_DISABLED='1';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const ts = require('typescript');
require('@next/env').loadEnvConfig(process.cwd(), true);
const dir = path.resolve('.tools/enrollment-tests'); fs.mkdirSync(dir,{recursive:true});
for (const name of ['account-login','group-manager','account-groups','mysql','runtime-settings','demo-data']) fs.writeFileSync(path.join(dir,name+'.js'),ts.transpileModule(fs.readFileSync('lib/'+name+'.ts','utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,esModuleInterop:true}}).outputText);
const api = require(path.join(dir,'account-login.js')), db = require(path.join(dir,'mysql.js'));
const runtime = require(path.join(dir,'runtime-settings.js'));
runtime.readRuntimeSettings = async () => ({loginProfileRoot:'D:/test-profile-root',scanServiceUrl:'http://127.0.0.1:18765'});
process.env.SCAN_SERVICE_TOKEN='test-only';
const ids = Array.from({length:5},()=> 'test-enroll-'+randomUUID()), uid='uid-'+randomUUID();
const jobs = new Map(), createdIds = [], actualFetch=global.fetch;
global.fetch=async(url,options)=>{
  if(options.method==='POST'){
    const body=JSON.parse(options.body);
    assert.equal(body.profile_root,defaultProfileRoot);
    if(!jobs.has(body.idempotency_key)){
      jobs.set(body.idempotency_key,{id:body.idempotency_key,account_id:'enroll:'+body.idempotency_key,expected_user_id:'',mode:'enroll',business_account_id:body.account_id,state:'waiting_scan',message:'waiting'});
      createdIds.push(body.idempotency_key);
    }
    return Response.json({ok:true,job:jobs.get(body.idempotency_key)});
  }
  return Response.json({ok:true,job:jobs.get(new URL(url).searchParams.get('job_id'))});
};
const account=async id=>(await db.queryRows('SELECT * FROM account_info WHERE account_id=?',[id]))[0];
const bound=async id=>(await db.queryRows('SELECT * FROM account_login_binding WHERE account_id=?',[id]))[0];
const succeed=(job,id,user)=>Object.assign(jobs.get(job.id),{state:'succeeded',verified_account_id:id,verified_user_id:user,registered_account_id:user,message:'verified',account_profile:{account_id:id,user_id:user,nickname:'真实名称',avatar_url:'https://example.test/avatar.jpg',followers:123,following_count:0,total_favorited:456,signature:'简介',collected_at:new Date().toISOString()}});
(async()=>{
 try {
  defaultProfileRoot=(await db.queryRows("SELECT profile_root FROM account_upload_group WHERE id=1"))[0].profile_root;
  const first=await api.startNewScan('',randomUUID());
  assert.equal(await account(ids[0]),undefined);
  await api.syncScan(first.id);
  assert.equal(await bound(ids[0]),undefined);
  const duplicate=await api.startNewScan('',randomUUID());
  assert.equal(duplicate.id,first.id); assert.equal(createdIds.length,1);
  succeed(first,ids[0],uid);
  assert.equal((await api.syncScan(first.id)).state,'succeeded');
  assert.equal((await account(ids[0])).account_status,'online');
  assert.equal((await account(ids[0])).total_revenue,null);
  assert.equal((await bound(ids[0])).expected_user_id,uid);
  assert.equal((await db.queryRows('SELECT nickname FROM account_profile WHERE account_id=?',[ids[0]]))[0].nickname,'真实名称');
  assert.equal(Number((await account(ids[0])).total_follows),123);
  await db.withTransaction(c=>api.saveAccountProfile(c,ids[0],uid,{account_id:ids[0],user_id:uid,nickname:'过期资料',followers:1,collected_at:new Date(Date.now()-60000).toISOString()}));
  assert.equal(Number((await account(ids[0])).total_follows),123);
  await assert.rejects(db.withTransaction(c=>api.saveAccountProfile(c,ids[0],uid,{account_id:ids[1],user_id:uid,collected_at:new Date().toISOString()})),/身份/);
  assert.equal((await api.startNewScan('',first.id)).id,first.id);
  await api.syncScan(first.id);
  assert.equal(Number((await db.queryRows('SELECT COUNT(*) n FROM account_login_binding WHERE account_id=?',[ids[0]]))[0].n),1);
  await db.withTransaction(c=>c.execute("INSERT INTO account_info(account_id,total_revenue,account_status) VALUES(?,123.456,'offline')",[ids[1]]));
  await assert.rejects(api.startScan(ids[1]),e=>e.code==='account_unbound');
  const existing=await api.startNewScan(ids[1],randomUUID());
  assert.equal((await account(ids[1])).account_status,'offline'); assert.equal(await bound(ids[1]),undefined);
  succeed(existing,ids[1],uid+'-2'); await api.syncScan(existing.id);
  assert.equal(Number((await account(ids[1])).total_revenue),123.456);
  const wrong=await api.startNewScan(ids[2],randomUUID()); succeed(wrong,ids[3],uid+'-3');
  assert.equal((await api.syncScan(wrong.id)).state,'failed');
  assert.equal(await account(ids[2]),undefined); assert.equal(await account(ids[3]),undefined);
  const conflict=await api.startNewScan(ids[2],randomUUID()); succeed(conflict,ids[2],uid);
  assert.equal((await api.syncScan(conflict.id)).state,'failed');
  assert.equal(await account(ids[2]),undefined); assert.equal((await bound(ids[0])).expected_user_id,uid);
  const failure=await api.startNewScan(ids[4],randomUUID()); Object.assign(jobs.get(failure.id),{state:'failed',error_code:'scan_timeout'});
  assert.equal((await api.syncScan(failure.id)).state,'failed');
  assert.equal(await bound(ids[4]),undefined); assert.equal(await account(ids[4]),undefined);
  console.log('PASS: auto identity, success-only binding, existing revenue preserved, duplicate resume, wrong account, UID conflict, failed enrollment, unbound routing');
 } finally {
  global.fetch=actualFetch;
  await db.withTransaction(async c=>{
    for(const id of createdIds)await c.execute('DELETE FROM account_scan_job WHERE id=?',[id]);
    for(const id of ids)for(const table of ['account_status_event','account_login_binding','account_profile','account_group_assignment','account_info'])await c.execute('DELETE FROM '+table+' WHERE account_id=?',[id]);
  });
  await global.starMysqlPool?.end();
 }
})().catch(e=>{console.error(e);process.exitCode=1;});
