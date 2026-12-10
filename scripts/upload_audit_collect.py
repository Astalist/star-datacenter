"""Query current upload review state by account. No publishing calls are made."""
from __future__ import annotations
import argparse
import json
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

from collect_star_drama_live import (
    ROOT, CST, CollectionError, load_env, db_connect, accounts_for_run, Client, Pacer,
    profile_cookies, scan_module,
)
from collect_star_hourly import more, publication_time, query
from upload_audit_classify import classify


def audit_window(day):
    """Return the full Shanghai calendar day represented by an audit row."""
    start = datetime.combine(datetime.strptime(str(day), '%Y-%m-%d').date(),
                             datetime.min.time(), CST)
    return start, start + timedelta(days=1)


def audit_days(day, from_date, to_date):
    """Resolve one audit day or an inclusive backfill range."""
    if day and (from_date or to_date):
        raise ValueError('date_and_range_are_mutually_exclusive')
    if bool(from_date) != bool(to_date):
        raise ValueError('range_requires_both_dates')
    if not from_date:
        return [day]
    first = datetime.strptime(from_date, '%Y-%m-%d').date()
    last = datetime.strptime(to_date, '%Y-%m-%d').date()
    if last < first:
        raise ValueError('range_end_before_start')
    if (last - first).days > 30:
        raise ValueError('range_too_large')
    return [(first + timedelta(days=offset)).isoformat()
            for offset in range((last - first).days + 1)]


def default_audit_day(now):
    """Return yesterday in the collection timezone for scheduled audits."""
    return (now.date() - timedelta(days=1)).isoformat()


def direct_day_uploads(client, start, end, page_limit):
    """Read works published in one day from the creator page, never from a local ledger."""
    uploads, seen = {}, set()
    params = {'count': 40, 'min_cursor': int(start.timestamp() * 1000)}
    for _ in range(page_limit):
        body = client.get('works', params)
        rows = body.get('aweme_list')
        if not isinstance(rows, list) or 'has_more' not in body:
            raise CollectionError('audit_works_invalid_page')
        for row in rows:
            if not isinstance(row, dict):
                continue
            item_id = str(row.get('aweme_id') or row.get('item_id') or '')
            published = publication_time(row.get('create_time'))
            if not item_id.isdigit() or not published or not start <= published < end:
                continue
            uploads[item_id] = {
                'task_id': str(row.get('task_id') or row.get('challenge_id') or ''),
                'uploaded_at': published.replace(tzinfo=None),
                'title': str(row.get('desc') or row.get('description') or '')[:500],
                'work': row,
            }
        if not more(body['has_more']):
            return uploads
        cursor = body.get('max_cursor')
        if cursor is None or str(cursor) in seen:
            raise CollectionError('audit_works_invalid_cursor')
        seen.add(str(cursor))
        params = {**params, 'max_cursor': cursor}
    raise CollectionError('audit_works_page_limit')


def direct_review_statuses(client, uploads):
    """Fetch review fields for the day's works from the creator API."""
    statuses = {}
    for offset in range(0, len(uploads), 50):
        ids = list(uploads)[offset:offset + 50]
        body = client.get('metrics', {
            'ids': ','.join(ids),
            'fields': 'metrics,status,review,visibility',
        })
        rows = body.get('items')
        if not isinstance(rows, list):
            raise CollectionError('audit_metrics_invalid_page')
        for row in rows:
            if not isinstance(row, dict):
                continue
            item_id = str(row.get('id') or row.get('aweme_id') or row.get('item_id') or '')
            if item_id in uploads:
                statuses[item_id] = row
    return statuses


def fetch_account_uploads(account, start, end, pacer, common, scan):
    """Read one account's published works and review status without mutating it."""
    client = None
    try:
        client = Client(profile_cookies(account, scan), pacer, common)
        client.refresh_star_session()
        uploads = direct_day_uploads(client, start, end, common.page_limit)
        statuses = direct_review_statuses(client, uploads)
        return {
            'account_id': account['account_id'],
            'status': 'complete',
            'uploads': uploads,
            'statuses': statuses,
            'requests': client.requests,
            'error_code': None,
        }
    except Exception as error:
        return {
            'account_id': account['account_id'],
            'status': 'failed',
            'uploads': {},
            'statuses': {},
            'requests': client.requests if client else 0,
            'error_code': str(error) if isinstance(error, CollectionError) else type(error).__name__,
        }
    finally:
        if client:
            client.close()


def migrate(db):
    for name in ('upload-audit-rate.sql',):
        for statement in (ROOT / 'sql' / name).read_text(encoding='utf-8').split(';'):
            if statement.strip():
                query(db, statement)


def account_day_plan(accounts):
    """Freeze one row per eligible online account before any creator-page requests."""
    return [(account['account_id'], account) for account in sorted(accounts, key=lambda row: row['account_id'])]


def uploads_for_day(uploads, day):
    return {item_id: meta for item_id, meta in uploads.items()
            if meta['uploaded_at'].date().isoformat() == day}


def save_account_day(db, day, account_id, uploads, statuses, final, round_number, checked_at):
    """Replace one account/day snapshot only after its creator-page pull succeeded."""
    query(db, 'DELETE FROM account_upload_audit_video WHERE stat_date=%s AND account_id=%s',
          (day, account_id))
    if uploads:
        for item_id, meta in uploads.items():
            status = statuses.get(item_id) or {}
            row = {**meta['work'], **status}
            code, text = classify(row)
            query(db, '''INSERT INTO account_upload_audit_video
                (stat_date,account_id,item_id,task_id,title,uploaded_at,status_code,status_text,raw_status,checked_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE
                task_id=VALUES(task_id),title=VALUES(title),uploaded_at=VALUES(uploaded_at),
                status_code=VALUES(status_code),status_text=VALUES(status_text),raw_status=VALUES(raw_status),
                checked_at=VALUES(checked_at)''',
                  (day, account_id, item_id, meta['task_id'],
                   str(status.get('description') or status.get('desc') or meta['title'])[:500],
                   meta['uploaded_at'], code, text, json.dumps(row, ensure_ascii=False), checked_at))
        query(db, '''INSERT INTO account_upload_audit_day
            (stat_date,account_id,uploaded_count,normal_count,reviewing_count,rejected_count,
             reduced_count,private_count,deleted_count,pending_count,pass_rate,checked_at,
             is_final,check_round,error_code)
            SELECT stat_date,account_id,COUNT(*),
              SUM(status_code='normal'),SUM(status_code='reviewing'),SUM(status_code='rejected'),
              SUM(status_code='reduced'),SUM(status_code='private'),SUM(status_code='deleted'),
              SUM(status_code='pending'),SUM(status_code='normal')/NULLIF(COUNT(*),0),%s,%s,%s,NULL
            FROM account_upload_audit_video WHERE stat_date=%s AND account_id=%s
            GROUP BY stat_date,account_id
            ON DUPLICATE KEY UPDATE uploaded_count=VALUES(uploaded_count),
             normal_count=VALUES(normal_count),reviewing_count=VALUES(reviewing_count),
             rejected_count=VALUES(rejected_count),reduced_count=VALUES(reduced_count),
             private_count=VALUES(private_count),deleted_count=VALUES(deleted_count),
             pending_count=VALUES(pending_count),pass_rate=VALUES(pass_rate),
             checked_at=VALUES(checked_at),is_final=VALUES(is_final),check_round=VALUES(check_round),
             error_code=NULL,finalized_at=IF(VALUES(is_final)=1,VALUES(checked_at),finalized_at)''',
              (checked_at, final, round_number, day, account_id))
    else:
        query(db, '''INSERT INTO account_upload_audit_day
            (stat_date,account_id,uploaded_count,normal_count,reviewing_count,rejected_count,
             reduced_count,private_count,deleted_count,pending_count,pass_rate,checked_at,
             is_final,check_round,error_code)
            VALUES(%s,%s,0,0,0,0,0,0,0,0,NULL,%s,%s,%s,NULL)
            ON DUPLICATE KEY UPDATE uploaded_count=0,normal_count=0,reviewing_count=0,
             rejected_count=0,reduced_count=0,private_count=0,deleted_count=0,pending_count=0,
             pass_rate=NULL,checked_at=VALUES(checked_at),is_final=VALUES(is_final),
             check_round=VALUES(check_round),error_code=NULL,
             finalized_at=IF(VALUES(is_final)=1,VALUES(checked_at),finalized_at)''',
              (day, account_id, checked_at, final, round_number))
    db.commit()


def save_account_error(db, day, account_id, uploaded_count, round_number, checked_at, error_code):
    db.rollback()
    query(db, '''INSERT INTO account_upload_audit_day
        (stat_date,account_id,uploaded_count,pending_count,checked_at,is_final,check_round,error_code)
        VALUES(%s,%s,%s,%s,%s,0,%s,%s) ON DUPLICATE KEY UPDATE
        uploaded_count=VALUES(uploaded_count),normal_count=0,reviewing_count=0,
        rejected_count=0,reduced_count=0,private_count=0,deleted_count=0,
        pending_count=VALUES(pending_count),pass_rate=NULL,checked_at=VALUES(checked_at),
        is_final=0,check_round=VALUES(check_round),error_code=VALUES(error_code)''',
          (day, account_id, uploaded_count, uploaded_count, checked_at, round_number, error_code[:100]))
    db.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date')
    parser.add_argument('--from-date', help='Inclusive historical backfill start, YYYY-MM-DD')
    parser.add_argument('--to-date', help='Inclusive historical backfill end, YYYY-MM-DD')
    parser.add_argument('--slot', choices=('09:00', '15:00', '21:00'))
    parser.add_argument('--final', action='store_true')
    parser.add_argument('--recheck-final', action='store_true')
    parser.add_argument('--page-limit', type=int, default=50)
    parser.add_argument('--workers', type=int, default=6)
    args = parser.parse_args()
    if args.page_limit < 1 or not 1 <= args.workers <= 6:
        parser.error('Invalid collection limits')
    load_env(ROOT / '.env.local')
    now = datetime.now(CST)
    day = args.date or default_audit_day(now)
    try:
        days = audit_days(args.date if (args.from_date or args.to_date) else day,
                          args.from_date, args.to_date)
    except ValueError as error:
        parser.error(str(error))
    final = args.final or args.slot == '21:00'
    db = db_connect()
    try:
        migrate(db)
        accounts, _ = accounts_for_run(db, [])
        plan = account_day_plan(accounts)
        start, _ = audit_window(days[0])
        _, end = audit_window(days[-1])
        runs = {}
        for audit_day in days:
            round_number = 1 + int(query(
                db, 'SELECT COUNT(*) n FROM account_upload_audit_run WHERE stat_date=%s', (audit_day,)
            )[0]['n'])
            run_id = uuid.uuid4().hex
            runs[audit_day] = {'run_id': run_id, 'round_number': round_number}
            query(db, '''INSERT INTO account_upload_audit_run
                (run_id,started_at,stat_date,check_round,scheduled_slot,is_final,status,account_count)
                VALUES(%s,%s,%s,%s,%s,%s,'running',%s)''',
                  (run_id, now.replace(tzinfo=None), audit_day, round_number,
                   args.slot, final, len(plan)))
        db.commit()
        scan = scan_module()
        pacer = Pacer(.04)
        common = type('Args', (), dict(timeout=25, max_requests_per_account=3000,
                                        page_limit=args.page_limit))()
        completed = {audit_day: 0 for audit_day in days}
        errors = {audit_day: 0 for audit_day in days}
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(fetch_account_uploads, account, start, end, pacer, common, scan)
                       for _, account in plan]
            for future in as_completed(futures):
                result = future.result()
                account_id = result['account_id']
                stamp = datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S')
                for audit_day in days:
                    run = runs[audit_day]
                    uploads = uploads_for_day(result['uploads'], audit_day)
                    if result['status'] == 'complete':
                        try:
                            save_account_day(db, audit_day, account_id, uploads, result['statuses'],
                                             final, run['round_number'], stamp)
                            completed[audit_day] += 1
                        except Exception as error:
                            errors[audit_day] += 1
                            save_account_error(db, audit_day, account_id, len(uploads),
                                               run['round_number'], stamp, type(error).__name__)
                    else:
                        errors[audit_day] += 1
                        save_account_error(db, audit_day, account_id, len(uploads),
                                           run['round_number'], stamp, result['error_code'])
                print(json.dumps({
                    'account_id': account_id,
                    'status': result['status'],
                    'items': len(result['uploads']),
                    'requests': result['requests'],
                    'error_code': result['error_code'],
                }, ensure_ascii=False), flush=True)
        for audit_day in days:
            run = runs[audit_day]
            status = 'complete' if not errors[audit_day] else 'partial' if completed[audit_day] else 'failed'
            query(db, '''UPDATE account_upload_audit_run SET finished_at=%s,status=%s,checked_count=%s,error_count=%s,
                is_final=CASE WHEN error_count=0 THEN is_final ELSE 0 END
                WHERE run_id=%s''', (datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S'), status,
                                     completed[audit_day], errors[audit_day], run['run_id']))
        db.commit()
        report = [{'date': audit_day, 'run_id': runs[audit_day]['run_id'], 'accounts': len(plan),
                   'checked': completed[audit_day], 'errors': errors[audit_day]}
                  for audit_day in days]
        print(json.dumps({'status': 'complete' if not any(errors.values()) else 'partial',
                          'days': report}, ensure_ascii=False), flush=True)
        return 0 if not any(errors.values()) else 2
    except Exception as error:
        db.rollback()
        try:
            for run in locals().get('runs', {}).values():
                query(db, '''UPDATE account_upload_audit_run SET finished_at=%s,status='failed',error_message=%s
                    WHERE run_id=%s''', (datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S'),
                                         type(error).__name__, run['run_id']))
            db.commit()
        except Exception:
            pass
        raise
    finally:
        db.close()


if __name__ == '__main__':
    sys.exit(main())
