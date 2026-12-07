"""Import 30 days plus one baseline from historical Doris, into 3 MySQL tables.
No existing star/ori tables are modified. Sources are read-only.
python scripts/import_account_material_history.py [--baseline YYYY-MM-DD] [--end YYYY-MM-DD]
Existing target tables are refused (no implicit overwrite). Staging tables are
validated before one atomic RENAME publishes all three tables.
"""
import argparse
from collections import Counter,defaultdict
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
import gzip,hashlib,json,os,re,sys,time,uuid
from pathlib import Path
import pymysql
from collect_star_ori import load_env

ROOT=Path(__file__).resolve().parent.parent
CST=timezone(timedelta(hours=8))
DIVISOR=Decimal(1000)
TARGETS=['account_info','account_day_details','material_day_details']
COLS=['account_id','date','task_id','material_id','revenue','views','cumulative_revenue','cumulative_views','is_baseline','stat_date']

def log(event,**kwargs):print(json.dumps({'event':event,**kwargs},ensure_ascii=False,default=str),flush=True)
def connect(prefix,local=False):
 return pymysql.connect(host='127.0.0.1' if local else os.environ[prefix+'_HOST'],port=3306 if local else int(os.environ[prefix+'_PORT']),user=os.environ[prefix+'_USER'],password=os.environ[prefix+'_PASSWORD'],database='mydb' if local else os.environ[prefix+'_DATABASE'],charset='utf8mb4',cursorclass=pymysql.cursors.DictCursor,connect_timeout=15,read_timeout=120,write_timeout=120,autocommit=False)
def rows(c,q,args=()):
 with c.cursor() as cur:cur.execute(q,args);return cur.fetchall()
def execute(c,q,args=()):
 with c.cursor() as cur:return cur.execute(q,args)
def money(value):return Decimal(value)/DIVISOR if value is not None else None

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--baseline');p.add_argument('--end');p.add_argument('--chunk-size',type=int,default=2500);args=p.parse_args()
 if not 1<=args.chunk_size<=10000:raise ValueError('Invalid chunk size')
 load_env(ROOT/'.env.local')
 local=connect('MYSQL',True);source=connect('SOURCE_DORIS');accounts_db=connect('SOURCE_ACCOUNT')
 batch=uuid.uuid4().hex;out=ROOT/'.tools'/('history-import-'+batch);out.mkdir(parents=True)
 stage={name:name+'_load_'+batch[:8] for name in TARGETS}
 report={'batch_id':batch,'started_at':datetime.now(CST).isoformat(),'policy':'latest_non_null_cumulative','money_divisor':1000,'source_raw_integer_preserved':True,'staging_tables':stage}
 try:
  existing=rows(local,"SELECT TABLE_NAME name FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN (%s,%s,%s)",TARGETS)
  if existing:raise ValueError('Target tables already exist; refusing to overwrite')
  latest=rows(source,'SELECT MAX(stat_date) d FROM dwd_tiktok_star_material_report')[0]['d']
  if isinstance(latest,str):latest=date.fromisoformat(latest)
  end=date.fromisoformat(args.end) if args.end else latest
  baseline=date.fromisoformat(args.baseline) if args.baseline else end-timedelta(days=30)
  if end>latest or baseline>=end:raise ValueError('Invalid source date window')
  report.update(baseline=str(baseline),end=str(end),days=(end-baseline).days,source_latest=str(latest))
  log('window',baseline=baseline,end=end)
  # Snapshot source counts/max ETL per date, to detect concurrent source mutation.
  fingerprint_sql='SELECT stat_date,COUNT(*) n,MAX(etl_time) etl,SUM(reward_amount) revenue,SUM(view_count) views FROM dwd_tiktok_star_material_report WHERE stat_date<=%s GROUP BY stat_date ORDER BY stat_date'
  fingerprint=rows(source,fingerprint_sql,(end,))
  report['source_daily_fingerprint']=fingerprint
  log('reading_relations')
  relations=rows(source,'SELECT aweme_id,task_id,item_id,author_id,core_user_id,publish_time,fetched_at FROM dwd_tiktok_star_task_material')
  mapping={};conflicts={}
  for r in relations:
   item=str(r['item_id']);relation=(str(r['aweme_id']).strip(),str(r['task_id']))
   if item in conflicts:conflicts[item].append(r)
   elif item in mapping and mapping[item][0]!=relation:
    conflicts[item]=[mapping.pop(item)[1],r]
   else:mapping[item]=(relation,r)
  del relations
  # Do not choose an arbitrary owner or duplicate revenue across owners.
  with gzip.open(out/'ownership-conflicts.jsonl.gz','wt',encoding='utf-8') as f:
   for item,rs in conflicts.items():f.write(json.dumps({'material_id':item,'relations':rs},ensure_ascii=False,default=str)+'\n')
  metadata=rows(accounts_db,'SELECT id,aweme_id,nick_name,follow_count,is_star,is_deleted,gmt_modified FROM tiktok_account_info WHERE aweme_id IS NOT NULL ORDER BY gmt_modified,id')
  account_meta={}
  for r in metadata:account_meta[str(r['aweme_id']).strip()]=r
  unknown_account={item:info for item,info in mapping.items() if info[0][0] not in account_meta or not info[0][0] or not info[0][1] or info[0][1]=='None'}
  for item in unknown_account:mapping.pop(item)
  report['relations']={'unambiguous_materials':len(mapping),'conflicting_materials':len(conflicts),'unknown_account_or_task_materials':len(unknown_account)}
  log('relation_audit',**report['relations'])
  schema=(ROOT/'sql/account-material-schema.sql').read_text(encoding='utf-8-sig')
  schema=re.sub(r'^--[^\n]*','',schema,flags=re.M)
  for statement in schema.split(';'):
   if not statement.strip():continue
   for name,replacement in stage.items():statement=re.sub(r'\b'+name+r'\b',replacement,statement)
   execute(local,statement)
  local.commit()
  stage_account=stage['account_info'];stage_day=stage['account_day_details'];stage_material=stage['material_day_details']
  # State: latest valid raw integer amount/view, held independently for sparse/null fields.
  state={};source_dates={};excluded=defaultdict(lambda:[0,0]);exclusion_counts=Counter();seen_unmapped=set()
  for field,index in [('reward_amount',0),('view_count',1)]:
   log('reading_baseline',field=field)
   q=f'''SELECT item_id,{field} value,stat_date FROM (
      SELECT item_id,{field},stat_date,ROW_NUMBER() OVER(PARTITION BY item_id ORDER BY stat_date DESC,etl_time DESC) rn
      FROM dwd_tiktok_star_material_report WHERE stat_date<=%s AND {field} IS NOT NULL
   ) ranked WHERE rn=1'''
   for row in rows(source,q,(baseline,)):
    item=str(row['item_id']);s=state.setdefault(item,[None,None]);s[index]=int(row['value']);source_dates.setdefault(item,[None,None])[index]=str(row['stat_date'])
  opening={k:v.copy() for k,v in state.items()}
  def reason(item):
   if item in conflicts:return 'ownership_conflict'
   if item in unknown_account:return 'unknown_account_or_task'
   return 'no_material_relation'
  pending=[];written=0
  insert_sql='INSERT INTO `'+stage_day+'` ('+','.join('`'+c+'`' for c in COLS)+') VALUES ('+','.join(['%s']*len(COLS))+')'
  def flush():
   nonlocal written
   if not pending:return
   with local.cursor() as cur:cur.executemany(insert_sql,pending)
   local.commit();written+=len(pending);pending.clear()
  baseline_sum=[0,0];excluded_baseline=defaultdict(lambda:[0,0]);baseline_n=0
  # Baseline carries balances; revenue/views NULL prevents counting lifetime amounts as one day's income.
  with gzip.open(out/'baseline-raw.jsonl.gz','wt',encoding='utf-8') as f:
   for item,values in state.items():
    f.write(json.dumps({'item_id':item,'reward_amount':values[0],'view_count':values[1],'source_dates':source_dates[item]})+'\n')
    if item not in mapping:
     why=reason(item);exclusion_counts[why]+=1
     for i in (0,1):excluded_baseline[why][i]+=values[i] or 0
     continue
    account,task=mapping[item][0]
    pending.append((account,datetime.combine(baseline,datetime.min.time()),task,item,None,None,money(values[0]),values[1],1,baseline))
    baseline_n+=1
    for i in (0,1):baseline_sum[i]+=values[i] or 0
    if len(pending)>=args.chunk_size:flush()
  flush();log('baseline_written',rows=baseline_n,revenue=money(baseline_sum[0]))
  daily_summary=[];negative_counts=[0,0];first_observation_old=Counter();source_rows=0
  with gzip.open(out/'unresolved-materials.jsonl.gz','wt',encoding='utf-8') as unresolved,gzip.open(out/'period-raw.jsonl.gz','wt',encoding='utf-8') as raw_file:
   for offset in range(1,(end-baseline).days+1):
    day=baseline+timedelta(days=offset)
    data=rows(source,'SELECT item_id,stat_date,reward_amount,view_count,etl_time FROM dwd_tiktok_star_material_report WHERE stat_date=%s',(day,))
    day_ids=set();day_sum=[0,0];day_count=0;day_missing=[0,0]
    data.sort(key=lambda r: (*mapping[str(r['item_id'])][0], str(r['item_id'])) if str(r['item_id']) in mapping else ('~','~',str(r['item_id'])))
    for r in data:
     item=str(r['item_id'])
     if item in day_ids:raise ValueError('Duplicate source material/date')
     day_ids.add(item);source_rows+=1
     raw_file.write(json.dumps(r,default=str)+'\n')
     previous=state.setdefault(item,[None,None]);delta=[None,None]
     for i,field in enumerate(('reward_amount','view_count')):
      value=r[field]
      if value is None:day_missing[i]+=1;continue
      value=int(value);delta[i]=value-(previous[i] or 0);previous[i]=value
     if item not in mapping:
      why=reason(item)
      for i in (0,1):excluded[why][i]+=delta[i] or 0
      if item not in seen_unmapped:
       unresolved.write(json.dumps({'item_id':item,'reason':why,'first_window_date':str(day)})+'\n');seen_unmapped.add(item)
      continue
     account,task=mapping[item][0]
     if item not in opening:
      published=mapping[item][1].get('publish_time')
      if published and str(published)[:10]<=str(baseline):first_observation_old[item]+=1
     # If a field was already known but is absent today, keep its balance and zero change;
     # if never known, leave both balance and delta NULL.
     effective_delta=[d if d is not None else (0 if previous[i] is not None else None) for i,d in enumerate(delta)]
     pending.append((account,datetime.combine(day,datetime.min.time()),task,item,money(effective_delta[0]),effective_delta[1],money(previous[0]),previous[1],0,day));day_count+=1
     for i in (0,1):
      day_sum[i]+=effective_delta[i] or 0
      if effective_delta[i] is not None and effective_delta[i]<0:negative_counts[i]+=1
     if len(pending)>=args.chunk_size:flush()
    flush()
    daily_summary.append({'date':str(day),'source_rows':len(data),'stored_rows':day_count,'revenue_raw_increment':day_sum[0],'view_increment':day_sum[1],'source_null_revenue':day_missing[0],'source_null_views':day_missing[1]})
    log('day_written',**daily_summary[-1])
  report.update(source_window_rows=source_rows,baseline_rows=baseline_n,detail_rows=written-baseline_n,daily=daily_summary,negative_revenue_rows=negative_counts[0],negative_view_rows=negative_counts[1],old_materials_first_observed_in_window=len(first_observation_old))
  # Derive account latest totals from every material's last valid field, not only end-date rows.
  totals=defaultdict(lambda:[None,None]);latest_sum=[0,0];excluded_latest=defaultdict(lambda:[0,0])
  for item,values in state.items():
   if item not in mapping:
    for i in (0,1):excluded_latest[reason(item)][i]+=values[i] or 0
    continue
   account,task=mapping[item][0]
   for i in (0,1):
    if values[i] is not None:totals[account][i]=(totals[account][i] or 0)+values[i];latest_sum[i]+=values[i]
  task_counts={str(r['aweme_id']):int(r['n']) for r in rows(source,'SELECT aweme_id,COUNT(DISTINCT task_id) n FROM dwd_tiktok_star_aweme_task GROUP BY aweme_id')}
  selected_accounts={k for k,r in account_meta.items() if r['is_star']==1 and r['is_deleted']==0}|{info[0][0] for info in mapping.values()}
  values=[]
  for account in sorted(selected_accounts):
   meta=account_meta[account];total=totals.get(account,[None,None])
   values.append((account,money(total[0]),total[1],task_counts.get(account,0),meta.get('follow_count'),'unknown',0,'抖音'))
  with local.cursor() as cur:cur.executemany('INSERT INTO `'+stage_account+'` (account_id,total_revenue,total_views,total_tasks,total_follows,account_status,account_group,platform) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',values)
  local.commit()
  log('mirroring_material_table',rows=written)
  # Both tables get exactly the same facts; index layouts differ.
  for offset in range(0,(end-baseline).days+1):
   day=baseline+timedelta(days=offset)
   execute(local,'INSERT INTO `'+stage_material+'` ('+','.join('`'+c+'`' for c in COLS)+') SELECT '+','.join('`'+c+'`' for c in COLS)+' FROM `'+stage_day+'` WHERE stat_date=%s ORDER BY material_id',(day,));local.commit()
  for i in (0,1):assert baseline_sum[i]+sum(d['revenue_raw_increment' if i==0 else 'view_increment'] for d in daily_summary)==latest_sum[i]
  # Independent source SQL computes latest valid totals, retaining real decreases.
  source_latest=[0,0]
  for field,i in [('reward_amount',0),('view_count',1)]:
   q=f'''SELECT SUM(value) total FROM (SELECT {field} value,ROW_NUMBER() OVER(PARTITION BY item_id ORDER BY stat_date DESC,etl_time DESC) rn FROM dwd_tiktok_star_material_report WHERE stat_date<=%s AND {field} IS NOT NULL) t WHERE rn=1'''
   source_latest[i]=int(rows(source,q,(end,))[0]['total'] or 0)
   assert source_latest[i]==latest_sum[i]+sum(v[i] for v in excluded_latest.values())
  if fingerprint!=rows(source,fingerprint_sql,(end,)):raise ValueError('Source reports changed during import; refusing to publish inconsistent batch')
  checks={}
  for table in (stage_day,stage_material):
   checks[table]=rows(local,'SELECT COUNT(*) n,SUM(is_baseline) baseline,SUM(revenue) revenue,SUM(views) views FROM `'+table+'`')[0]
  assert checks[stage_day]==checks[stage_material]
  assert int(checks[stage_day]['n'])==written
  assert checks[stage_day]['revenue']==money(latest_sum[0]-baseline_sum[0])
  # Full keyed comparison, not just matching totals.
  equalities=' AND '.join('a.`'+c+'` <=> m.`'+c+'`' for c in COLS)
  bad=rows(local,'SELECT COUNT(*) n FROM `'+stage_day+'` a LEFT JOIN `'+stage_material+'` m ON a.material_id=m.material_id AND a.stat_date=m.stat_date WHERE m.material_id IS NULL OR NOT ('+equalities+')')[0]['n']
  assert bad==0
  agg=rows(local,'SELECT SUM(total_revenue) revenue,SUM(total_views) views FROM `'+stage_account+'`')[0]
  assert agg['revenue']==money(latest_sum[0]) and int(agg['views'])==latest_sum[1]
  for table in (stage_day,stage_material):
   bad=rows(local,'SELECT COUNT(*) n FROM (SELECT material_id FROM `'+table+'` GROUP BY material_id HAVING COUNT(DISTINCT account_id)>1 OR COUNT(DISTINCT task_id)>1) t')[0]['n'];assert bad==0
  report.update(status='validated',accounts=len(values),rows_per_day_table=written,baseline_revenue=str(money(baseline_sum[0])),latest_revenue=str(money(latest_sum[0])),period_revenue=str(money(latest_sum[0]-baseline_sum[0])),latest_views=latest_sum[1],baseline_views=baseline_sum[1],period_views=latest_sum[1]-baseline_sum[1],source_latest_revenue=str(money(source_latest[0])),excluded_baseline=dict(excluded_baseline),excluded_latest=dict(excluded_latest),excluded_window_delta=dict(excluded),excluded_baseline_counts=dict(exclusion_counts),matching_tables=True)
  (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
  execute(local,'RENAME TABLE '+','.join('`'+stage[n]+'` TO `'+n+'`' for n in TARGETS));local.commit()
  report['status']='published';report['finished_at']=datetime.now(CST).isoformat()
  (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
  (ROOT/'.tools/history-import-latest.json').write_text(json.dumps({'report':str(out/'report.json'),'batch_id':batch},indent=2),encoding='utf-8')
  log('published',report=str(out/'report.json'),accounts=len(values),rows_per_table=written,baseline=report['baseline_revenue'],period=report['period_revenue'],latest=report['latest_revenue'],excluded_latest=dict(excluded_latest))
 except Exception as exc:
  local.rollback();report.update(status='failed_unpublished',error_type=type(exc).__name__)
  (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
  log('failed',error_type=type(exc).__name__,report=str(out/'report.json'));raise
 finally:local.close();source.close();accounts_db.close()

if __name__=='__main__':main()
