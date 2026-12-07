"""Scheduled engine used by the existing drama collector for locally scanned accounts.

Select videos by publication date, reuse verified task relations, and atomically
replace today's values in both business daily tables. Historical days are kept.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from decimal import Decimal

from collect_star_drama_live import (
    ROOT, CST, Client, CollectionError, Pacer, accounts_for_run, db_connect,
    load_env, more, naive, order_item, profile_cookies, publication_time,
    scan_module, shanghai_now, task_cards,
)
from star_collection_storage import migrate, save_drama_snapshot, cached_tasks, discovery_start
from account_auth_status import AuthFailureReporter

FULL_HISTORY_START = datetime(1970, 1, 1, tzinfo=CST)


def log(**fields):
    print(json.dumps(fields, ensure_ascii=True, default=str), flush=True)


def query(db, sql, values=()):
    with db.cursor() as cursor:
        cursor.execute(sql, values)
        return cursor.fetchall() if cursor.description else []


def chunks(values, size=200):
    values = list(values)
    for offset in range(0, len(values), size):
        yield values[offset:offset + size]


class AccountPacer:
    """Per-account pacing plus a bounded process-wide request rate and request budget."""
    def __init__(self, args, global_pacer):
        self.local = Pacer(args.interval)
        self.global_pacer = global_pacer
        self.limit, self.requests = args.max_requests_per_account, 0
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            if self.requests >= self.limit:
                raise CollectionError('account_request_limit')
            self.requests += 1
        self.local.wait()
        self.global_pacer.wait()


def recent_videos(client, start, end, page_limit, expected_user_id):
    videos, seen = {}, set()
    params = {'count': 40, 'min_cursor': int(start.timestamp() * 1000)}
    for _ in range(page_limit):
        body = client.get('works', params)
        rows = body.get('aweme_list')
        if not isinstance(rows, list) or 'has_more' not in body:
            raise CollectionError('works_invalid_page')
        for row in rows:
            published = publication_time(row.get('create_time'))
            if not published or not start <= published < end:
                continue
            item_id = str(row.get('aweme_id') or '')
            if not item_id.isdigit():
                raise CollectionError('invalid_work_id')
            # work_list rounds numeric author_user_id for 19-digit UIDs upstream.
            # author.uid is the exact string; never repair IDs by numeric approximation.
            author = str((row.get('author') or {}).get('uid') or row.get('author_user_id') or '')
            if author != str(expected_user_id):
                raise CollectionError('work_identity_mismatch')
            anchor = row.get('anchor_info') or {}
            star_info = row.get('star_atlas_info') or {}
            try:
                star_flag = json.loads(star_info.get('log_extra') or '{}').get('is_star') is True
            except (TypeError, ValueError, AttributeError):
                raise CollectionError('invalid_star_metadata')
            videos[item_id] = {
                'item_id': item_id, 'published_at': naive(published),
                'title': str(row.get('desc') or row.get('item_title') or ''),
                'anchor_name': str(anchor.get('name') or ''),
                'star': star_flag, 'task_id': None,
                'task_name': None, 'revenue': None, 'views': None,
            }
        if not more(body['has_more']):
            return videos
        cursor = body.get('max_cursor')
        if cursor is None or str(cursor) in seen:
            raise CollectionError('works_invalid_cursor')
        seen.add(str(cursor))
        params['max_cursor'] = cursor
    raise CollectionError('works_page_limit')


def known_relations(db, account_id, videos):
    known = {}
    for batch in chunks(videos):
        marks = ','.join(['%s'] * len(batch))
        # Existing business ownership takes precedence; conflicts are checked again on save.
        for table, item in [('star_drama_live_item', 'item_id'),
                            ('material_day_details', 'material_id')]:
            rows = query(db, f'SELECT DISTINCT {item} item_id,task_id FROM {table} '
                         f'WHERE account_id=%s AND {item} IN ({marks}) AND task_id IS NOT NULL',
                         (account_id, *batch))
            for row in rows:
                if row['task_id']:
                    known[row['item_id']] = str(row['task_id'])
    return known


def include_cached_recent_videos(db, account_id, videos, start, end):
    """Previously observed recent works may disappear from work_list but still have orders.

    Cached data supplies discovery only: every added item must pass fresh order and
    metric requests before publication. No old metric is presented as a new fetch.
    """
    rows = query(db, '''SELECT item_id,published_at,task_name,COALESCE(title,'') title,collected_at
        FROM star_drama_live_item WHERE account_id=%s AND published_at>=%s AND published_at<%s
        ORDER BY collected_at DESC''', (account_id, naive(start), naive(end)))
    added = 0
    for row in rows:
        if row['item_id'] in videos:
            continue
        videos[row['item_id']] = dict(item_id=row['item_id'], published_at=row['published_at'],
            title=row['title'], anchor_name='', star=True, task_id=None, task_name=None, revenue=None, views=None)
        added += 1
    return added


def collect_video_orders(client, tasks, videos, known, start, end, args, account_id):
    """Names only prioritize requests; an order's exact item ID establishes ownership."""
    names = {v['anchor_name'] for v in videos.values() if v['anchor_name']}
    preferred = set(known.values()) | {tid for tid, (_, drama) in tasks.items() if drama in names}
    required = {key for key, value in videos.items() if value['star'] or key in known}
    queried, discovered = 0, set()
    works = {key: row['published_at'].replace(tzinfo=CST) for key, row in videos.items()}
    worker_count = getattr(args, 'task_workers', 1)
    local = threading.local()
    clients, clients_lock = [], threading.Lock()

    def pull(task_id):
        if worker_count == 1:
            worker = client
        else:
            if not hasattr(local, 'client'):
                local.client = Client(client.cookies, client.pacer, args, auth=getattr(client, 'auth', None))
                with clients_lock:
                    clients.append(local.client)
            worker = local.client
        name, drama = tasks.get(task_id, ('', None))
        seen_pages, matches = set(), []
        for page in range(1, args.page_limit + 1):
            body = worker.get('orders', {'challenge_id': task_id, 'page': page, 'limit': 50})
            orders, pagination = body.get('orders'), body.get('pagination')
            if not isinstance(orders, list) or not isinstance(pagination, dict) or 'has_more' not in pagination:
                raise CollectionError('orders_invalid_page')
            ids = tuple(str((row.get('item') or {}).get('item_id') or '') for row in orders)
            if orders and ids in seen_pages:
                raise CollectionError('orders_repeated_page')
            seen_pages.add(ids)
            for order in orders:
                item = order.get('item') or {}
                item_id = str(item.get('item_id') or '')
                # Old videos in the same upstream page are never fetched for metrics or saved.
                if item_id not in videos:
                    continue
                parsed = order_item(order, task_id, name, drama, start, end, works)
                if parsed is None:
                    continue
                matches.append((parsed, str(item.get('title') or '')))
            if not more(pagination['has_more']):
                break
        else:
            raise CollectionError('orders_page_limit')
        return matches

    def merge(matches):
        nonlocal queried
        for parsed, title in matches:
            item_id = parsed['item_id']
            prior = videos[item_id]
            if prior['task_id'] and prior['task_id'] != parsed['task_id']:
                raise CollectionError('item_multiple_tasks')
            if prior['revenue'] is not None and parsed['revenue'] != prior['revenue']:
                raise CollectionError('order_duplicate_conflict')
            prior.update(task_id=parsed['task_id'], task_name=parsed['task_name'], revenue=parsed['revenue'])
            if not prior.get('title'):
                prior['title'] = title
            discovered.add(item_id)
        queried += 1
        if queried % 100 == 0:
            log(account_id=account_id, phase='orders', queried_tasks=queried,
                matched=len(discovered), required=len(required))

    pool = ThreadPoolExecutor(max_workers=worker_count)
    try:
        # Query known relevant tasks concurrently. Each thread owns its HTTP session.
        for future in as_completed([pool.submit(pull, tid) for tid in sorted(preferred, key=int, reverse=True)]):
            merge(future.result())
        # Bootstrap only unresolved new works, in bounded waves that stop once matched.
        for batch in chunks(sorted(set(tasks) - preferred, key=int, reverse=True), worker_count * 2):
            if required <= discovered:
                break
            for future in as_completed([pool.submit(pull, tid) for tid in batch]):
                merge(future.result())
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        for worker in clients:
            worker.close()
    if required - discovered:
        log(account_id=account_id, phase='unmatched_orders',
            items=[{'item_id': key, 'anchor_name': videos[key]['anchor_name'],
                    'known_task': known.get(key)} for key in sorted(required - discovered)])
        raise CollectionError('star_orders_missing_' + str(len(required - discovered)))
    return queried


def collect_all_task_orders(client, tasks, end, page_limit, account_id, known_dates, excluded_items):
    """Fetch every page for every task, retaining only unambiguous, dated materials."""
    items, queried, skipped_conflicts = {}, 0, 0
    for task_number, (task_id, (name, drama)) in enumerate(tasks.items(), 1):
        seen_pages = set()
        for page in range(1, page_limit + 1):
            body = client.get('orders', {'challenge_id': task_id, 'page': page, 'limit': 50})
            orders, pagination = body.get('orders'), body.get('pagination')
            if not isinstance(orders, list) or not isinstance(pagination, dict) or 'has_more' not in pagination:
                raise CollectionError('orders_invalid_page')
            ids = tuple(str((row.get('item') or {}).get('item_id') or '') for row in orders)
            if orders and ids in seen_pages:
                raise CollectionError('orders_repeated_page')
            seen_pages.add(ids)
            for order in orders:
                raw_item = order.get('item') or {}
                item_id = str(raw_item.get('item_id') or
                              (order.get('star_task_item_info') or {}).get('item_id') or '')
                if not item_id:
                    continue
                if not item_id.isdigit():
                    raise CollectionError('invalid_order_item_id')
                if item_id in excluded_items:
                    skipped_conflicts += 1
                    continue
                published = known_dates.get(item_id)
                if published is None:
                    published = publication_time((order.get('star_task_item_info') or {}).get('publish_time'))
                if published is None:
                    raise CollectionError('order_publish_time_missing')
                parsed = order_item(order, task_id, name, drama, FULL_HISTORY_START, end,
                                    {item_id: published})
                if parsed is None:
                    continue
                prior = items.get(item_id)
                if prior and prior['task_id'] != task_id:
                    raise CollectionError('item_multiple_tasks')
                if prior and prior['revenue'] is not None and parsed['revenue'] is not None and \
                        prior['revenue'] != parsed['revenue']:
                    raise CollectionError('order_duplicate_conflict')
                if not prior:
                    items[item_id] = {
                        **parsed, 'title': str(raw_item.get('title') or ''),
                        'anchor_name': '', 'star': True, 'views': None,
                    }
                else:
                    if prior['revenue'] is None and parsed['revenue'] is not None:
                        prior['revenue'] = parsed['revenue']
                    if not prior['title']:
                        prior['title'] = str(raw_item.get('title') or '')
            if not more(pagination['has_more']):
                break
        else:
            raise CollectionError('orders_page_limit')
        queried += 1
        if task_number % 100 == 0:
            log(account_id=account_id, phase='full_orders', queried_tasks=task_number,
                tasks=len(tasks), items=len(items), excluded_conflicts=skipped_conflicts)
    return items, queried, skipped_conflicts


def ownership_conflict_ids():
    path = ROOT / 'docs/material-ownership-conflicts.json'
    try:
        rows = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(rows, list):
            raise ValueError('expected a list')
        return {str(row['material_id']) for row in rows if row.get('material_id')}
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise CollectionError('ownership_conflict_manifest_invalid') from error


def drop_stored_ownership_conflicts(db, account_id, videos):
    """Keep an upstream full sweep from overwriting an existing owner/task mapping."""
    conflicts = set()
    for batch in chunks(videos):
        marks = ','.join(['%s'] * len(batch))
        rows = query(db, f'SELECT material_id,account_id,task_id FROM material_day_details '
                     f'WHERE material_id IN ({marks})', batch)
        for row in rows:
            item_id = row['material_id']
            if row['account_id'] != account_id or str(row['task_id']) != str(videos[item_id]['task_id']):
                conflicts.add(item_id)
    for item_id in conflicts:
        videos.pop(item_id, None)
    return len(conflicts)


def video_metrics(client, videos, expected_user_id, *, allow_missing=False):
    missing_items = set()
    for batch in chunks(videos, 50):
        body = client.get('metrics', {'ids': ','.join(batch), 'fields': 'metrics'})
        rows = body.get('items')
        if not isinstance(rows, list):
            raise CollectionError('metrics_invalid_page')
        found = set()
        for row in rows:
            item_id = str(row.get('id') or '')
            if item_id not in batch:
                raise CollectionError('metrics_unrequested_item')
            if str(row.get('user_id') or '') != str(expected_user_id):
                raise CollectionError('metrics_identity_mismatch')
            value = (row.get('metrics') or {}).get('view_count')
            if value is None:
                if allow_missing:
                    continue
                raise CollectionError('metrics_views_missing')
            try:
                views = int(value)
            except (TypeError, ValueError) as error:
                raise CollectionError('invalid_view_count') from error
            if views < 0:
                raise CollectionError('invalid_view_count')
            videos[item_id]['views'] = views
            found.add(item_id)
        batch_missing = set(batch) - found
        if batch_missing and not allow_missing:
            raise CollectionError('metrics_items_missing')
        missing_items.update(batch_missing)
    return missing_items


def daily_values(observed, history, day):
    """Same-day reruns always subtract a prior-day baseline, independently per metric."""
    baseline, latest = [None, None], [None, None]
    last_positive_revenue = None
    for row in history:
        for i, key in enumerate(('cumulative_revenue', 'cumulative_views')):
            if row[key] is not None:
                latest[i] = row[key]
                if row['stat_date'] < day:
                    baseline[i] = row[key]
                if i == 0 and row[key] > 0:
                    last_positive_revenue = row[key]
    current = [value if value is not None else latest[i] for i, value in enumerate(observed)]
    # Xingtu occasionally reports a previously positive cumulative reward as 0
    # even though its order still exists. Treat that as an unavailable snapshot.
    # Real downward corrections remain valid when the endpoint returns a
    # positive cumulative amount below the previous observation.
    if current[0] == 0 and last_positive_revenue is not None:
        current[0] = last_positive_revenue
    delta = [value - (baseline[i] or 0) if value is not None else None for i, value in enumerate(current)]
    adjustment = [value - (latest[i] or 0) if value is not None else None for i, value in enumerate(current)]
    return current, delta, adjustment


def save_daily(db, run_id, account_id, videos, anchor, task_count):
    """Stage writes; caller commits the audit and releases star_daily_refresh together."""
    if query(db, "SELECT GET_LOCK('star_daily_refresh',60) locked")[0]['locked'] != 1:
        raise CollectionError('daily_refresh_busy')
    try:
        db.rollback()  # Start a fresh snapshot after acquiring the shared writer lock.
        account = query(db, 'SELECT account_status FROM account_info WHERE account_id=%s FOR UPDATE', (account_id,))
        if not account or account[0]['account_status'] != 'online':
            raise CollectionError('account_not_online')
        histories = {key: [] for key in videos}
        for batch in chunks(videos):
            marks = ','.join(['%s'] * len(batch))
            rows = query(db, f'SELECT * FROM material_day_details WHERE material_id IN ({marks}) '
                         'ORDER BY material_id,stat_date', batch)
            for row in rows:
                item = videos[row['material_id']]
                if row['account_id'] != account_id or (item['task_id'] and row['task_id'] != item['task_id']):
                    raise CollectionError('stored_ownership_conflict')
                if row['stat_date'] > anchor.date() or row['date'] > naive(anchor):
                    raise CollectionError('newer_daily_snapshot_exists')
                histories[row['material_id']].append(row)
        daily, adjustments = [], [Decimal(0), 0]
        observed_metrics = [False, False]
        for item_id, row in videos.items():
            current, delta, adjustment = daily_values(
                [row['revenue'], row['views']], histories[item_id], anchor.date())
            row['current'] = current
            # The existing business daily tables represent Xingtu task materials.
            # Ordinary Douyin works do not acquire a synthetic task or drama mapping.
            written = bool(row['task_id'])
            if written:
                daily.append((account_id, naive(anchor), row['task_id'], item_id,
                              *delta, *current, 0, anchor.date()))
                for i in (0, 1):
                    adjustments[i] += adjustment[i] or 0
                    observed_metrics[i] |= current[i] is not None
        columns = 'account_id,`date`,task_id,material_id,revenue,views,cumulative_revenue,cumulative_views,is_baseline,stat_date'
        update = ','.join(f'{key}=VALUES({key})' for key in
                          ('date', 'revenue', 'views', 'cumulative_revenue', 'cumulative_views', 'is_baseline'))
        with db.cursor() as cursor:
            for table in ('account_day_details', 'material_day_details'):
                for batch in chunks(daily):
                    cursor.executemany(f'INSERT INTO {table} ({columns}) VALUES ({",".join(["%s"] * 10)}) '
                                       f'ON DUPLICATE KEY UPDATE {update}', batch)
            save_drama_snapshot(cursor, run_id, account_id, videos, anchor)
            cursor.execute('DELETE FROM star_drama_task_account_day WHERE stat_date=%s AND account_id=%s',
                           (anchor.date(), account_id))
            cursor.execute('''INSERT INTO star_drama_task_account_day
                (stat_date,task_id,account_id,revenue,views)
                SELECT stat_date,task_id,account_id,SUM(revenue),SUM(views)
                FROM account_day_details WHERE account_id=%s AND stat_date=%s AND is_baseline=0
                GROUP BY stat_date,task_id,account_id''', (account_id, anchor.date()))
            cursor.execute('''UPDATE account_info SET
                total_revenue=IF(%s,COALESCE(total_revenue,0)+%s,total_revenue),
                total_views=IF(%s,COALESCE(total_views,0)+%s,total_views),total_tasks=%s
                WHERE account_id=%s''',
                (observed_metrics[0], adjustments[0], observed_metrics[1], adjustments[1], task_count, account_id))
        # Never delete unobserved/older videos or their balances during an hourly subset refresh.
        return len(daily)
    except BaseException:
        db.rollback()
        raise
def collect_account(account, run_id, start, end, anchor, pacer, args, scan, full_history=False,
                    excluded_items=frozenset()):
    client, db = None, db_connect()
    auth = AuthFailureReporter(account)
    clock_start = time.monotonic()
    account_pacer = AccountPacer(args, pacer)
    result = {'account_id': account['account_id'], 'status': 'failed', 'task_count': 0,
              'queried_tasks': 0, 'item_count': 0, 'daily_count': 0, 'request_count': 0,
              'elapsed_ms': 0, 'error_code': None}
    missing_metric_items = set()
    try:
        client = Client(profile_cookies(account, scan), account_pacer, args, auth=auth)
        profile = client.get('account').get('user_profile') or {}
        if str(profile.get('unique_id') or '') != account['account_id']:
            raise CollectionError('account_identity_mismatch')
        if full_history:
            client.refresh_star_session()
            discovered_tasks = task_cards(client, args.page_limit)
            # Some creator task lists omit archived cards. Recheck every task
            # evidenced by the account's existing daily data or successful snapshots.
            stored_task_ids = query(db, 'SELECT DISTINCT task_id FROM material_day_details '
                                    'WHERE account_id=%s AND task_id<>\'\'', (account['account_id'],))
            tasks = {str(row['task_id']): ('', None) for row in stored_task_ids}
            tasks.update(cached_tasks(db, query, account['account_id']))
            tasks.update(discovered_tasks)
            result['task_count'] = len(tasks)
            known_dates = {
                row['item_id']: row['published_at'].replace(tzinfo=CST)
                for row in query(db, 'SELECT item_id,published_at FROM star_drama_live_item WHERE account_id=%s',
                                 (account['account_id'],))
            }
            videos, queried, skipped_conflicts = collect_all_task_orders(
                client, tasks, end, args.page_limit, account['account_id'], known_dates, excluded_items)
            stored_conflicts = drop_stored_ownership_conflicts(db, account['account_id'], videos)
            result['queried_tasks'] = queried
            log(account_id=account['account_id'], phase='full_discovery', works=len(videos),
                task_inventory=len(tasks), excluded_manifest_conflicts=skipped_conflicts,
                excluded_stored_conflicts=stored_conflicts)
            if videos:
                missing_metric_items = video_metrics(
                    client, videos, account['expected_user_id'], allow_missing=True)
        else:
            scan_start = discovery_start(db, query, account['account_id'], start, getattr(args, 'rediscover', False))
            videos = recent_videos(client, scan_start, end, args.page_limit, account['expected_user_id'])
            cached = include_cached_recent_videos(db, account['account_id'], videos, start, end)
            if cached:
                log(account_id=account['account_id'], phase='cached_discovery', extra_videos=cached)
            known = known_relations(db, account['account_id'], videos)
            cached = cached_tasks(db, query, account['account_id'])
            unmapped = {key for key, row in videos.items() if row['star'] and
                        (key not in known or known[key] not in cached)}
            if unmapped:
                tasks = task_cards(client, args.page_limit)
                result['task_count'] = len(tasks)
                tasks = {**cached, **tasks}
            else:
                tasks = {tid: cached.get(tid, ('', None)) for tid in set(known.values())}
                result['task_count'] = query(db, 'SELECT total_tasks FROM account_info WHERE account_id=%s',
                                             (account['account_id'],))[0]['total_tasks']
            log(account_id=account['account_id'], phase='discovery', works=len(videos),
                cached_relations=len(known), new_star_works=len(unmapped), task_inventory=len(tasks),
                discovery_from=str(scan_start))
            if videos:
                client.refresh_star_session()
                result['queried_tasks'] = collect_video_orders(client, tasks, videos, known, start, end, args, account['account_id'])
                videos = {key: row for key, row in videos.items() if row['task_id']}
                # The metrics endpoint can omit some items even when the request
                # succeeds. Keep the fresh order data and let daily_values carry
                # forward the last saved view count for those items.
                missing_metric_items = video_metrics(
                    client, videos, account['expected_user_id'], allow_missing=True)
        missing_metric_age_days = {}
        for item_id in missing_metric_items:
            age_days = max(0, (anchor.date() - videos[item_id]['published_at'].date()).days)
            bucket = '0d' if age_days == 0 else '1-6d' if age_days < 7 else '7-29d' if age_days < 30 else '30d+'
            missing_metric_age_days[bucket] = missing_metric_age_days.get(bucket, 0) + 1
        log(account_id=account['account_id'], phase='publishing', videos=len(videos),
            missing_metrics=len(missing_metric_items), missing_metric_age_days=missing_metric_age_days,
            missing_metric_sample=sorted(missing_metric_items)[:20], requests=account_pacer.requests)
        result['daily_count'] = save_daily(db, run_id, account['account_id'], videos, anchor, result['task_count'])
        result.update(
            status='partial' if missing_metric_items else 'complete',
            item_count=len(videos), request_count=account_pacer.requests,
            elapsed_ms=round((time.monotonic()-clock_start)*1000),
            error_code=f'metrics_items_missing_{len(missing_metric_items)}' if missing_metric_items else None,
        )
        save_result(db, run_id, result)
        db.commit()
    except Exception as error:
        db.rollback()
        auth.failed(error)
        result.update(status='failed', item_count=0, daily_count=0,
                      request_count=account_pacer.requests, elapsed_ms=round((time.monotonic()-clock_start)*1000),
                      error_code=str(error) if isinstance(error, CollectionError) else type(error).__name__)
        save_result(db, run_id, result)
        db.commit()
    finally:
        query(db, "SELECT RELEASE_LOCK('star_daily_refresh')")
        db.close()
        if client:
            client.close()
    return result


def save_result(db, run_id, result):
    query(db, '''UPDATE star_drama_live_account_run SET status=%s,task_count=%s,queried_tasks=%s,
        item_count=%s,request_count=%s,elapsed_ms=%s,error_code=%s,finished_at=%s
        WHERE run_id=%s AND account_id=%s''',
        (result['status'], result['task_count'], result['queried_tasks'], result['item_count'],
         result['request_count'], result['elapsed_ms'], result['error_code'], naive(shanghai_now()), run_id, result['account_id']))


def run_once(args):
    full_history = bool(getattr(args, 'weekly_full', False))
    excluded_items = ownership_conflict_ids() if full_history else frozenset()
    db = db_connect()
    run_id, anchor = uuid.uuid4().hex, shanghai_now()
    start = FULL_HISTORY_START if full_history else datetime.combine(anchor.date() - timedelta(days=29), datetime.min.time(), CST)
    end = datetime.combine(anchor.date() + timedelta(days=1), datetime.min.time(), CST)
    mode = 'weekly_full' if full_history else 'hourly'
    try:
        if query(db, "SELECT GET_LOCK('star_drama_live_collect',0) locked")[0]['locked'] != 1:
            log(status='already_running')
            return 3
        migrate(db, query)
        query(db, "UPDATE star_drama_live_account_run SET status='interrupted' WHERE status='running'")
        query(db, "UPDATE star_drama_live_run SET status='interrupted',finished_at=%s WHERE status='running'", (naive(anchor),))
        accounts, bound = accounts_for_run(db, set(args.account_id or []))
        if not accounts:
            raise CollectionError('no_eligible_accounts')
        query(db, '''INSERT INTO star_drama_live_run
            (run_id,started_at,published_from,published_through,status,eligible_accounts,requested_accounts,mode)
            VALUES (%s,%s,%s,%s,'running',%s,%s,%s)''',
            (run_id, naive(anchor), start.date(), anchor.date(), bound, len(accounts), mode))
        for row in accounts:
            query(db, '''INSERT INTO star_drama_live_account_run
                (run_id,account_id,status,task_count,item_count,request_count,finished_at)
                VALUES (%s,%s,'running',0,0,0,%s)''', (run_id, row['account_id'], naive(anchor)))
        db.commit()
        log(run_id=run_id, status='started', mode=mode, accounts=len(accounts), published_from=start.date(),
            published_through=anchor.date(), account_workers=3 if full_history else args.workers,
            per_account_interval=args.interval)
        results = []
        pacer, scan = Pacer(.04), scan_module()
        account_workers = 3 if full_history else args.workers
        with ThreadPoolExecutor(max_workers=account_workers) as pool:
            futures = [pool.submit(collect_account, row, run_id, start, end, anchor, pacer, args, scan,
                                   full_history, excluded_items) for row in accounts]
            for future in as_completed(futures):
                result = future.result()
                results.append(result)
                log(**result)
                query(db, '''UPDATE star_drama_live_run SET completed_accounts=%s,failed_accounts=%s,
                    item_count=%s,request_count=%s WHERE run_id=%s''',
                    (sum(r['status'] in ('complete', 'partial') for r in results),
                     sum(r['status'] == 'failed' for r in results),
                     sum(r['item_count'] for r in results), sum(r['request_count'] for r in results), run_id))
                db.commit()
        succeeded = sum(r['status'] == 'complete' for r in results)
        partial = sum(r['status'] == 'partial' for r in results)
        failed = sum(r['status'] == 'failed' for r in results)
        status = 'complete' if succeeded == len(accounts) else 'partial' if succeeded + partial else 'failed'
        query(db, 'UPDATE star_drama_live_run SET status=%s,finished_at=%s WHERE run_id=%s', (status, naive(shanghai_now()), run_id))
        db.commit()
        log(run_id=run_id, status=status, mode=mode, completed=succeeded + partial,
            partial=partial, failed=failed,
            items=sum(r['item_count'] for r in results), elapsed_seconds=round((shanghai_now()-anchor).total_seconds(),1))
        return 0 if status == 'complete' else 2
    finally:
        query(db, "SELECT RELEASE_LOCK('star_drama_live_collect')")
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true', help='Run the scheduled path once (default)')
    parser.add_argument('--account-id', action='append')
    parser.add_argument('--rediscover', action='store_true', help='Re-enumerate the full 30-day work list instead of cached discovery')
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--task-workers', type=int, default=3)
    parser.add_argument('--interval', type=float, default=.05)
    parser.add_argument('--timeout', type=int, default=25)
    parser.add_argument('--page-limit', type=int, default=500)
    parser.add_argument('--max-requests-per-account', type=int, default=3000)
    parser.add_argument('--weekly-full', action='store_true', help='Run one all-history refresh into the current MySQL database')
    args = parser.parse_args()
    if not 1 <= args.workers <= 6 or not 1 <= args.task_workers <= 4 or args.interval < .05 or args.timeout < 1 or args.page_limit < 1:
        parser.error('Invalid collector limits')
    if args.weekly_full:
        # Match the old datacenter's 1,000-page task-order ceiling while allowing
        # materially larger per-account weekly work than an ordinary 30-day run.
        args.page_limit = max(args.page_limit, 1000)
        args.max_requests_per_account = max(args.max_requests_per_account, 20000)
        args.task_workers = 1
    load_env(ROOT / '.env.local')
    return run_once(args)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        log(status='error', error_code=str(error) if isinstance(error, CollectionError) else type(error).__name__)
        sys.exit(1)
