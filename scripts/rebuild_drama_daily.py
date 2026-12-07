"""Rebuild drama's derived daily rollup from business daily rows, without platform requests."""
import json
import uuid
from collect_star_hourly import ROOT, load_env, db_connect, query


def main():
    load_env(ROOT / '.env.local')
    db = db_connect()
    db._read_timeout = 300
    suffix = uuid.uuid4().hex[:10]
    stage = 'star_drama_daily_stage_' + suffix
    backup = 'star_drama_daily_backup_' + suffix
    try:
        if query(db, "SELECT GET_LOCK('star_daily_refresh',60) locked")[0]['locked'] != 1:
            raise RuntimeError('daily_refresh_busy')
        query(db, 'CREATE TABLE ' + stage + ' LIKE star_drama_task_account_day')
        query(db, '''INSERT INTO ''' + stage + '''(stat_date,task_id,account_id,revenue,views)
            SELECT stat_date,task_id,account_id,SUM(revenue),SUM(views)
            FROM account_day_details FORCE INDEX(idx_account_period_cover) WHERE is_baseline=0
            GROUP BY stat_date,task_id,account_id''')
        db.commit()
        expected = query(db, '''SELECT SUM(revenue) revenue,SUM(views) views
            FROM account_day_details FORCE INDEX(idx_account_period_cover) WHERE is_baseline=0''')[0]
        actual = query(db, 'SELECT SUM(revenue) revenue,SUM(views) views FROM ' + stage)[0]
        if actual != expected:
            raise RuntimeError('Rollup totals differ from business daily rows')
        query(db, 'RENAME TABLE star_drama_task_account_day TO ' + backup +
              ', ' + stage + ' TO star_drama_task_account_day')
        print(json.dumps(dict(status='complete', backup=backup, totals=actual), default=str), flush=True)
    finally:
        query(db, "SELECT RELEASE_LOCK('star_daily_refresh')")
        db.close()


if __name__ == '__main__':
    main()
