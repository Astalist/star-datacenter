#!/usr/bin/env python3
"""Single-file Douyin Star raw collector -> MySQL ori_* tables.

Python 3.10+; pip install requests pymysql
python collect_star_ori.py --env-file .env.local --account-id YOUR_ID --days 7
python collect_star_ori.py --env-file .env.local --all-accounts --days 7

Dates select PUBLICATION dates (Asia/Shanghai), NOT historical metric dates.
All responses are current snapshots. No Kafka, Doris, Java or Next.js required.
See --help. No credentials in this file; no login/update/delete API is called.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid
from datetime import date, datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
BASE = 'https://creator.douyin.com'
PATHS = {
    'account': '/aweme/v1/creator/user/info/',
    'works': '/janus/douyin/creator/pc/work_list',
    'tasks': '/aweme/v1/creator/mission/mine/card/list/',
    'orders': '/web/api/third_party/star/gw/api/challenge/author_get_challenge_order_list',
    'metrics': '/web/api/creator/item/mget',
}
TABLES = ('ori_star_collect_run', 'ori_star_raw_response', 'ori_star_raw_record')

def js(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)

def now():
    return datetime.now(CST).replace(tzinfo=None)

def load_env(path):
    """Small dotenv reader; env vars override file. Does not expand/evaluate text."""
    if not path.is_file():
        raise ValueError('Configuration file not found; pass --env-file')
    for raw in path.read_text(encoding='utf-8-sig').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[7:].lstrip()
        key, sep, value = line.partition('=')
        if not sep or not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', key.strip()):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        else:
            value = re.split(r'\s+#', value, maxsplit=1)[0]
        os.environ.setdefault(key.strip(), value)

def env(name, default=None):
    value = os.environ.get(name, default)
    if value is None or value == '':
        raise ValueError('Missing configuration: ' + name)
    return value

def cookie_header(value):
    if isinstance(value, str):
        value = value.strip()
        if value.startswith(('{', '[', '"')):
            return cookie_header(json.loads(value))
        if '\r' in value or '\n' in value:
            raise ValueError('Invalid cookie header')
        return value
    if isinstance(value, list):
        return '; '.join(filter(None, (cookie_header(item) for item in value)))
    if not isinstance(value, dict):
        raise ValueError('Unsupported cookie format')
    for key in ('cookies', 'cookie', 'Cookie'):
        if key in value:
            return cookie_header(value[key])
    if 'name' in value and 'value' in value:
        return cookie_header(str(value['name']) + '=' + str(value['value']))
    return cookie_header('; '.join(str(key) + '=' + str(val.get('value', '') if isinstance(val, dict) else val)
                                  for key, val in value.items() if val is not None))

def publication_time(value):
    """Source timestamps are seconds; accept millisecond values without floats."""
    try:
        stamp = int(value)
        if stamp > 100_000_000_000:
            stamp //= 1000
        if stamp <= 0:
            return None
        return datetime.fromtimestamp(stamp, CST)
    except (ValueError, TypeError, OSError, OverflowError):
        return None

def in_window(value, start, end):
    dt = publication_time(value)
    return dt if dt and start <= dt < end else None

def business_status(body):
    if not isinstance(body, dict):
        return None
    codes = []
    for key in ('BaseResp', 'base_resp'):
        nested = body.get(key)
        if isinstance(nested, dict):
            for field in ('StatusCode', 'status_code', 'statusCode'):
                if nested.get(field) is not None:
                    codes.append(str(nested[field]))
                    break
    for field in ('status_code', 'code'):
        if body.get(field) is not None:
            codes.append(str(body[field]))
    return next((code for code in codes if code != '0'), codes[0] if codes else None)

def more(value):
    return value is True or value == 1 or value == '1' or value == 'true'

class LimitReached(Exception):
    pass

class AccountRequestFailed(Exception):
    pass

class Collector:
    def __init__(self, args, db, requests_module):
        self.args, self.db = args, db
        self.session = requests_module.Session()
        self.session.headers.update({'Accept': '*/*', 'User-Agent': env('STAR_USER_AGENT', 'Mozilla/5.0'), 'Referer': BASE + '/'})
        self.run_id = uuid.uuid4().hex
        self.end_date = date.fromisoformat(args.end_date) if args.end_date else datetime.now(CST).date()
        if self.end_date > datetime.now(CST).date():
            raise ValueError('--end-date cannot be in the future')
        self.start = datetime.combine(self.end_date - timedelta(days=args.days-1), datetime.min.time(), CST)
        self.end = datetime.combine(self.end_date + timedelta(days=1), datetime.min.time(), CST)
        self.counts = {'requests': 0, 'responses': 0, 'records': 0, 'accounts_completed': 0, 'accounts_failed': 0, 'works': 0, 'orders': 0, 'metrics': 0, 'tasks': 0, 'account': 0}
        self.issues = []
        self.last_request = 0.0

    def sql(self, sql, params=()):
        with self.db.cursor() as cur:
            cur.execute(sql, params)
            return cur.lastrowid

    def initialize(self, account_ids):
        ddl = [
            '''CREATE TABLE IF NOT EXISTS ori_star_collect_run (
                run_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
                started_at DATETIME(6) NOT NULL, finished_at DATETIME(6) NULL,
                published_from DATE NOT NULL, published_through DATE NOT NULL,
                status VARCHAR(24) NOT NULL, scope_json JSON NOT NULL, summary_json JSON NULL,
                KEY idx_ori_run_started (started_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin''',
            '''CREATE TABLE IF NOT EXISTS ori_star_raw_response (
                response_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
                run_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
                api_code VARCHAR(24) NOT NULL, account_id VARCHAR(64) NOT NULL,
                task_id VARCHAR(64) NULL, endpoint VARCHAR(255) NOT NULL,
                request_params JSON NOT NULL, request_hash CHAR(64) NOT NULL,
                attempt SMALLINT UNSIGNED NOT NULL, fetched_at DATETIME(6) NOT NULL,
                http_status SMALLINT NULL, business_status VARCHAR(64) NULL,
                success TINYINT(1) NOT NULL, elapsed_ms INT UNSIGNED NOT NULL,
                body_sha256 CHAR(64) NULL, resp_body LONGBLOB NULL,
                error_code VARCHAR(80) NULL,
                UNIQUE KEY uk_ori_request (run_id,request_hash,attempt),
                KEY idx_ori_response_run (run_id,api_code),
                KEY idx_ori_response_scope (account_id,task_id,fetched_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin''',
            '''CREATE TABLE IF NOT EXISTS ori_star_raw_record (
                record_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
                run_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
                response_id BIGINT UNSIGNED NOT NULL, api_code VARCHAR(24) NOT NULL,
                account_id VARCHAR(64) NOT NULL, task_id VARCHAR(64) NULL,
                item_id VARCHAR(64) NULL, order_id VARCHAR(64) NULL,
                record_key CHAR(64) NOT NULL, published_at DATETIME NULL,
                fetched_at DATETIME(6) NOT NULL, raw_json LONGTEXT NOT NULL,
                UNIQUE KEY uk_ori_record (run_id,record_key),
                KEY idx_ori_record_item (account_id,item_id,fetched_at),
                KEY idx_ori_record_publication (api_code,published_at),
                KEY idx_ori_record_response (response_id),
                KEY idx_ori_record_run (run_id,api_code)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin'''
        ]
        for query in ddl:
            self.sql(query)
        scope = {'mode': 'publication_window_current_snapshot', 'account_ids': account_ids,
                 'task_ids': self.args.task_id, 'max_requests': self.args.max_requests,
                 'max_tasks_per_account': self.args.max_tasks, 'max_pages_per_list': self.args.max_pages,
                 'days': self.args.days, 'timezone': 'Asia/Shanghai', 'historical_backfill': False}
        self.sql('INSERT INTO ori_star_collect_run (run_id,started_at,published_from,published_through,status,scope_json) VALUES (%s,%s,%s,%s,%s,%s)',
                 (self.run_id, now(), self.start.date(), self.end_date, 'running', js(scope)))
        self.db.commit()

    def issue(self, code, account_id=None):
        self.issues.append({'code': code, 'account_id': account_id})
        print(js({'warning': code, 'account_id': account_id}), flush=True)

    def report_auth_failure(self, account_id):
        # Standalone copies have no datacenter binding. In this workspace, verify
        # the active local profile so an obsolete source Cookie cannot log it out.
        if os.environ.get('UPLOAD_STATUS_TOKEN') and Path(__file__).with_name('account_auth_status.py').is_file():
            from account_auth_status import confirm_active_profile_failure
            confirm_active_profile_failure(account_id)

    def get(self, code, account_id, params=None, task_id=None):
        params = params or {}
        request_hash = hashlib.sha256(js([code, account_id, sorted(params.items())]).encode()).hexdigest()
        for attempt in range(1, self.args.retries + 2):
            if self.counts['requests'] >= self.args.max_requests:
                raise LimitReached('request_limit')
            time.sleep(max(0, self.args.interval - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            self.counts['requests'] += 1
            started, fetched_at = time.monotonic(), now()
            raw = body = status = http_status = error = None
            try:
                response = self.session.get(BASE + PATHS[code], params=params, timeout=(10, self.args.timeout), allow_redirects=False)
                raw, http_status = response.content, response.status_code
                try:
                    body = json.loads(raw)
                    status = business_status(body)
                    if status != '0':
                        error = ('login_required' if code == 'account' and status == '8'
                                 else 'business_status_' + str(status))
                except (ValueError, UnicodeError):
                    error = 'invalid_json'
                if http_status != 200:
                    error = 'http_' + str(http_status)
            except Exception as exc:
                # No exception text: some HTTP exceptions include credential-bearing URLs/headers.
                error = type(exc).__name__
            elapsed = int((time.monotonic()-started)*1000)
            ok = http_status == 200 and status == '0' and isinstance(body, dict)
            response_id = self.sql('''INSERT INTO ori_star_raw_response
                (run_id,api_code,account_id,task_id,endpoint,request_params,request_hash,attempt,fetched_at,
                 http_status,business_status,success,elapsed_ms,body_sha256,resp_body,error_code)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (self.run_id,code,account_id,task_id,PATHS[code],js(params),request_hash,attempt,fetched_at,
                 http_status,status,ok,elapsed,hashlib.sha256(raw).hexdigest() if raw is not None else None,raw,error))
            self.db.commit()
            self.counts['responses'] += 1
            if self.args.verbose or not ok or self.counts['requests'] <= 2 or self.counts['requests'] % 25 == 0:
                print(js({'request':self.counts['requests'],'api':code,'account':account_id,'http':http_status,'business':status,'ok':ok,'ms':elapsed}), flush=True)
            if ok:
                return body, response_id, fetched_at
            if http_status == 401 or (http_status == 200 and status == '8'):
                self.report_auth_failure(account_id)
            retryable = http_status is None or http_status == 429 or (http_status is not None and http_status >= 500)
            if retryable and attempt <= self.args.retries:
                time.sleep(min(2**attempt, 10))
                continue
            self.issue(code + ':' + str(error), account_id)
            raise AccountRequestFailed(code)

    def record(self, code, account, response_id, fetched_at, row, item=None, task=None, order=None, published=None):
        key = hashlib.sha256(js([code,account,task,item,order]).encode()).hexdigest()
        self.sql('''INSERT INTO ori_star_raw_record
            (run_id,response_id,api_code,account_id,task_id,item_id,order_id,record_key,published_at,fetched_at,raw_json)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE response_id=VALUES(response_id),fetched_at=VALUES(fetched_at),raw_json=VALUES(raw_json),published_at=VALUES(published_at)''',
            (self.run_id,response_id,code,account,task,item,order,key,published.replace(tzinfo=None) if published else None,fetched_at,js(row)))
        self.counts[code] += 1
        self.counts['records'] += 1

    def work_items(self, account):
        selected, seen_cursors = {}, set()
        params = {'count': 40, 'min_cursor': int(self.start.timestamp()*1000)}
        for page in range(self.args.max_pages):
            body, response_id, fetched_at = self.get('works', account, params)
            rows = body.get('aweme_list')
            if not isinstance(rows, list):
                self.issue('works_missing_list', account)
                return selected
            for row in rows:
                item = str(row.get('aweme_id') or row.get('item_id') or '')
                published = in_window(row.get('create_time'), self.start, self.end)
                if publication_time(row.get('create_time')) is None:
                    self.issue('work_missing_publication_time', account)
                if item.isdigit() and published:
                    selected[item] = published
                    self.record('works', account, response_id, fetched_at, row, item=item, published=published)
            self.db.commit()
            if 'has_more' not in body:
                self.issue('works_missing_pagination', account)
                return selected
            if not more(body.get('has_more')):
                return selected
            cursor = body.get('max_cursor')
            if cursor is None or str(cursor) in seen_cursors:
                self.issue('works_invalid_pagination', account)
                return selected
            seen_cursors.add(str(cursor))
            params = {**params, 'max_cursor': cursor}
        self.issue('works_page_limit', account)
        return selected

    def task_inventory(self, account):
        if self.args.task_id:
            return list(dict.fromkeys(self.args.task_id))
        tasks, seen_cursors, cursor = [], set(), 0
        for page in range(self.args.max_pages):
            body, response_id, fetched_at = self.get('tasks', account, {'cursor':cursor,'limit':50})
            rows = body.get('mission_cards')
            if not isinstance(rows, list):
                self.issue('tasks_missing_list', account)
                return tasks
            for row in rows:
                task = str(row.get('id_str') or '')
                if task.isdigit() and task not in tasks:
                    tasks.append(task)
                    self.record('tasks', account, response_id, fetched_at, row, task=task)
            self.db.commit()
            if 'has_more' not in body:
                self.issue('tasks_missing_pagination', account)
                return tasks
            if not more(body.get('has_more')):
                return tasks
            cursor = body.get('next_cursor')
            if cursor is None or str(cursor) in seen_cursors:
                self.issue('tasks_invalid_pagination', account)
                return tasks
            seen_cursors.add(str(cursor))
        self.issue('tasks_page_limit', account)
        return tasks

    def orders(self, account, task, selected):
        # Never stop by task start date: an old task can have new publications.
        seen_pages = set()
        for page in range(1, self.args.max_pages+1):
            body, response_id, fetched_at = self.get('orders',account,{'challenge_id':task,'page':page,'limit':50},task)
            rows = body.get('orders')
            if not isinstance(rows,list):
                self.issue('orders_missing_list',account)
                return
            page_key = hashlib.sha256(js(rows).encode()).hexdigest()
            if rows and page_key in seen_pages:
                self.issue('orders_repeated_page',account)
                return
            seen_pages.add(page_key)
            for row in rows:
                info, item_data, order_data = row.get('star_task_item_info') or {},row.get('item') or {},row.get('order') or {}
                item = str(item_data.get('item_id') or info.get('item_id') or '')
                published = selected.get(item) or in_window(info.get('publish_time'),self.start,self.end)
                if not item.isdigit() or not published:
                    continue
                if info.get('task_id') and str(info['task_id']) != task:
                    self.issue('request_response_task_mismatch',account)
                selected[item] = published
                self.record('orders',account,response_id,fetched_at,row,item=item,task=task,order=str(order_data.get('id') or ''),published=published)
            self.db.commit()
            pagination = body.get('pagination')
            if not isinstance(pagination,dict) or 'has_more' not in pagination:
                self.issue('orders_missing_pagination',account)
                return
            if not more(pagination['has_more']):
                return
        self.issue('orders_page_limit',account)

    def collect_account(self, credential):
        account = str(credential['aweme_id'])
        self.session.cookies.clear()
        try:
            try:
                self.session.headers['Cookie'] = cookie_header(credential['cookie_content'])
            except (ValueError, TypeError):
                self.issue('invalid_cookie_format', account)
                raise AccountRequestFailed('credential')
            body, response_id, fetched_at = self.get('account',account)
            profile = body.get('user_profile')
            returned_account = str(profile.get('unique_id') or '').strip() if isinstance(profile, dict) else ''
            if not returned_account or returned_account != account:
                self.issue('account_identity_missing' if not returned_account else 'account_identity_mismatch', account)
                # The HTTP response is retained, but never attribute another account's records to this ID.
                raise AccountRequestFailed('account_identity')
            self.record('account',account,response_id,fetched_at,body)
            self.db.commit()
            selected = self.work_items(account)
            # Orders independently discover recent publications, even when work_list is empty.
            tasks = self.task_inventory(account)
            if self.args.max_tasks and len(tasks)>self.args.max_tasks:
                self.issue('task_limit',account)
                tasks = tasks[:self.args.max_tasks]
            for task in tasks:
                self.orders(account,task,selected)
            item_ids=list(selected)
            for i in range(0,len(item_ids),50):
                batch=item_ids[i:i+50]
                body,response_id,fetched_at=self.get('metrics',account,{'ids':','.join(batch),'fields':'metrics'})
                returned=set()
                for row in body.get('items') or []:
                    item=str(row.get('id') or '')
                    if item in batch:
                        returned.add(item)
                        self.record('metrics',account,response_id,fetched_at,row,item=item,published=selected[item])
                self.db.commit()
                if set(batch)-returned:
                    self.issue('metrics_missing_requested_items',account)
            self.counts['accounts_completed']+=1
        except AccountRequestFailed:
            self.counts['accounts_failed']+=1
        finally:
            self.session.headers.pop('Cookie',None)
            self.session.cookies.clear()

    def finish(self):
        with self.db.cursor() as cur:
            cur.execute('SELECT api_code,COUNT(*) n FROM ori_star_raw_record WHERE run_id=%s GROUP BY api_code',(self.run_id,))
            actual={row['api_code']:row['n'] for row in cur.fetchall()}
        self.counts['records']=sum(actual.values())
        status='partial' if self.issues else 'complete'
        if not self.counts['accounts_completed'] and self.counts['accounts_failed']:
            status='failed'
        summary={'counts':self.counts,'stored_records':actual,'issues':self.issues}
        self.sql('UPDATE ori_star_collect_run SET finished_at=%s,status=%s,summary_json=%s WHERE run_id=%s',(now(),status,js(summary),self.run_id))
        self.db.commit()
        result={'run_id':self.run_id,'status':status,'published_from':str(self.start.date()),'published_through':str(self.end_date),**summary}
        print(js(result),flush=True)
        self.session.close()
        return 0 if status=='complete' else 2


def credentials(args,pymysql):
    if args.credentials_file:
        data=json.loads(Path(args.credentials_file).read_text(encoding='utf-8-sig'))
        rows=data if isinstance(data,list) else data.get('accounts',[])
        if not isinstance(rows,list):raise ValueError('credentials file must contain an accounts list')
    else:
        table=env('SOURCE_ACCOUNT_TABLE','tiktok_account_info')
        if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*',table):raise ValueError('Invalid source account table')
        source=pymysql.connect(host=env('SOURCE_ACCOUNT_HOST'),port=int(env('SOURCE_ACCOUNT_PORT','3306')),
            user=env('SOURCE_ACCOUNT_USER'),password=env('SOURCE_ACCOUNT_PASSWORD'),database=env('SOURCE_ACCOUNT_DATABASE'),
            charset='utf8mb4',cursorclass=pymysql.cursors.DictCursor,connect_timeout=10,read_timeout=30,write_timeout=30)
        try:
            sql='SELECT aweme_id,cookie_content FROM `'+table+'` WHERE is_deleted=0 AND is_star=1 AND cookie_content IS NOT NULL AND TRIM(cookie_content)<>%s'
            values=['']
            if args.account_id:
                sql+=' AND aweme_id IN ('+','.join(['%s']*len(args.account_id))+')';values.extend(args.account_id)
            sql+=' ORDER BY id ASC'
            if not args.all_accounts and not args.account_id:sql+=' LIMIT 1'
            with source.cursor() as cur:cur.execute(sql,values);rows=cur.fetchall()
        finally:source.close()
    selected={str(row['aweme_id']):row for row in rows if row.get('aweme_id') and row.get('cookie_content')}
    if args.account_id:
        if set(args.account_id)-set(selected):raise ValueError('Some requested accounts have no credential')
        selected={key:selected[key] for key in dict.fromkeys(args.account_id)}
    elif not args.all_accounts:
        selected=dict(list(selected.items())[:1])
    if not selected:raise ValueError('No eligible accounts')
    return list(selected.values())


def parser():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--env-file',type=Path,help='dotenv path; otherwise script directory/.env.local or ../.env.local')
    p.add_argument('--credentials-file',help='Optional local JSON list: [{"aweme_id":"...","cookie_content":{...}}]')
    group=p.add_mutually_exclusive_group()
    group.add_argument('--account-id',action='append',help='Repeat for multiple accounts; omit to sample first eligible account')
    group.add_argument('--all-accounts',action='store_true',help='Explicitly collect all eligible accounts')
    p.add_argument('--task-id',action='append',help='Optional known task(s); restrict order scan to these tasks, skip task inventory')
    p.add_argument('--days',type=int,default=7,help='Inclusive publication calendar days, default 7')
    p.add_argument('--end-date',help='Publication end date YYYY-MM-DD (default today in Shanghai); metrics are still current')
    p.add_argument('--mysql-host',default='127.0.0.1')
    p.add_argument('--mysql-port',type=int,default=3306)
    p.add_argument('--database',default='mydb')
    p.add_argument('--interval',type=float,default=0.3,help='Minimum interval between request starts, seconds')
    p.add_argument('--timeout',type=int,default=25,help='HTTP read timeout seconds')
    p.add_argument('--retries',type=int,default=2,help='Retry transport/429/5xx only; expired login is not retried')
    p.add_argument('--max-requests',type=int,default=10000,help='Safety limit; hitting it marks run partial')
    p.add_argument('--max-pages',type=int,default=500,help='Per-list page limit; hitting it marks run partial')
    p.add_argument('--max-tasks',type=int,default=0,help='Per-account task cap for tests; 0 means unlimited; truncation marks partial')
    p.add_argument('--verbose',action='store_true',help='Log every request (default: progress every 25 requests)')
    p.add_argument('--self-test',action='store_true',help='Run local parsing/date tests only, no API/DB calls')
    return p


def self_test():
    start=datetime(2026,11,6,tzinfo=CST);end=datetime(2026,11,13,tzinfo=CST)
    assert in_window(int(start.timestamp()),start,end)==start
    assert in_window(int(end.timestamp())-1,start,end)
    assert in_window(int(end.timestamp()),start,end) is None
    assert in_window(int(start.timestamp())-1,start,end) is None
    assert in_window(None,start,end) is None
    assert publication_time(1794462532000)==publication_time(1794462532)
    assert cookie_header({'cookies':[{'name':'a','value':'b'}]})=='a=b'
    assert cookie_header('{"a":{"value":"b"}}')=='a=b'
    assert business_status({'BaseResp':{'StatusCode':0},'status_code':1})=='1'
    assert json.loads('{"item_id":7701673562171591977}')['item_id']==7701673562171591977
    assert not more('false') and more(1)
    print('PASS: publication boundaries, timestamp units, cookie formats, business status, exact large IDs')


def main():
    args=parser().parse_args()
    if args.self_test:self_test();return 0
    if not 1<=args.days<=366 or args.interval<0 or args.timeout<1 or args.retries<0 or args.max_requests<1 or args.max_pages<1 or args.max_tasks<0:
        raise ValueError('Invalid limits')
    if args.task_id and any(not value.isdigit() for value in args.task_id):raise ValueError('Invalid task ID')
    paths=[Path(__file__).resolve().parent/'.env.local',Path(__file__).resolve().parent.parent/'.env.local',Path.cwd()/'.env.local']
    if args.env_file:load_env(args.env_file)
    else:
        found=next((path for path in paths if path.is_file()),None)
        if found:load_env(found)
    try:
        import requests
        import pymysql
    except ImportError:
        print('Install dependencies: python -m pip install requests pymysql',file=sys.stderr)
        return 1
    accounts=credentials(args,pymysql)
    db=pymysql.connect(host=args.mysql_host,port=args.mysql_port,user=env('MYSQL_USER'),password=env('MYSQL_PASSWORD'),
        database=args.database,charset='utf8mb4',cursorclass=pymysql.cursors.DictCursor,connect_timeout=10,read_timeout=30,write_timeout=30,autocommit=False)
    collector=Collector(args,db,requests)
    try:
        collector.initialize([str(row['aweme_id']) for row in accounts])
        print(js({'run_id':collector.run_id,'database':args.database,'tables':TABLES,'accounts':len(accounts),'published_from':str(collector.start.date()),'published_through':str(collector.end_date),'task_scope':args.task_id or 'all','snapshot':'current'}),flush=True)
        try:
            for account in accounts:collector.collect_account(account)
        except LimitReached as exc:collector.issue(str(exc))
        except KeyboardInterrupt:collector.issue('interrupted')
        except Exception as exc:
            collector.issue('collector_error:'+type(exc).__name__)
        return collector.finish()
    finally:db.close()

if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:
        # Known config errors contain only field names; never print DB/HTTP exception text.
        print('Collector setup failed: '+(str(exc) if isinstance(exc,ValueError) else type(exc).__name__),file=sys.stderr)
        sys.exit(1)
