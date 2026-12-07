import path from 'node:path';
import { stat } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import type { PoolConnection, RowDataPacket } from 'mysql2/promise';
import { queryRows, withTransaction } from './mysql';
import { ensureGroupManager } from './group-manager';
import { invalidateStarServerCache } from './star-server-cache';
import type { AccountGroup } from './demo-data';
interface Row extends RowDataPacket { [key: string]: any }
export class GroupError extends Error { constructor(message: string, public status = 400) { super(message); } }
const str=(v:unknown,max:number)=>{if(typeof v!=='string'||v.length>max)throw new GroupError('分组字段格式无效');return v.trim();};
const active=(g:Row)=>Boolean(Number(g.desired_running))||['starting','running','pausing'].includes(g.run_state);
const abs=(p:string)=>path.win32.isAbsolute(p)||path.posix.isAbsolute(p);
function normalize(p:string){return p.replace(/\\/g,'/').replace(/\/$/,'').toLowerCase();}
function validate(v:any){
 if(!v||typeof v!=='object')throw new GroupError('缺少分组信息');
 const id=str(v.id,64),name=str(v.name,100),folder=str(v.folder,1024),profileRoot=str(v.profileRoot,1024),description=str(v.description??'',500),filePattern=str(v.filePattern??'*.mp4,*.mov',255);
 if(!/^group-[a-zA-Z0-9-]+$/.test(id)||!name)throw new GroupError('分组名称或标识无效');
 if(!folder||!abs(folder)||!profileRoot||!abs(profileRoot))throw new GroupError('请填写取片目录和登录态目录的绝对路径');
 if(normalize(profileRoot)===normalize(path.win32.parse(profileRoot).root)||profileRoot==='/')throw new GroupError('登录态目录不能直接使用磁盘根目录');
 if(!filePattern||filePattern.split(',').some((p:string)=>!/^\*\.[a-zA-Z0-9]+$/.test(p.trim())))throw new GroupError('文件匹配格式示例：*.mp4,*.mov');
 if(typeof v.recursive!=='boolean')throw new GroupError('子目录开关无效');
 return {id,name,folder,profileRoot,description,filePattern,recursive:v.recursive};
}
export async function readGroups():Promise<AccountGroup[]>{
 const rows=await queryRows<Row>("SELECT g.*,(SELECT COUNT(*) FROM account_login_binding b JOIN account_info a ON a.account_id=b.account_id WHERE a.account_group=g.id AND b.profile_action<>'none') pending_profiles,(SELECT b.profile_error FROM account_login_binding b JOIN account_info a ON a.account_id=b.account_id WHERE a.account_group=g.id AND b.profile_action<>'none' AND b.profile_error<>'' LIMIT 1) storage_message FROM account_upload_group g WHERE deleted=0 ORDER BY id");
 return rows.map(r=>({id:r.group_key,name:r.name,description:r.description,folder:r.folder,profileRoot:r.profile_root,filePattern:r.file_pattern,recursive:Number(r.recursive_enabled)===1,isDefault:r.system_type==='default',systemType:r.system_type,createdAt:r.created_at.replace(' ','T')+'Z',uploadState:r.run_state,uploadMessage:r.storage_message||r.run_message,pendingProfiles:Number(r.pending_profiles),uploadRequested:Boolean(Number(r.desired_running))}));
}
async function queueMove(c:PoolConnection,accountId:string,root:string){
 await c.execute("UPDATE account_login_binding SET desired_profile_root=?,profile_action=IF(profile_path='','none','move'),profile_revision=profile_revision+1,profile_error='' WHERE account_id=?",[root,accountId]);
}
export async function updateDefaultProfileRoot(c:PoolConnection,root:string){
 if(!root||!abs(root)||normalize(root)===normalize(path.win32.parse(root).root)||root==='/')throw new GroupError('请填写有效的默认组登录态目录');
 const [rows]=await c.execute<Row[]>('SELECT * FROM account_upload_group WHERE id=1 FOR UPDATE');
 if(!rows[0]||normalize(rows[0].profile_root)===normalize(root))return;
 if(active(rows[0]))throw new GroupError('请先暂停默认组，再修改登录态目录');
 const [scanning]=await c.execute<Row[]>("SELECT id FROM account_scan_job WHERE state NOT IN ('succeeded','failed','cancelled') LIMIT 1");
 if(scanning.length)throw new GroupError('当前有账号正在扫码，请完成后再修改默认目录');
 const [others]=await c.execute<Row[]>("SELECT profile_root FROM account_upload_group WHERE id<>1 AND deleted=0 AND profile_root<>''");
 const n=normalize(root);
 if(others.some(g=>n===normalize(g.profile_root)||n.startsWith(normalize(g.profile_root)+'/')||normalize(g.profile_root).startsWith(n+'/')))throw new GroupError('不同分组的登录态目录不能相同或互相包含');
 await c.execute('UPDATE account_upload_group SET profile_root=? WHERE id=1',[root]);
 const [members]=await c.execute<Row[]>('SELECT account_id FROM account_info WHERE account_group=1 ORDER BY account_id FOR UPDATE');
 for(const m of members)await queueMove(c,m.account_id,root);
}
async function save(c:PoolConnection,value:any){
 const g=validate(value);
 const [existing]=await c.execute<Row[]>('SELECT * FROM account_upload_group WHERE group_key=? FOR UPDATE',[g.id]);
 if(existing[0]?.system_type==='offline'||g.id==='group-offline')throw new GroupError('掉线账号组由系统维护，不能修改');
 if(Number(existing[0]?.deleted)===1)throw new GroupError('分组已删除');
 if(existing[0]&&active(existing[0]))throw new GroupError('请先暂停该组，再修改分组设置');
 if(existing[0]){
  const [scanning]=await c.execute<Row[]>("SELECT j.id FROM account_scan_job j LEFT JOIN account_info a ON a.account_id=j.account_id WHERE j.state NOT IN ('succeeded','failed','cancelled') AND (?=1 OR a.account_group=?) LIMIT 1",[existing[0].id,existing[0].id]);
  if(scanning.length)throw new GroupError('该组有账号正在扫码，请完成后再修改');
  const [moving]=await c.execute<Row[]>("SELECT b.account_id FROM account_login_binding b JOIN account_info a ON a.account_id=b.account_id WHERE a.account_group=? AND b.profile_action<>'none' LIMIT 1",[existing[0].id]);
  if(moving.length)throw new GroupError('该组登录态正在迁移或清理，请完成后再修改');
 }
 const [roots]=await c.execute<Row[]>("SELECT profile_root FROM account_upload_group WHERE group_key<>? AND deleted=0 AND profile_root<>''",[g.id]);
 const n=normalize(g.profileRoot);
 if(roots.some(r=>n===normalize(r.profile_root)||n.startsWith(normalize(r.profile_root)+'/')||normalize(r.profile_root).startsWith(n+'/')))throw new GroupError('不同分组的登录态目录不能相同或互相包含');
 await c.execute('INSERT INTO account_upload_group(group_key,name,description,folder,profile_root,file_pattern,recursive_enabled) VALUES(?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE name=VALUES(name),description=VALUES(description),folder=VALUES(folder),profile_root=VALUES(profile_root),file_pattern=VALUES(file_pattern),recursive_enabled=VALUES(recursive_enabled)',[g.id,g.name,g.description,g.folder,g.profileRoot,g.filePattern,g.recursive]);
 if(existing[0]&&normalize(existing[0].profile_root)!==n){
  const [members]=await c.execute<Row[]>('SELECT account_id FROM account_info WHERE account_group=? ORDER BY account_id FOR UPDATE',[existing[0].id]);
  for(const m of members)await queueMove(c,m.account_id,g.profileRoot);
 }
 if(g.id==='group-default')await c.execute("UPDATE app_settings SET value_json=JSON_SET(value_json,'$.loginProfileRoot',?) WHERE namespace='runtime'",[g.profileRoot]);
}
async function assign(c:PoolConnection,accountIds:unknown,groupId:unknown){
 if(!Array.isArray(accountIds)||!accountIds.length||accountIds.length>2000||accountIds.some(id=>typeof id!=='string'||!id||id.length>64))throw new GroupError('请选择有效账号');
 const [groups]=await c.execute<Row[]>('SELECT * FROM account_upload_group WHERE group_key=? AND deleted=0 FOR UPDATE',[str(groupId,64)]);const g=groups[0];
 if(!g||g.system_type==='offline')throw new GroupError('请选择正常上传分组');
 if(active(g))throw new GroupError('请先暂停目标分组，再迁移账号');
 if(!g.folder||!g.profile_root)throw new GroupError('请先设置该组的取片目录和登录态目录');
 for(const id of [...new Set(accountIds)].sort()){
  const [rows]=await c.execute<Row[]>('SELECT a.account_status,a.account_group,g.desired_running,g.run_state FROM account_info a LEFT JOIN account_upload_group g ON g.id=a.account_group WHERE a.account_id=? FOR UPDATE',[id]);
  if(!rows[0])throw new GroupError('账号不存在',404);
  if(rows[0].account_status==='offline')throw new GroupError('掉线账号请先重新扫码，成功后会进入默认组');
  if(active(rows[0]))throw new GroupError('请先暂停账号所在分组，再迁移登录态');
  const [scanning]=await c.execute<Row[]>("SELECT id FROM account_scan_job WHERE account_id=? AND state NOT IN ('succeeded','failed','cancelled') LIMIT 1",[id]);
  if(scanning.length)throw new GroupError('账号正在扫码，请完成后再迁移');
  if(Number(rows[0].account_group)===Number(g.id))continue;
  const [pending]=await c.execute<Row[]>("SELECT profile_action FROM account_login_binding WHERE account_id=? AND profile_action<>'none'",[id]);
  if(pending.length)throw new GroupError('账号登录态正在迁移或清理，请稍后再调整');
  await c.execute('INSERT INTO account_group_assignment(account_id,upload_group_id) VALUES(?,?) ON DUPLICATE KEY UPDATE upload_group_id=VALUES(upload_group_id)',[id,g.id]);
  await c.execute('UPDATE account_info SET account_group=? WHERE account_id=?',[g.id,id]);
  await queueMove(c,id,g.profile_root);
 }
}
export async function syncAccountGroup(c:PoolConnection,accountId:string,status:string,source='',preserveProfile=false){
 if(status==='offline'){
  await c.execute('UPDATE account_info SET account_group=2 WHERE account_id=?',[accountId]);
  if(!preserveProfile)await c.execute("UPDATE account_login_binding SET profile_action=IF(profile_path='','none','delete'),desired_profile_root='',profile_revision=profile_revision+1,profile_error='' WHERE account_id=?",[accountId]);
 }
 if(status==='online'&&source==='scan')await c.execute('UPDATE account_info SET account_group=1 WHERE account_id=?',[accountId]);
 if(status==='offline'||(status==='online'&&source==='scan'))await c.execute('INSERT INTO account_group_assignment(account_id,upload_group_id) VALUES(?,1) ON DUPLICATE KEY UPDATE upload_group_id=1',[accountId]);
}
export async function changeGroups(body:Record<string,unknown>){
 await withTransaction(async c=>{
  await c.execute('SELECT id FROM account_upload_group WHERE id=1 FOR UPDATE');
  if(body.action==='save')return save(c,body.group);
  if(body.action==='assign')return assign(c,body.accountIds,body.groupId);
  if(body.action==='start'||body.action==='pause'){
   const [rows]=await c.execute<Row[]>('SELECT * FROM account_upload_group WHERE group_key=? AND deleted=0 FOR UPDATE',[str(body.groupId,64)]);const g=rows[0];
   if(!g||g.system_type==='offline')throw new GroupError('掉线分组禁止启动上传');
   if(body.action==='pause'){await c.execute("UPDATE account_upload_group SET desired_running=0,run_state=IF(run_state IN ('running','starting','pausing'),'pausing','stopped'),run_message=IF(run_state='pausing','正在停止领取新视频，等待当前上传结束','上传已暂停') WHERE id=?",[g.id]);return;}
   if(active(g))return;
   for(const [label,folder] of [['取片目录',g.folder],['登录态目录',g.profile_root]]){if(!folder||!await stat(folder).then(s=>s.isDirectory()).catch(()=>false))throw new GroupError(label+'不存在或不可访问，请先检查分组设置');}
   const [pending]=await c.execute<Row[]>("SELECT COUNT(*) n FROM account_login_binding b JOIN account_info a ON a.account_id=b.account_id WHERE a.account_group=? AND b.profile_action<>'none'",[g.id]);
   if(Number(pending[0].n))throw new GroupError('登录态正在迁移或清理，完成后才能启动');
   const [ready]=await c.execute<Row[]>("SELECT COUNT(*) n FROM account_info a JOIN account_login_binding b ON b.account_id=a.account_id WHERE a.account_group=? AND a.account_status='online' AND b.enabled=1 AND b.profile_path<>''",[g.id]);
   if(!Number(ready[0].n))throw new GroupError('该组没有已授权账号');
   await c.execute("UPDATE account_upload_group SET desired_running=1,run_state='starting',run_message='正在启动该组上传程序',run_id=?,run_pid=NULL WHERE id=?",[randomUUID(),g.id]);return;
  }
  if(body.action==='delete'){
   const [rows]=await c.execute<Row[]>('SELECT * FROM account_upload_group WHERE group_key=? AND deleted=0 FOR UPDATE',[str(body.groupId,64)]);const g=rows[0];
   if(!g||g.system_type)throw new GroupError('系统分组不能删除');
   if(active(g))throw new GroupError('请先暂停该组再删除');
   const [members]=await c.execute<Row[]>('SELECT account_id,account_status FROM account_info WHERE account_group=? ORDER BY account_id',[g.id]);
   const accountIds=members.map(m=>m.account_id);
   if(accountIds.length){
    const [scanning]=await c.execute<Row[]>(`SELECT j.id FROM account_scan_job j WHERE j.account_id IN (${accountIds.map(()=>'?').join(',')}) AND j.state NOT IN ('succeeded','failed','cancelled') LIMIT 1`,accountIds);
    if(scanning.length)throw new GroupError('组内账号正在扫码，请完成后再删除分组');
    const [moving]=await c.execute<Row[]>(`SELECT b.account_id FROM account_login_binding b WHERE b.account_id IN (${accountIds.map(()=>'?').join(',')}) AND b.profile_action<>'none' LIMIT 1`,accountIds);
    if(moving.length)throw new GroupError('组内登录态正在迁移或清理，请完成后再删除分组');
   }
   const online=members.filter(m=>m.account_status!=='offline').map(m=>m.account_id);
   const offline=members.filter(m=>m.account_status==='offline').map(m=>m.account_id);
   if(online.length)await assign(c,online,'group-default');
   for(const accountId of offline)await syncAccountGroup(c,accountId,'offline');
   await c.execute('UPDATE account_upload_group SET deleted=1,desired_running=0 WHERE id=?',[g.id]);return;
  }
  if(body.action==='importLegacy')return;
  throw new GroupError('不支持的分组操作');
 });
 if(['save','assign','delete'].includes(String(body.action)))invalidateStarServerCache(['directory']);
 if(process.env.STAR_GROUP_MANAGER_DISABLED!=='1')await ensureGroupManager();
}
