import mysql from 'mysql2/promise';
import { mkdir, writeFile } from 'node:fs/promises';
process.loadEnvFile('.env.local');
const config = prefix => ({host:process.env[prefix+'_HOST'],port:Number(process.env[prefix+'_PORT']),user:process.env[prefix+'_USER'],password:process.env[prefix+'_PASSWORD'],database:process.env[prefix+'_DATABASE'],supportBigNumbers:true,bigNumberStrings:true,connectTimeout:10000});
const parse = text => JSON.parse(text.replace(/("(?:\\.|[^"\\])*")|(-?\d{16,})(?=\s*[,}\]])/g,(match,quoted,integer)=>quoted??JSON.stringify(integer)));
function cookieHeader(value) {
 if (typeof value==='string') { const s=value.trim(); if(s.startsWith('{')||s.startsWith('[')||s.startsWith('"')) return cookieHeader(JSON.parse(s)); return s; }
 if(Array.isArray(value))return value.map(cookieHeader).filter(Boolean).join('; ');
 for(const k of ['cookies','cookie','Cookie'])if(value?.[k])return cookieHeader(value[k]);
 if(value?.name!==undefined&&value?.value!==undefined)return value.name+'='+value.value;
 return Object.entries(value??{}).filter(([,v])=>v!==null).map(([k,v])=>k+'='+(typeof v==='object'?v.value:v)).join('; ');
}
function sanitize(value){
 if(Array.isArray(value))return value.map(sanitize);
 if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).map(([k,v])=>[k,/(cookie|token|session|password|secret|mobile|phone)/i.test(k)?'[redacted]':sanitize(v)]));
 return value;
}
const ordersOnly=process.argv.includes('--orders-only');
const requestedTask=process.argv.find(value=>value.startsWith('--task-id='))?.slice(10);
if(requestedTask&&!/^\d+$/.test(requestedTask))throw new Error('Invalid task ID');
const output='.tools/star-upstream-sample';
await mkdir(output,{recursive:true});
const local=await mysql.createConnection(config('MYSQL'));
let source;
const summary={sampledAt:new Date().toISOString(),mode:'bounded-read-only',requests:[]};
try{
 const [seeds]=await local.execute('SELECT aweme_id,task_id,item_id FROM star_task_material WHERE aweme_id=? LIMIT 3',['77136984938']);
 if(!seeds.length)throw new Error('No local sample seed');
 source=await mysql.createConnection(config('SOURCE_ACCOUNT'));
 const [accounts]=await source.execute('SELECT aweme_id,nick_name,cookie_content FROM tiktok_account_info WHERE aweme_id=? AND is_deleted=0 AND is_star=1 AND cookie_content IS NOT NULL LIMIT 1',[seeds[0].aweme_id]);
 if(!accounts.length)throw new Error('No authorized sample credential');
 const account=accounts[0]; summary.accountId=account.aweme_id;summary.accountName=account.nick_name;
 const headers={Cookie:cookieHeader(account.cookie_content),Accept:'*/*','Content-Type':'application/json','User-Agent':'Mozilla/5.0',Referer:'https://creator.douyin.com/'};
 async function get(code,path,params){
  const started=Date.now(); const url=new URL(path,'https://creator.douyin.com');Object.entries(params??{}).forEach(([k,v])=>url.searchParams.set(k,String(v)));
  try{
   const response=await fetch(url,{headers,signal:AbortSignal.timeout(20000),redirect:'error'});const text=await response.text();let body;
   try{body=parse(text);}catch{summary.requests.push({code,httpStatus:response.status,bytes:text.length,ms:Date.now()-started,parseError:true});return null;}
   await writeFile(output+'/'+code+'.json',JSON.stringify({endpoint:path,params,accountId:account.aweme_id,fetchedAt:new Date().toISOString(),httpStatus:response.status,response:sanitize(body)},null,2));
   const status=body.base_resp?.status_code??body.BaseResp?.StatusCode??body.status_code??body.code;
   const record={code,httpStatus:response.status,businessStatus:status,keys:Object.keys(body),rows:body.orders?.length??body.mission_cards?.length??body.items?.length,ms:Date.now()-started};summary.requests.push(record);console.log(JSON.stringify(record));return body;
  }catch(error){const record={code,error:error.name,ms:Date.now()-started};summary.requests.push(record);console.log(JSON.stringify(record));return null;}
 }
 const tasks=ordersOnly?null:await get('tasks','/aweme/v1/creator/mission/mine/card/list/',{cursor:0,limit:3});
 const taskId=requestedTask??tasks?.mission_cards?.[0]?.id_str??String(seeds[0].task_id);
 const orders=await get(ordersOnly?'earning-orders':'orders','/web/api/third_party/star/gw/api/challenge/author_get_challenge_order_list',{challenge_id:taskId,page:1,limit:3});
 const items=(orders?.orders??[]).map(row=>String(row.item?.item_id??row.star_task_item_info?.item_id)).filter(id=>/^\d+$/.test(id)).slice(0,3);
 if(!ordersOnly)await get('metrics','/web/api/creator/item/mget',{ids:(items.length?items:seeds.map(row=>row.item_id)).join(','),fields:'metrics'});
 if(!ordersOnly)await get('account','/aweme/v1/creator/user/info/');
 summary.selectedTaskId=taskId;
 summary.orderPreview=(orders?.orders??[]).slice(0,3).map(row=>({item:row.item,star_task_item_info:row.star_task_item_info}));
} catch(error){summary.error=error.code??error.name;console.log('Sample setup failed:',summary.error);}
finally{await source?.end();await local.end();await writeFile(output+(ordersOnly?'/summary-earning.json':'/summary.json'),JSON.stringify(summary,null,2));}
