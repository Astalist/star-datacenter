"""Publish already collected successful snapshots into today's business daily tables.

No Douyin requests. Reusable after a historical backfill: today's values always
subtract the final stored observation before today, and same-day writes overwrite.
"""
import argparse
import json

from collect_star_hourly import (
    ROOT, CST, load_env, db_connect, query, save_daily, shanghai_now,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    load_env(ROOT / '.env.local')
    db = db_connect()
    try:
        run = query(db, 'SELECT * FROM star_drama_live_run WHERE run_id=%s', (args.run_id,))
        if not run or run[0]['started_at'].date() != shanghai_now().date():
            raise ValueError("Only today's collected run may be replayed")
        accounts = query(db, """SELECT ar.account_id,a.total_tasks
            FROM star_drama_live_account_run ar JOIN account_info a USING(account_id)
            WHERE ar.run_id=%s AND ar.status='complete' AND a.account_status='online'
            ORDER BY ar.account_id""", (args.run_id,))
        written = 0
        for account in accounts:
            rows = query(db, """SELECT * FROM star_drama_live_item
                WHERE account_id=%s AND run_id=%s""", (account['account_id'], args.run_id))
            if not rows:
                continue
            stamp = rows[0]['collected_at']
            if any(row['collected_at'] != stamp for row in rows):
                raise ValueError('Mixed collection anchors for one account')
            videos = {row['item_id']: dict(
                task_id=row['task_id'], task_name=row['task_name'], title=row['title'],
                published_at=row['published_at'], revenue=row['cumulative_revenue'],
                views=row['cumulative_views']) for row in rows}
            try:
                count = save_daily(db, args.run_id, account['account_id'], videos,
                                   stamp.replace(tzinfo=CST), account['total_tasks'])
                db.commit()
                written += count
            finally:
                query(db, "SELECT RELEASE_LOCK('star_daily_refresh')")
            print(json.dumps(dict(account=account['account_id'], rows=count)), flush=True)
        print(json.dumps(dict(status='complete', accounts=len(accounts), rows=written)), flush=True)
    finally:
        db.close()


if __name__ == '__main__':
    main()
