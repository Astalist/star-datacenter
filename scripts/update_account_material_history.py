"""Append source snapshot dates to the existing account and material daily tables.

Use the historical import's latest non-null cumulative / 1000 policy.
Keep account authorization state and group assignment untouched.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import argparse
import json
import sys
import uuid
from pathlib import Path

import pymysql

from collect_star_ori import load_env
from import_account_material_history import connect, money, rows


ROOT = Path(__file__).resolve().parent.parent
CST = timezone(timedelta(hours=8))
COLS = ('account_id', 'date', 'task_id', 'material_id', 'revenue', 'views',
        'cumulative_revenue', 'cumulative_views', 'is_baseline', 'stat_date')


def log(event, **data):
    print(json.dumps({'event': event, **data}, ensure_ascii=False, default=str), flush=True)


def execute(db, query, params=()):
    with db.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall() if cur.description else None


def fingerprint(source, first, last):
    return rows(source, """SELECT stat_date,COUNT(*) n,SUM(reward_amount) reward,
        SUM(view_count) views,MAX(etl_time) etl
        FROM dwd_tiktok_star_material_report
        WHERE stat_date BETWEEN %s AND %s GROUP BY stat_date ORDER BY stat_date""",
        (first, last))


def load_existing_state(local, before=None):
    """Get latest observed cumulative values and established owner for each material."""
    state = {}
    with local.cursor(pymysql.cursors.SSDictCursor) as cur:
        cur.execute("""SELECT material_id,account_id,task_id,cumulative_revenue,cumulative_views
            FROM material_day_details """ + ("WHERE stat_date<%s " if before else "") +
            "ORDER BY material_id,stat_date", (before,) if before else ())
        for row in cur:
            previous = state.get(str(row['material_id']), (None, None, None, None))
            state[str(row['material_id'])] = (
                str(row['account_id']), str(row['task_id']),
                int(row['cumulative_revenue'] * 1000) if row['cumulative_revenue'] is not None else previous[2],
                int(row['cumulative_views']) if row['cumulative_views'] is not None else previous[3],
            )
    return state


def load_source_owners(source):
    owners, conflicts = {}, set()
    with source.cursor(pymysql.cursors.SSDictCursor) as cur:
        cur.execute('SELECT item_id,aweme_id,task_id FROM dwd_tiktok_star_task_material')
        for row in cur:
            item = str(row['item_id'])
            owner = (str(row['aweme_id'] or '').strip(), str(row['task_id'] or '').strip())
            if item in conflicts:
                continue
            if item in owners and owners[item] != owner:
                conflicts.add(item)
                del owners[item]
            elif owner[0] and owner[1]:
                owners[item] = owner
    return owners, conflicts


def insert_batch(local, table, batch):
    if not batch:
        return
    quote = chr(96)
    columns = ','.join(quote + name + quote for name in COLS)
    marks = ','.join(['%s'] * len(COLS))
    with local.cursor() as cur:
        cur.executemany('INSERT INTO ' + table + ' (' + columns + ') VALUES (' + marks + ')', batch)
    local.commit()
    batch.clear()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--end', help='Last source snapshot date, YYYY-MM-DD; default latest through today')
    parser.add_argument('--chunk-size', type=int, default=2500)
    parser.add_argument('--replace-from', help='Back up and replace this date onward; preserve all earlier baseline/history')
    args = parser.parse_args()
    if not 1 <= args.chunk_size <= 10000:
        raise ValueError('Invalid chunk size')
    load_env(ROOT / '.env.local')
    local = connect('MYSQL', True)
    source = connect('SOURCE_DORIS')
    accounts_db = connect('SOURCE_ACCOUNT')
    suffix = uuid.uuid4().hex[:10]
    stage_day = 'account_day_details_refresh_' + suffix
    stage_material = 'material_day_details_refresh_' + suffix
    staged = False
    locked = False
    try:
        if execute(local, "SELECT GET_LOCK('star_daily_refresh',0) acquired")[0]['acquired'] != 1:
            raise RuntimeError('Another daily refresh is running')
        locked = True
        bounds = rows(local, """SELECT
            (SELECT MAX(stat_date) FROM account_day_details) account_last,
            (SELECT MAX(stat_date) FROM material_day_details) material_last""")[0]
        if not bounds['account_last'] or bounds['account_last'] != bounds['material_last']:
            raise RuntimeError('Daily table dates disagree')
        previous_date = bounds['account_last']
        latest = rows(source, 'SELECT MAX(stat_date) latest FROM dwd_tiktok_star_material_report')[0]['latest']
        if isinstance(latest, str):
            latest = date.fromisoformat(latest)
        today = datetime.now(CST).date()
        end = date.fromisoformat(args.end) if args.end else min(latest, today - timedelta(days=1))
        if end > latest or end >= today:
            raise ValueError('Requested end date is beyond available snapshots')
        first = date.fromisoformat(args.replace_from) if args.replace_from else previous_date + timedelta(days=1)
        if args.replace_from:
            baseline = rows(local, 'SELECT MIN(stat_date) d FROM material_day_details WHERE is_baseline=1')[0]['d']
            if not baseline or first <= baseline or end >= today:
                raise ValueError('Historical replacement must follow baseline and end before today')
        if first > end:
            log('already_current',local_through=previous_date,source_through=latest)
            return
        start_anchor = datetime.now(CST).replace(tzinfo=None)
        before = fingerprint(source, first, end)
        expected_days = [first + timedelta(days=i) for i in range((end-first).days+1)]
        if [r['stat_date'] for r in before] != expected_days or any(not r['n'] for r in before):
            raise RuntimeError('Source daily snapshots are incomplete')
        log('window',from_date=first,through=end,source_rows=sum(r['n'] for r in before),
            latest_source_etl=max(r['etl'] for r in before))
        state = load_existing_state(local, first if args.replace_from else None)
        local_accounts = {
            str(r['account_id']): r
            for r in rows(local,'SELECT account_id,total_revenue,total_views FROM account_info')
        }
        if args.replace_from:
            opening = defaultdict(lambda: [None, None])
            for account, task, revenue, views in state.values():
                for i, value in enumerate((revenue, views)):
                    if value is not None:
                        opening[account][i] = (opening[account][i] or 0) + value
            for account, prior in local_accounts.items():
                prior['total_revenue'] = money(opening[account][0])
                prior['total_views'] = opening[account][1]
        scanned_accounts = {str(r['account_id']) for r in rows(local,'SELECT account_id FROM account_profile')}
        owners, conflicts = load_source_owners(source)
        task_counts = {
            str(row['aweme_id']): int(row['n'])
            for row in rows(source, 'SELECT aweme_id,COUNT(DISTINCT task_id) n FROM dwd_tiktok_star_aweme_task GROUP BY aweme_id')
        }
        follower_counts = {}
        for row in rows(accounts_db, """SELECT aweme_id,follow_count FROM tiktok_account_info
            WHERE aweme_id IS NOT NULL ORDER BY gmt_modified,id"""):
            follower_counts[str(row['aweme_id']).strip()] = row['follow_count']
        log('source_checked',known_materials=len(state),source_relations=len(owners),
            ambiguous_relations=len(conflicts),accounts=len(local_accounts))
        execute(local, 'CREATE TABLE ' + stage_day + ' LIKE account_day_details')
        staged = True
        execute(local, 'CREATE TABLE ' + stage_material + ' LIKE material_day_details')
        local.commit()

        pending = []
        increments = defaultdict(lambda: [0, 0])
        counts = Counter()
        daily = []
        for day in expected_days:
            stamp = start_anchor if day == start_anchor.date() else datetime.combine(day, datetime.min.time())
            day_rows = rows(source, """SELECT item_id,reward_amount,view_count,etl_time
                FROM dwd_tiktok_star_material_report WHERE stat_date=%s""", (day,))
            seen = set()
            day_written = 0
            for row in day_rows:
                item = str(row['item_id'])
                if item in seen:
                    raise RuntimeError('Duplicate source material/date')
                seen.add(item)
                old = state.get(item)
                if old:
                    account, task, prev_revenue, prev_views = old
                    if item in owners and owners[item] != (account, task):
                        counts['existing_owner_disagreement'] += 1
                else:
                    if item in conflicts:
                        counts['ownership_conflict'] += 1
                        continue
                    owner = owners.get(item)
                    if not owner:
                        counts['missing_relation'] += 1
                        continue
                    account, task = owner
                    if account not in local_accounts:
                        counts['unknown_account'] += 1
                        continue
                    prev_revenue = prev_views = None
                values = [row['reward_amount'], row['view_count']]
                previous = [prev_revenue, prev_views]
                current = [int(value) if value is not None else previous[i]
                           for i, value in enumerate(values)]
                delta = [(current[i] - (previous[i] or 0)) if values[i] is not None
                         else (0 if previous[i] is not None else None) for i in (0, 1)]
                pending.append((account, stamp, task, item, money(delta[0]),
                                delta[1], money(current[0]), current[1], 0, day))
                state[item] = (account, task, current[0], current[1])
                for i in (0, 1):
                    increments[account][i] += delta[i] or 0
                day_written += 1
                if len(pending) >= args.chunk_size:
                    insert_batch(local, stage_day, pending)
            insert_batch(local, stage_day, pending)
            daily.append({'date': str(day), 'source_rows': len(day_rows), 'staged_rows': day_written})
            log('day_staged', **daily[-1])
        columns = ','.join(chr(96) + name + chr(96) for name in COLS)
        execute(local, 'INSERT INTO ' + stage_material + ' (' + columns + ') SELECT ' + columns + ' FROM ' + stage_day)
        local.commit()
        expected = sum(row['staged_rows'] for row in daily)
        for table in (stage_day, stage_material):
            actual = rows(local, 'SELECT COUNT(*) n,SUM(revenue) revenue,SUM(views) views FROM ' + table)[0]
            if actual['n'] != expected:
                raise RuntimeError('Stage row count mismatch')
            if (actual['revenue'] or Decimal(0)) != money(sum(v[0] for v in increments.values())):
                raise RuntimeError('Stage revenue mismatch')
            if (actual['views'] or 0) != sum(v[1] for v in increments.values()):
                raise RuntimeError('Stage views mismatch')
        after = fingerprint(source, first, end)
        stable_count = len(expected_days) - (1 if end == today else 0)
        if after[:stable_count] != before[:stable_count]:
            raise RuntimeError('A completed source date changed during refresh; no dashboard tables updated')
        if end == today and after[-1] != before[-1]:
            log('today_source_continued_updating',initial_rows=before[-1]['n'],
                later_rows=after[-1]['n'],captured_rows=daily[-1]['source_rows'])
        if rows(local, 'SELECT MAX(stat_date) last FROM account_day_details')[0]['last'] != previous_date:
            raise RuntimeError('Dashboard changed during refresh')
        log('stage_validated',rows_per_table=expected,issues=dict(counts),
            revenue_delta=money(sum(v[0] for v in increments.values())))

        # Publish both detail tables and account totals in one transaction.
        if args.replace_from:
            for table in ('account_info', 'account_day_details', 'material_day_details'):
                backup = table + '_cutover_' + suffix
                execute(local, 'CREATE TABLE ' + backup + ' LIKE ' + table)
                execute(local, 'INSERT INTO ' + backup + ' SELECT * FROM ' + table +
                        ('' if table == 'account_info' else ' WHERE stat_date>=%s'),
                        () if table == 'account_info' else (first,))
                local.commit()
                log('backup', table=table, backup=backup)
        try:
            local.begin()
            if args.replace_from:
                for table in ('account_day_details', 'material_day_details'):
                    execute(local, 'DELETE FROM ' + table + ' WHERE stat_date>=%s', (first,))
            execute(local, 'INSERT INTO account_day_details SELECT * FROM ' + stage_day)
            execute(local, 'INSERT INTO material_day_details SELECT * FROM ' + stage_material)
            update = []
            for account, prior in local_accounts.items():
                revenue_delta, views_delta = increments[account]
                revenue = ((prior['total_revenue'] or Decimal(0)) + money(revenue_delta)
                           if prior['total_revenue'] is not None or revenue_delta else None)
                views = ((prior['total_views'] or 0) + views_delta
                         if prior['total_views'] is not None or views_delta else None)
                # Scanner's account_info follower count is newer than the legacy source metadata.
                source_followers = None if account in scanned_accounts else follower_counts.get(account)
                update.append((revenue, views, task_counts.get(account), source_followers, account))
            with local.cursor() as cur:
                cur.executemany("""UPDATE account_info SET total_revenue=%s,total_views=%s,
                    total_tasks=COALESCE(%s,total_tasks),total_follows=COALESCE(%s,total_follows)
                    WHERE account_id=%s""", update)
            local.commit()
        except BaseException:
            local.rollback()
            raise
        log('published',through=end,rows_per_table=expected,accounts_updated=len(update),
            issues=dict(counts),refresh_anchor=start_anchor)
    finally:
        if staged:
            for table in (stage_day, stage_material):
                try:
                    execute(local, 'DROP TABLE IF EXISTS ' + table)
                except Exception:
                    pass
            local.commit()
        if locked:
            execute(local, "SELECT RELEASE_LOCK('star_daily_refresh')")
        local.close()
        source.close()
        accounts_db.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        log('failed',error_type=type(error).__name__,message=str(error)[:200])
        sys.exit(1)
