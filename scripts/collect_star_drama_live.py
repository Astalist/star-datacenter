#!/usr/bin/env python3
"""Collect current Xingtu earnings for videos published in the last 30 days.

Only locally scanned creator profiles are used. The task and order endpoints are
the same ones used by the former datacenter. The Xingtu login handshake refreshes
star_sessionid in memory; no task acceptance or upload request is sent.
Run once: python scripts/collect_star_drama_live.py --once
Run on the 09:00, 15:00 and 21:00 schedule: python -u scripts/collect_star_drama_live.py --daemon
Weekly Monday all-history refresh: python scripts/collect_star_drama_live.py --once --weekly-full
Legacy recent-material task scan: python scripts/collect_star_drama_live.py --once --full
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import string
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import psutil
import pymysql
import requests

from collect_star_ori import BASE, CST, PATHS, business_status, load_env, more, publication_time
from run_datacenter_upload import scan_module
from account_auth_status import AuthFailureReporter
import report_upload_status as status_client

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / 'sql/star-drama-live.sql'
SCAN_CONFIG = ROOT / 'services/scan/config.json'
DRAMA_PATTERN = re.compile(r'《([^《》]{1,150})》')
COLLECTION_SLOTS = ('09:00', '15:00', '21:00')
FINAL_COLLECTION_SLOT = COLLECTION_SLOTS[-1]


class CollectionError(Exception):
    pass


def shanghai_now():
    return datetime.now(CST)


def naive(value):
    return value.replace(tzinfo=None)


def next_collection_slot(now):
    """Return the next Shanghai-time collection slot and its label."""
    for label in COLLECTION_SLOTS:
        hour, minute = (int(part) for part in label.split(':'))
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if due > now:
            return due, label
    tomorrow = now + timedelta(days=1)
    hour, minute = (int(part) for part in COLLECTION_SLOTS[0].split(':'))
    return tomorrow.replace(hour=hour, minute=minute, second=0, microsecond=0), COLLECTION_SLOTS[0]


def sleep_until(target):
    """Sleep in bounded intervals so wall-clock adjustments are observed."""
    while True:
        remaining = (target - shanghai_now()).total_seconds()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 300))


def run_final_upload_audit():
    """Run the final upload-review pass only after the 21:00 collection attempt."""
    commands = [
        ('audit', [ROOT / 'scripts/upload_audit_collect.py', '--slot', FINAL_COLLECTION_SLOT, '--final']),
        ('runtime', [ROOT / 'scripts/upload_audit_runtime.py']),
    ]
    audit_ok, runtime_ok = True, True
    for phase, command in commands:
        try:
            finished = subprocess.run(
                [sys.executable, '-u', *(str(part) for part in command)],
                cwd=ROOT, timeout=7200, check=False,
            )
            ok = finished.returncode == 0
            print(json.dumps({'phase': 'upload_audit_' + phase, 'status': 'complete' if ok else 'failed',
                              'exit_code': finished.returncode}), flush=True)
        except subprocess.TimeoutExpired:
            ok = False
            print(json.dumps({'phase': 'upload_audit_' + phase, 'status': 'timeout'}), flush=True)
        except Exception as error:
            ok = False
            print(json.dumps({'phase': 'upload_audit_' + phase, 'status': 'error',
                              'error_code': type(error).__name__}), flush=True)
        audit_ok = audit_ok and ok if phase == 'audit' else audit_ok
        runtime_ok = runtime_ok and ok if phase == 'runtime' else runtime_ok
    return audit_ok and runtime_ok


def weekly_full_already_attempted(day):
    """Avoid repeating a potentially large all-history pull more than once a Monday."""
    from star_collection_storage import migrate

    db = db_connect()
    start = datetime.combine(day, datetime.min.time())
    end = start + timedelta(days=1)
    try:
        migrate(db, query)
        with db.cursor() as cursor:
            cursor.execute("""SELECT 1 FROM star_drama_live_run
                WHERE mode='weekly_full' AND status IN ('running','complete','partial','failed')
                  AND started_at>=%s AND started_at<%s LIMIT 1""", (start, end))
            return cursor.fetchone() is not None
    finally:
        db.close()


def run_scheduled_collection(args, slot, due):
    """Run one slot and order the final audit after the 21:00 pull attempt."""
    started = time.monotonic()
    run_args = argparse.Namespace(**vars(args))
    weekly_full = False
    # If the collector was stopped for all of Monday, catch up in the first
    # scheduled slot after restart instead of silently losing that week's pull.
    target_monday = due.date() - timedelta(days=due.weekday())
    try:
        weekly_full = not weekly_full_already_attempted(target_monday)
    except Exception as error:
        print(json.dumps({'status': 'weekly_full_check_failed', 'error_code': type(error).__name__}), flush=True)
    if weekly_full:
        run_args.weekly_full = True
        run_args.workers = 3
        run_args.task_workers = 1
        run_args.page_limit = max(run_args.page_limit, 1000)
        run_args.max_requests_per_account = max(run_args.max_requests_per_account, 20000)
        print(json.dumps({'status': 'weekly_full_scheduled', 'slot': slot, 'date': due.date().isoformat(),
                          'account_workers': 3, 'per_account_interval': run_args.interval}), flush=True)
    try:
        result = run_once(run_args)
    except Exception as error:
        print(json.dumps({'status': 'error', 'error_code': type(error).__name__}), flush=True)
        result = 1

    # A manual pull can still hold the collector lock at the scheduled time.
    # Keep trying for up to two hours so the final slot is not silently skipped.
    if slot == FINAL_COLLECTION_SLOT:
        retry_deadline = due + timedelta(hours=2)
        while result == 3 and shanghai_now() < retry_deadline:
            print(json.dumps({'status': 'waiting_for_collector_lock', 'slot': slot}), flush=True)
            time.sleep(60)
            try:
                result = run_once(run_args)
            except Exception as error:
                print(json.dumps({'status': 'error', 'error_code': type(error).__name__}), flush=True)
                result = 1
        audit_ok = run_final_upload_audit()
        print(json.dumps({'slot': slot, 'collection_status': result,
                          'final_audit': 'complete' if audit_ok else 'failed',
                          'elapsed_seconds': round(time.monotonic() - started, 1)}), flush=True)
    return result


def db_connect():
    return pymysql.connect(
        host=os.environ['MYSQL_HOST'], port=int(os.environ['MYSQL_PORT']),
        user=os.environ['MYSQL_USER'], password=os.environ['MYSQL_PASSWORD'],
        database=os.environ['MYSQL_DATABASE'], charset='utf8mb4',
        cursorclass=pymysql.cursors.DictCursor, autocommit=False,
        connect_timeout=10, read_timeout=90, write_timeout=60,
    )


def drama_name(task_name):
    names = {match.strip() for match in DRAMA_PATTERN.findall(str(task_name or ''))}
    return next(iter(names)) if len(names) == 1 else None


def creator_processes(profile):
    target = str(Path(profile).resolve()).replace('/', '\\').casefold()
    matches = []
    for process in psutil.process_iter(['name', 'cmdline']):
        try:
            if 'msedge' not in (process.info['name'] or '').casefold():
                continue
            args = process.info['cmdline'] or []
            if any(arg.lower().startswith('--user-data-dir=') and
                   arg.split('=', 1)[1].replace('/', '\\').casefold() == target for arg in args):
                matches.append(args)
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    return matches


def profile_cookies(account, scan):
    """Lease an idle account profile and read its cookies through Playwright."""
    profile = Path(account['profile_path']).resolve()
    if not profile.is_dir():
        raise CollectionError('profile_missing')
    if creator_processes(profile):
        raise CollectionError('profile_in_use')

    lease = scan.ProfileLease(profile).acquire()
    browser = None
    try:
        if creator_processes(profile):
            raise CollectionError('profile_became_busy')
        config = json.loads(SCAN_CONFIG.read_text(encoding='utf-8-sig'))
        edge = scan.find_edge(config.get('edge_path', ''))
        browser = scan.BrowserSession(profile, headless=True)
        browser.navigate_creator(BASE + '/', timeout=40)
        cookies = browser.cookie_dict()
        if not cookies:
            raise CollectionError('profile_has_no_douyin_cookies')
        return cookies
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        lease.release()


def accounts_for_run(db, account_ids):
    config = json.loads(SCAN_CONFIG.read_text(encoding='utf-8-sig'))
    registry = json.loads(Path(config['accounts_file']).read_text(encoding='utf-8-sig'))
    by_profile = {str(Path(row['user_data_dir']).resolve()).casefold(): row
                  for row in registry if row.get('enabled', True) and row.get('user_data_dir')}
    with db.cursor() as cursor:
        cursor.execute("SELECT b.account_id,b.expected_user_id,b.profile_path,b.profile_revision FROM account_login_binding b "
                       "JOIN account_info a ON a.account_id=b.account_id AND a.account_status='online' "
                       "WHERE b.enabled=1 AND b.profile_path<>'' AND b.profile_action='none' ORDER BY b.account_id")
        bindings = cursor.fetchall()
    eligible = []
    for row in bindings:
        registered = by_profile.get(str(Path(row['profile_path']).resolve()).casefold())
        if not registered or str(registered.get('user_id')) != str(row['expected_user_id']):
            continue
        eligible.append(dict(row))
    with db.cursor() as cursor:
        cursor.execute("SELECT account_id FROM star_drama_live_account_run WHERE status='failed' "
                       "AND run_id=(SELECT run_id FROM star_drama_live_run ORDER BY started_at DESC LIMIT 1)")
        retry_first = {row['account_id'] for row in cursor.fetchall()}
    eligible.sort(key=lambda row: (row['account_id'] not in retry_first, row['account_id']))
    if account_ids:
        missing = set(account_ids) - {row['account_id'] for row in eligible}
        if missing:
            raise ValueError('Requested account has no matching local scanned profile: ' + ','.join(sorted(missing)))
        eligible = [row for row in eligible if row['account_id'] in account_ids]
    return eligible, len(bindings)


class Pacer:
    def __init__(self, interval):
        self.interval = interval
        self.next_at = 0.0
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            delay = max(0.0, self.next_at - time.monotonic())
            if delay:
                time.sleep(delay)
            self.next_at = time.monotonic() + self.interval


class Client:
    def __init__(self, cookies, pacer, args, auth=None):
        self.pacer, self.args = pacer, args
        self.auth = auth
        self.cookies = dict(cookies)
        self.session = requests.Session()
        self.session.headers.update({
            'Accept': '*/*', 'Referer': BASE + '/',
            'User-Agent': os.getenv('STAR_USER_AGENT', 'Mozilla/5.0'),
            'Cookie': self.cookie_header(),
        })
        self.requests = 0

    def cookie_header(self):
        return '; '.join(f'{key}={value}' for key, value in self.cookies.items())

    def refresh_star_session(self):
        if not (self.cookies.get('sessionid') or self.cookies.get('sessionid_ss')):
            error = CollectionError('creator_session_missing')
            if self.auth:
                self.auth.failed(error)
            raise error
        alphabet = string.ascii_letters + string.digits
        random_value = lambda length: ''.join(secrets.choice(alphabet) for _ in range(length))
        self.pacer.wait()
        self.requests += 1
        try:
            response = self.session.post(
                BASE + '/web/api/third_party/star/u/login/m_author',
                params={'msToken': random_value(64), 'a_bogus': random_value(32)},
                json={'platform_source': 1, 'login_source': 9},
                timeout=(10, self.args.timeout), allow_redirects=False,
            )
            body = response.json()
        except (requests.RequestException, ValueError) as error:
            raise CollectionError('star_session_refresh_transport') from error
        if response.status_code == 401 or (response.status_code == 200 and business_status(body) == '8'):
            error = CollectionError(f'star_login_http_{response.status_code}_status_{business_status(body)}')
            if self.auth:
                self.auth.failed(error)
            raise error
        token = (((body.get('data') or {}).get('cookie') or {}).get('star_sessionid'))
        if response.status_code != 200 or body.get('success') is not True or body.get('code') != 0 or not token:
            raise CollectionError('star_session_refresh_rejected')
        self.cookies['star_sessionid'] = token
        self.session.headers['Cookie'] = self.cookie_header()

    def get(self, kind, params=None):
        for attempt in range(3):
            if self.requests >= self.args.max_requests_per_account:
                raise CollectionError('account_request_limit')
            self.pacer.wait()
            self.requests += 1
            try:
                response = self.session.get(BASE + PATHS[kind], params=params or {},
                                            timeout=(10, self.args.timeout), allow_redirects=False)
                body = response.json()
                status = business_status(body)
                if response.status_code == 200 and status == '0' and isinstance(body, dict):
                    return body
                if kind == 'orders' and status == '11001' and attempt < 2:
                    self.refresh_star_session()
                    continue
                if ((kind == 'tasks' and status == '7') or (kind == 'orders' and status == '1')) and attempt < 2:
                    time.sleep(2 ** (attempt + 1))
                    continue
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt < 2:
                        time.sleep(2 ** (attempt + 1))
                        continue
                error = CollectionError(f'{kind}_http_{response.status_code}_status_{status}')
                if self.auth:
                    self.auth.failed(error)
                raise error
            except (requests.RequestException, ValueError) as error:
                if attempt < 2:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise CollectionError(f'{kind}_{type(error).__name__}') from error
        raise CollectionError(kind + '_retry_exhausted')

    def close(self):
        self.session.close()


def task_cards(client, page_limit, started_since=None):
    tasks, seen, cursor = {}, set(), 0
    for _ in range(page_limit):
        for retry in range(3):
            body = client.get('tasks', {'cursor': cursor, 'limit': 50})
            cards = body.get('mission_cards')
            if isinstance(cards, list) and body.get('has_more') is not None:
                break
            if retry < 2:
                time.sleep(retry + 1)
        else:
            raise CollectionError('tasks_invalid_page')
        for card in cards:
            task_id = str(card.get('id_str') or '')
            if not task_id.isdigit():
                continue
            task_started = publication_time(card.get('start_time'))
            if started_since is not None and task_started is not None and task_started < started_since:
                continue
            name = str(card.get('name') or '')[:500]
            prior = tasks.get(task_id)
            tasks[task_id] = (name, drama_name(name) if prior is None or prior[0] == name else None)
        if not more(body['has_more']):
            return tasks
        next_cursor = body.get('next_cursor')
        if next_cursor is None or str(next_cursor) in seen or next_cursor == cursor:
            raise CollectionError('tasks_invalid_cursor')
        seen.add(str(next_cursor))
        cursor = next_cursor
    raise CollectionError('tasks_page_limit')


def recent_works(client, start, end, page_limit):
    works, seen = {}, set()
    params = {'count': 40, 'min_cursor': int(start.timestamp() * 1000)}
    for _ in range(page_limit):
        body = client.get('works', params)
        rows = body.get('aweme_list')
        if not isinstance(rows, list) or 'has_more' not in body:
            raise CollectionError('works_invalid_page')
        for row in rows:
            item_id = str(row.get('aweme_id') or row.get('item_id') or '')
            published = publication_time(row.get('create_time'))
            if item_id.isdigit() and published and start <= published < end:
                works[item_id] = published
        if not more(body['has_more']):
            return works
        cursor = body.get('max_cursor')
        if cursor is None or str(cursor) in seen:
            raise CollectionError('works_invalid_cursor')
        seen.add(str(cursor))
        params = {**params, 'max_cursor': cursor}
    raise CollectionError('works_page_limit')


def order_item(row, task_id, task_name, drama, start, end, works=None):
    info, item = row.get('star_task_item_info') or {}, row.get('item') or {}
    item_id = str(item.get('item_id') or info.get('item_id') or '')
    reported_task = str(info.get('task_id') or '')
    if reported_task and reported_task != task_id:
        raise CollectionError('order_task_mismatch')
    published = (works or {}).get(item_id) or publication_time(info.get('publish_time'))
    if not item_id.isdigit() or published is None or not start <= published < end:
        return None
    raw_reward = item.get('reward_amount')
    try:
        revenue = Decimal(str(raw_reward)) / Decimal(1000) if raw_reward is not None else None
    except InvalidOperation as error:
        raise CollectionError('invalid_reward_amount') from error
    return {'item_id': item_id, 'task_id': task_id, 'task_name': task_name,
            'drama_name': drama, 'published_at': naive(published),
            'revenue': revenue, 'views': None}


def collect_orders(client, tasks, start, end, page_limit, account_id='', works=None):
    items = {}
    for task_number, (task_id, (name, drama)) in enumerate(tasks.items(), 1):
        seen_pages = set()
        for page in range(1, page_limit + 1):
            body = client.get('orders', {'challenge_id': task_id, 'page': page, 'limit': 50})
            orders, pagination = body.get('orders'), body.get('pagination')
            if not isinstance(orders, list) or not isinstance(pagination, dict) or 'has_more' not in pagination:
                raise CollectionError('orders_invalid_page')
            digest = hashlib.sha256(json.dumps(orders, sort_keys=True).encode()).digest()
            if orders and digest in seen_pages:
                raise CollectionError('orders_repeated_page')
            seen_pages.add(digest)
            for order in orders:
                parsed = order_item(order, task_id, name, drama, start, end, works)
                if not parsed:
                    continue
                prior = items.get(parsed['item_id'])
                if prior and prior['task_id'] != task_id:
                    raise CollectionError('item_multiple_tasks')
                if not prior or (parsed['revenue'] is not None and
                                 (prior['revenue'] is None or parsed['revenue'] > prior['revenue'])):
                    items[parsed['item_id']] = parsed
            if not more(pagination['has_more']):
                break
        else:
            raise CollectionError('orders_page_limit')
        if task_number % 100 == 0:
            print(json.dumps({'account_id': account_id, 'account_progress': task_number, 'tasks': len(tasks),
                              'items': len(items), 'requests': client.requests}), flush=True)
    return items


def add_metrics(client, items):
    keys = list(items)
    for offset in range(0, len(keys), 50):
        batch = keys[offset:offset + 50]
        body = client.get('metrics', {'ids': ','.join(batch), 'fields': 'metrics'})
        rows = body.get('items')
        if not isinstance(rows, list):
            raise CollectionError('metrics_invalid_page')
        for row in rows:
            item_id = str(row.get('id') or '')
            if item_id not in items:
                continue
            value = (row.get('metrics') or {}).get('view_count')
            try:
                items[item_id]['views'] = int(value) if value is not None else None
            except (TypeError, ValueError) as error:
                raise CollectionError('invalid_view_count') from error


def save_account(db, run_id, account_id, items, start, task_ids, full):
    rows = [(account_id, row['item_id'], row['task_id'], row['drama_name'], row['task_name'],
             row['published_at'], row['revenue'], row['views'], run_id, naive(shanghai_now()))
            for row in items.values()]
    try:
        with db.cursor() as cursor:
            for offset in range(0, len(rows), 250):
                cursor.executemany('''INSERT INTO star_drama_live_item
                    (account_id,item_id,task_id,drama_name,task_name,published_at,
                     cumulative_revenue,cumulative_views,run_id,collected_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON DUPLICATE KEY UPDATE task_id=VALUES(task_id),drama_name=VALUES(drama_name),
                    task_name=VALUES(task_name),published_at=VALUES(published_at),
                    cumulative_revenue=VALUES(cumulative_revenue),cumulative_views=VALUES(cumulative_views),
                    run_id=VALUES(run_id),collected_at=VALUES(collected_at)''', rows[offset:offset + 250])
            cursor.execute('DELETE FROM star_drama_live_item WHERE account_id=%s AND published_at<%s',
                           (account_id, naive(start)))
            if full:
                cursor.execute('DELETE FROM star_drama_live_item WHERE account_id=%s AND run_id<>%s',
                               (account_id, run_id))
            else:
                task_ids = list(task_ids)
                for offset in range(0, len(task_ids), 250):
                    batch = task_ids[offset:offset + 250]
                    placeholders = ','.join(['%s'] * len(batch))
                    cursor.execute('DELETE FROM star_drama_live_item WHERE account_id=%s '
                                   f'AND task_id IN ({placeholders}) AND run_id<>%s',
                                   (account_id, *batch, run_id))
        db.commit()
    except Exception:
        db.rollback()
        raise


def collect_account(account, run_id, start, end, task_started_since, pacer, args, scan):
    client = None
    auth = AuthFailureReporter(account)
    try:
        cookies = profile_cookies(account, scan)
        client = Client(cookies, pacer, args, auth=auth)
        profile = client.get('account').get('user_profile') or {}
        if str(profile.get('unique_id') or '') != account['account_id']:
            raise CollectionError('account_identity_mismatch')
        client.refresh_star_session()
        works = recent_works(client, start, end, args.page_limit)
        tasks = task_cards(client, args.page_limit, task_started_since)
        items = collect_orders(client, tasks, start, end, args.page_limit, account['account_id'], works)
        add_metrics(client, items)
        db = db_connect()
        try:
            save_account(db, run_id, account['account_id'], items, start, tasks, args.full)
        finally:
            db.close()
        return {'account_id': account['account_id'], 'status': 'complete', 'tasks': len(tasks),
                'items': len(items), 'requests': client.requests, 'error_code': None}
    except Exception as error:
        auth.failed(error)
        return {'account_id': account['account_id'], 'status': 'failed', 'tasks': 0,
                'items': 0, 'requests': client.requests if client else 0,
                'error_code': str(error) if isinstance(error, CollectionError) else type(error).__name__}
    finally:
        if client:
            client.close()


def run_legacy_once(args):
    db = db_connect()
    run_id = uuid.uuid4().hex
    try:
        with db.cursor() as cursor:
            cursor.execute("SELECT GET_LOCK('star_drama_live_collect',0) locked")
            if cursor.fetchone()['locked'] != 1:
                print(json.dumps({'status': 'already_running'}), flush=True)
                return 3
            for statement in SCHEMA.read_text(encoding='utf-8').split(';'):
                if statement.strip():
                    cursor.execute(statement)
            cursor.execute("UPDATE star_drama_live_run SET status='interrupted',finished_at=%s "
                           "WHERE status='running'", (naive(shanghai_now()),))
        db.commit()
        accounts, bound = accounts_for_run(db, set(args.account_id or []))
        if not accounts:
            raise ValueError('No eligible locally scanned accounts')
        started = shanghai_now()
        start = datetime.combine(started.date() - timedelta(days=29), datetime.min.time(), CST)
        end = datetime.combine(started.date() + timedelta(days=1), datetime.min.time(), CST)
        task_started_since = None if args.full else started - timedelta(days=30)
        with db.cursor() as cursor:
            cursor.execute('''INSERT INTO star_drama_live_run
                (run_id,started_at,published_from,published_through,status,eligible_accounts,requested_accounts)
                VALUES (%s,%s,%s,%s,'running',%s,%s)''',
                (run_id, naive(started), start.date(), started.date(), bound, len(accounts)))
        db.commit()
        print(json.dumps({'run_id': run_id, 'status': 'started', 'eligible': bound,
                          'requested': len(accounts), 'published_from': str(start.date()),
                          'published_through': str(started.date()),
                          'task_started_since': str(task_started_since) if task_started_since else None,
                          'full': args.full}), flush=True)
        pacer = Pacer(args.interval)
        scan = scan_module()
        results = []
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(collect_account, row, run_id, start, end, task_started_since, pacer, args, scan)
                       for row in accounts]
            for future in as_completed(futures):
                result = future.result()
                results.append(result)
                with db.cursor() as cursor:
                    cursor.execute('''INSERT INTO star_drama_live_account_run
                        (run_id,account_id,status,task_count,item_count,request_count,error_code,finished_at)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                        (run_id, result['account_id'], result['status'], result['tasks'],
                         result['items'], result['requests'], result['error_code'], naive(shanghai_now())))
                db.commit()
                print(json.dumps(result, ensure_ascii=False), flush=True)
        succeeded = sum(row['status'] == 'complete' for row in results)
        status = 'complete' if succeeded == len(accounts) else 'partial' if succeeded else 'failed'
        with db.cursor() as cursor:
            cursor.execute('''UPDATE star_drama_live_run SET finished_at=%s,status=%s,
                completed_accounts=%s,failed_accounts=%s,item_count=%s,request_count=%s
                WHERE run_id=%s''', (naive(shanghai_now()), status, succeeded,
                                    len(accounts) - succeeded, sum(row['items'] for row in results),
                                    sum(row['requests'] for row in results), run_id))
        db.commit()
        print(json.dumps({'run_id': run_id, 'status': status, 'completed': succeeded,
                          'failed': len(accounts) - succeeded, 'items': sum(row['items'] for row in results),
                          'requests': sum(row['requests'] for row in results)}), flush=True)
        return 0 if status == 'complete' else 2
    finally:
        try:
            with db.cursor() as cursor:
                cursor.execute("SELECT RELEASE_LOCK('star_drama_live_collect')")
        finally:
            db.close()


def run_once(args):
    # Preserve the existing entrypoint and scheduler. Hourly collection now updates
    # the drama snapshot and both business daily tables in the same transaction.
    status_client.flush()
    if args.full:
        return run_legacy_once(args)
    from collect_star_hourly import run_once as run_hourly
    return run_hourly(args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--once', action='store_true')
    mode.add_argument('--daemon', action='store_true')
    parser.add_argument('--full', action='store_true', help='Legacy task scan; material snapshot remains limited to 30 days')
    parser.add_argument('--weekly-full', action='store_true', help='Run one all-history refresh into the current database')
    parser.add_argument('--account-id', action='append', help='Test one or more scanned accounts')
    parser.add_argument('--rediscover', action='store_true', help='Re-enumerate all works published within the 30-day window')
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--task-workers', type=int, default=3)
    parser.add_argument('--interval', type=float, default=0.05, help='Per-account seconds between request starts')
    parser.add_argument('--timeout', type=int, default=25)
    parser.add_argument('--page-limit', type=int, default=500)
    parser.add_argument('--max-requests-per-account', type=int, default=3000)
    args = parser.parse_args()
    if args.full and args.daemon:
        parser.error('--full is only available for one-off runs')
    if args.weekly_full and (args.daemon or args.full):
        parser.error('--weekly-full is a one-off mode and cannot be combined with --full or --daemon')
    if not 1 <= args.workers <= 6 or not 1 <= args.task_workers <= 4 or args.interval < .05 or args.timeout < 1 or args.page_limit < 1:
        parser.error('Invalid collector limits')
    load_env(ROOT / '.env.local')
    if not args.daemon:
        return run_once(args)
    while True:
        due, slot = next_collection_slot(shanghai_now())
        print(json.dumps({'status': 'scheduled', 'slot': slot, 'next_run': due.isoformat()}), flush=True)
        sleep_until(due)
        run_scheduled_collection(args, slot, due)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status': 'error', 'error_code': type(error).__name__}), file=sys.stderr)
        sys.exit(1)
