"""Read back persisted results and reconcile the two daily tables. No DB writes."""
import argparse
import json

from collect_star_hourly import ROOT, load_env, db_connect, query, shanghai_now


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', default=str(shanghai_now().date()))
    args = parser.parse_args()
    load_env(ROOT / '.env.local')
    db = db_connect()
    try:
        report = {'date': args.date, 'checked_at': str(shanghai_now())}
        report['accounts'] = query(db, '''WITH latest AS (
            SELECT a.*,ROW_NUMBER() OVER(PARTITION BY a.account_id ORDER BY r.started_at DESC) rn
            FROM star_hourly_account_run a JOIN star_hourly_run r USING(run_id) WHERE r.published_through=%s
          ), totals AS (
            SELECT account_id,COUNT(*) video_count,SUM(daily_written) daily_count,
              SUM(cumulative_revenue) cumulative_revenue,SUM(cumulative_views) cumulative_views,
              SUM(CASE WHEN daily_written=1 THEN revenue END) revenue,
              SUM(CASE WHEN daily_written=1 THEN views END) views
            FROM star_hourly_item_day WHERE stat_date=%s GROUP BY account_id
          ) SELECT b.account_id,p.nickname,l.status,l.error_code,l.task_count,l.queried_tasks,l.request_count,
              COALESCE(t.video_count,0) video_count,COALESCE(t.daily_count,0) daily_count,
              t.cumulative_revenue,t.cumulative_views,t.revenue,t.views
            FROM account_login_binding b LEFT JOIN account_profile p USING(account_id)
            LEFT JOIN latest l ON l.account_id=b.account_id AND l.rn=1
            LEFT JOIN totals t ON t.account_id=b.account_id WHERE b.enabled=1 ORDER BY b.account_id''', (args.date, args.date))
        report['totals'] = query(db, '''SELECT COUNT(*) videos,SUM(daily_written) daily_rows,
            SUM(cumulative_revenue) cumulative_revenue,SUM(cumulative_views) cumulative_views,
            SUM(CASE WHEN daily_written=1 THEN revenue END) revenue,
            SUM(CASE WHEN daily_written=1 THEN views END) views
            FROM star_hourly_item_day WHERE stat_date=%s''', (args.date,))[0]
        report['checks'] = {}
        report['checks']['daily_mismatches'] = query(db, '''SELECT COUNT(*) n FROM star_hourly_item_day s
            LEFT JOIN material_day_details m ON m.material_id=s.material_id AND m.stat_date=s.stat_date
            LEFT JOIN account_day_details a ON a.material_id=s.material_id AND a.stat_date=s.stat_date
            WHERE s.stat_date=%s AND s.daily_written=1 AND
            (m.material_id IS NULL OR a.material_id IS NULL OR m.account_id<>a.account_id OR m.task_id<>a.task_id
              OR NOT(m.revenue<=>a.revenue) OR NOT(m.views<=>a.views)
              OR NOT(m.cumulative_revenue<=>a.cumulative_revenue) OR NOT(m.cumulative_views<=>a.cumulative_views)
              OR NOT(m.revenue<=>s.revenue) OR NOT(m.views<=>s.views)
              OR NOT(m.cumulative_revenue<=>s.cumulative_revenue) OR NOT(m.cumulative_views<=>s.cumulative_views)
              OR m.date<>a.date OR m.date<>s.collected_at OR m.stat_date<>DATE(m.date))''', (args.date,))[0]['n']
        report['checks']['outside_window'] = query(db, '''SELECT COUNT(*) n FROM star_hourly_item_day
            WHERE stat_date=%s AND (published_at<DATE_SUB(stat_date,INTERVAL 29 DAY)
            OR published_at>=DATE_ADD(stat_date,INTERVAL 1 DAY))''', (args.date,))[0]['n']
        # Calculate the baseline independently using the latest non-NULL prior-day observation.
        baselines = query(db, '''SELECT s.material_id,s.revenue,s.views,s.cumulative_revenue,s.cumulative_views,
            (SELECT m.cumulative_revenue FROM material_day_details m WHERE m.material_id=s.material_id
               AND m.stat_date<s.stat_date AND m.cumulative_revenue IS NOT NULL ORDER BY m.stat_date DESC LIMIT 1) prev_revenue,
            (SELECT m.cumulative_views FROM material_day_details m WHERE m.material_id=s.material_id
               AND m.stat_date<s.stat_date AND m.cumulative_views IS NOT NULL ORDER BY m.stat_date DESC LIMIT 1) prev_views
            FROM star_hourly_item_day s WHERE s.stat_date=%s AND s.daily_written=1''', (args.date,))
        bad = 0
        for row in baselines:
            for metric in ('revenue', 'views'):
                current = row['cumulative_' + metric]
                expected = current - (row['prev_' + metric] or 0) if current is not None else None
                bad += row[metric] != expected
        report['checks']['baseline_mismatches'] = bad
        # Account totals retain all older-video balances, not only this 30-day subset.
        rollups = query(db, '''SELECT d.account_id,SUM(d.cumulative_revenue) revenue,SUM(d.cumulative_views) views
            FROM material_day_details d JOIN (
              SELECT m.material_id,MAX(m.stat_date) stat_date FROM material_day_details m
              JOIN account_login_binding b ON b.account_id=m.account_id AND b.enabled=1
              GROUP BY m.material_id
            ) latest ON latest.material_id=d.material_id AND latest.stat_date=d.stat_date
            GROUP BY d.account_id''')
        account_values = {row['account_id']: row for row in query(db, '''SELECT a.account_id,a.total_revenue,a.total_views
            FROM account_info a JOIN account_login_binding b ON b.account_id=a.account_id AND b.enabled=1''')}
        report['checks']['account_total_mismatches'] = sum(
            row['revenue'] != account_values[row['account_id']]['total_revenue'] or
            row['views'] != account_values[row['account_id']]['total_views'] for row in rollups)
        report['runs'] = query(db, 'SELECT * FROM star_hourly_run WHERE published_through=%s ORDER BY started_at', (args.date,))
        path = ROOT / '.tools' / ('hourly-test-' + args.date + '.json')
        path.write_text(json.dumps(report, ensure_ascii=False, default=str, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=True, default=str), flush=True)
        if any(report['checks'].values()):
            raise RuntimeError('Hourly database reconciliation failed')
    finally:
        db.close()


if __name__ == '__main__':
    main()
