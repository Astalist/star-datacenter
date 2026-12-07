"""Exercise hourly writes using connection-local temporary tables, never production rows."""
from datetime import datetime, timedelta
from decimal import Decimal

from collect_star_hourly import ROOT, CST, load_env, db_connect, query, save_daily, CollectionError


def main():
    load_env(ROOT / '.env.local')
    db = db_connect()
    try:
        for table in ('account_info', 'account_day_details', 'material_day_details', 'star_drama_live_item',
                      'star_drama_task_account_day'):
            ddl = query(db, f'SHOW CREATE TABLE {table}')[0]['Create Table']
            query(db, ddl.replace('CREATE TABLE', 'CREATE TEMPORARY TABLE', 1))
        query(db, "INSERT INTO account_info(account_id,total_revenue,total_views,account_status) VALUES ('hourly-test',100,200,'online')")
        for table in ('account_day_details', 'material_day_details'):
            query(db, f'''INSERT INTO {table}(account_id,task_id,material_id,`date`,stat_date,
                cumulative_revenue,cumulative_views,is_baseline) VALUES
                ('hourly-test','1','11','2026-11-16','2026-11-16',100,200,1)''')
        db.commit()
        anchor = datetime(2026, 11, 17, 12, tzinfo=CST)
        videos = {'11': dict(item_id='11', task_id='1', task_name='test', title='test',
                             published_at=datetime(2026, 11, 1), revenue=Decimal('110'), views=230)}
        def save(stamp, run):
            try:
                save_daily(db, run, 'hourly-test', videos, stamp, 1)
                db.commit()
            finally:
                query(db, "SELECT RELEASE_LOCK('star_daily_refresh')")
        save(anchor, 'a'*32)
        videos['11'].update(revenue=Decimal('115'), views=250)
        save(anchor+timedelta(hours=1), 'b'*32)
        # A duplicate retry neither inserts an extra daily row nor increments the account twice.
        save(anchor+timedelta(hours=1), 'b'*32)
        rows = query(db, "SELECT * FROM material_day_details WHERE stat_date='2026-11-17'")
        assert len(rows) == 1 and rows[0]['revenue'] == Decimal('15') and rows[0]['views'] == 50
        assert query(db, 'SELECT total_revenue,total_views FROM account_info')[0] == dict(total_revenue=Decimal('115'),total_views=250)
        assert query(db, 'SELECT * FROM account_day_details ORDER BY stat_date') == query(db, 'SELECT * FROM material_day_details ORDER BY stat_date')
        snapshot = query(db, 'SELECT cumulative_revenue,cumulative_views,run_id FROM star_drama_live_item')[0]
        assert snapshot == dict(cumulative_revenue=Decimal('115'),cumulative_views=250,run_id='b'*32)
        # Null revenue retains the last valid value; corrections may reduce cumulative views.
        videos['11'].update(revenue=None, views=190)
        save(anchor+timedelta(hours=2), 'c'*32)
        rows = query(db, "SELECT * FROM material_day_details WHERE stat_date='2026-11-17'")
        assert rows[0]['revenue'] == Decimal('15') and rows[0]['views'] == -10
        assert query(db, 'SELECT total_revenue,total_views FROM account_info')[0] == dict(total_revenue=Decimal('115'),total_views=190)
        # A zero reward after a positive cumulative value is unavailable data,
        # so the daily total and account balance remain based on the last positive value.
        videos['11'].update(revenue=Decimal('0'), views=190)
        save(anchor+timedelta(hours=3), 'c'*32)
        rows = query(db, "SELECT * FROM material_day_details WHERE stat_date='2026-11-17'")
        assert rows[0]['revenue'] == Decimal('15') and rows[0]['cumulative_revenue'] == Decimal('115')
        assert query(db, 'SELECT total_revenue,total_views FROM account_info')[0] == dict(total_revenue=Decimal('115'),total_views=190)
        # A late batch cannot overwrite a newer snapshot.
        try:
            save(anchor, 'd'*32)
        except CollectionError as error:
            assert str(error) == 'newer_daily_snapshot_exists'
        else:
            raise AssertionError('Stale batch accepted')
        # A failure in the second business table rolls back the first write too.
        class FailingCursor:
            def __init__(self): self.inner = db.cursor()
            def __enter__(self): return self
            def __exit__(self, *args): self.inner.close()
            def __getattr__(self, key): return getattr(self.inner, key)
            def executemany(self, sql, values):
                if sql.startswith('INSERT INTO material_day_details'):
                    raise RuntimeError('simulated_second_table_failure')
                return self.inner.executemany(sql, values)
        class FailingDB:
            def cursor(self): return FailingCursor()
            def rollback(self): db.rollback()
        try:
            videos['11'].update(revenue=Decimal('999'), views=999)
            save_daily(FailingDB(), 'e'*32, 'hourly-test', videos, anchor+timedelta(hours=4), 1)
        except RuntimeError:
            pass
        else:
            raise AssertionError('Failure was not injected')
        finally:
            query(db, "SELECT RELEASE_LOCK('star_daily_refresh')")
        assert query(db, 'SELECT * FROM account_day_details ORDER BY stat_date') == query(db, 'SELECT * FROM material_day_details ORDER BY stat_date')
        assert query(db, "SELECT cumulative_revenue FROM account_day_details WHERE stat_date='2026-11-17'")[0]['cumulative_revenue'] == Decimal('115')
        assert query(db, 'SELECT cumulative_revenue,cumulative_views FROM star_drama_live_item')[0] == dict(cumulative_revenue=Decimal('115'),cumulative_views=190)
        # The next date creates a new row, using the previous day's finalized observation as baseline.
        videos['11'].update(revenue=Decimal('120'), views=210)
        save(anchor+timedelta(days=1), 'f'*32)
        rows = query(db, "SELECT revenue,views FROM material_day_details WHERE stat_date='2026-11-18'")
        assert rows[0] == dict(revenue=Decimal('5'),views=20)
        assert query(db, 'SELECT COUNT(*) n FROM material_day_details')[0]['n'] == 3
        assert query(db, "SELECT revenue,views FROM star_drama_task_account_day WHERE stat_date='2026-11-18'")[0] == rows[0]
        # Only accounts still marked online may publish a new daily snapshot.
        query(db, "UPDATE account_info SET account_status='error'")
        db.commit()
        try:
            save(anchor+timedelta(days=1, hours=1), 'g'*32)
        except CollectionError as error:
            assert str(error) == 'account_not_online'
        else:
            raise AssertionError('Error account was refreshed')
        query(db, "UPDATE account_info SET account_status='offline'")
        db.commit()
        try:
            save(anchor+timedelta(days=1, hours=2), 'h'*32)
        except CollectionError as error:
            assert str(error) == 'account_not_online'
        else:
            raise AssertionError('Offline account was refreshed')
        print('PASS: real MySQL temporary tables; same-day overwrite, idempotency, baseline, nulls, corrections, stale writes, rollback, next day, online-only writes')
    finally:
        db.close()


if __name__ == '__main__':
    main()
