"""Reconcile the existing drama snapshot, both daily tables, and dashboard aggregation."""
import json
from decimal import Decimal

import requests
from collect_star_hourly import ROOT, load_env, db_connect, query, shanghai_now


def main():
    load_env(ROOT / '.env.local')
    db = db_connect()
    today = shanghai_now().date()
    try:
        report = {'date': str(today), 'checked_at': str(shanghai_now())}
        report['accounts'] = query(db, '''WITH attempts AS (
          SELECT ar.*,ROW_NUMBER() OVER(PARTITION BY ar.account_id ORDER BY r.started_at DESC) rn
          FROM star_drama_live_account_run ar JOIN star_drama_live_run r USING(run_id)
          WHERE r.mode='hourly' AND r.published_through=%s
        ) SELECT a.account_id,p.nickname,ar.run_id,ar.status,ar.error_code,ar.item_count,ar.request_count,
            ar.queried_tasks,ar.elapsed_ms FROM account_login_binding a
          LEFT JOIN account_profile p USING(account_id)
          LEFT JOIN attempts ar ON ar.account_id=a.account_id AND ar.rn=1 WHERE a.enabled=1
          ORDER BY a.account_id''', (today,))
        report['runs'] = query(db, "SELECT * FROM star_drama_live_run WHERE mode='hourly' AND published_through=%s ORDER BY started_at", (today,))
        latest_run = report['runs'][-1]['run_id']
        report['snapshot_freshness'] = query(db, '''SELECT d.account_id,p.nickname,COUNT(*) videos,
            SUM(d.run_id=%s) refreshed_this_run,MIN(d.collected_at) oldest_snapshot,
            MAX(d.collected_at) newest_snapshot FROM star_drama_live_item d
          JOIN account_login_binding b ON b.account_id=d.account_id AND b.enabled=1
          LEFT JOIN account_profile p ON p.account_id=d.account_id
          WHERE d.published_at>=DATE_SUB(%s,INTERVAL 29 DAY) AND d.published_at<DATE_ADD(%s,INTERVAL 1 DAY)
          GROUP BY d.account_id,p.nickname''', (latest_run,today,today))
        report['totals'] = query(db, '''SELECT COUNT(*) videos,COUNT(DISTINCT d.account_id) accounts_with_videos,
            COUNT(DISTINCT d.drama_name) named_dramas,SUM(d.cumulative_revenue) cumulative_revenue,
            SUM(d.cumulative_views) cumulative_views,SUM(m.revenue) daily_revenue,SUM(m.views) daily_views
          FROM star_drama_live_item d JOIN account_login_binding b ON b.account_id=d.account_id AND b.enabled=1
          LEFT JOIN material_day_details m ON m.material_id=d.item_id AND m.stat_date=%s
          WHERE d.published_at>=DATE_SUB(%s,INTERVAL 29 DAY) AND d.published_at<DATE_ADD(%s,INTERVAL 1 DAY)''', (today,today,today))[0]
        report['checks'] = {}
        report['checks']['snapshot_daily_mismatch'] = query(db, '''SELECT COUNT(*) n
          FROM star_drama_live_item d JOIN star_drama_live_run r ON r.run_id=d.run_id AND r.mode='hourly'
          LEFT JOIN material_day_details m ON m.material_id=d.item_id AND m.stat_date=r.published_through
          LEFT JOIN account_day_details a ON a.material_id=m.material_id AND a.stat_date=m.stat_date
          WHERE r.published_through=%s AND (m.material_id IS NULL OR a.material_id IS NULL
            OR d.account_id<>m.account_id OR d.task_id<>m.task_id OR m.account_id<>a.account_id
            OR m.task_id<>a.task_id OR NOT(d.cumulative_revenue<=>m.cumulative_revenue)
            OR NOT(d.cumulative_views<=>m.cumulative_views) OR NOT(m.revenue<=>a.revenue)
            OR NOT(m.views<=>a.views) OR NOT(m.cumulative_revenue<=>a.cumulative_revenue)
            OR NOT(m.cumulative_views<=>a.cumulative_views) OR m.date<>a.date
            OR ABS(TIMESTAMPDIFF(MICROSECOND,m.date,d.collected_at))>1000)''', (today,))[0]['n']
        baseline = query(db, '''SELECT m.*, (SELECT p.cumulative_revenue FROM material_day_details p
            WHERE p.material_id=m.material_id AND p.stat_date<m.stat_date AND p.cumulative_revenue IS NOT NULL
            ORDER BY p.stat_date DESC LIMIT 1) prev_revenue,
            (SELECT p.cumulative_views FROM material_day_details p WHERE p.material_id=m.material_id
            AND p.stat_date<m.stat_date AND p.cumulative_views IS NOT NULL ORDER BY p.stat_date DESC LIMIT 1) prev_views
          FROM material_day_details m JOIN star_drama_live_item d ON d.item_id=m.material_id AND d.account_id=m.account_id
          WHERE m.stat_date=%s''', (today,))
        report['checks']['baseline_mismatch'] = sum(
            row[key] != (row['cumulative_'+key] - (row['prev_'+key] or 0) if row['cumulative_'+key] is not None else None)
            for row in baseline for key in ('revenue','views'))
        rollups = query(db, '''SELECT d.account_id,SUM(d.cumulative_revenue) revenue,SUM(d.cumulative_views) views
          FROM material_day_details d JOIN (
            SELECT m.material_id,MAX(m.stat_date) stat_date FROM material_day_details m
            JOIN account_login_binding b ON b.account_id=m.account_id AND b.enabled=1 GROUP BY m.material_id
          ) latest ON latest.material_id=d.material_id AND latest.stat_date=d.stat_date GROUP BY d.account_id''')
        account_values = {row['account_id']:row for row in query(db, 'SELECT account_id,total_revenue,total_views FROM account_info')}
        report['checks']['account_total_mismatch'] = sum(
            row['revenue'] != account_values[row['account_id']]['total_revenue'] or
            row['views'] != account_values[row['account_id']]['total_views'] for row in rollups)
        report['dramas'] = query(db, '''SELECT COALESCE(d.drama_name,'剧名待补') drama,
            COUNT(DISTINCT d.account_id) accounts,COUNT(*) videos,SUM(d.cumulative_revenue) revenue,
            SUM(d.cumulative_views) views FROM star_drama_live_item d
            JOIN account_login_binding b ON b.account_id=d.account_id AND b.enabled=1
            WHERE d.published_at>=DATE_SUB(%s,INTERVAL 29 DAY) AND d.published_at<DATE_ADD(%s,INTERVAL 1 DAY)
            GROUP BY d.drama_name ORDER BY revenue DESC LIMIT 10''', (today,today))
        # This is the same cache-clear action as the dashboard's refresh button.
        root = 'http://127.0.0.1:3000'
        requests.post(root+'/api/star',headers={'Origin':root},timeout=20).raise_for_status()
        from datetime import timedelta
        payload = requests.get(root+'/api/star',params={'section':'dramas','start':str(today-timedelta(days=29)),
            'end':str(today)},timeout=30).json()
        assert payload.get('ok'), 'Drama API failed'
        report['api_metrics'] = payload['metrics']
        report['api_collection'] = payload['collection']
        report['checks']['drama_api_revenue_mismatch'] = int(Decimal(str(payload['metrics']['revenue'])) != report['totals']['cumulative_revenue'])
        report['checks']['drama_api_views_mismatch'] = int(payload['metrics']['plays'] != report['totals']['cumulative_views'])
        best = report['dramas'][0]['drama']
        detail = requests.get(root+'/api/star',params={'section':'drama-accounts','dramaId':best,
            'start':str(today-timedelta(days=29)),'end':str(today)},timeout=30).json()
        assert detail.get('ok'), 'Drama account API failed'
        expected = query(db, '''SELECT d.account_id,COUNT(DISTINCT d.task_id) tasks,
            SUM(d.cumulative_revenue) revenue,SUM(d.cumulative_views) views
          FROM star_drama_live_item d JOIN account_login_binding b ON b.account_id=d.account_id AND b.enabled=1
          WHERE d.drama_name=%s AND d.published_at>=DATE_SUB(%s,INTERVAL 29 DAY)
            AND d.published_at<DATE_ADD(%s,INTERVAL 1 DAY) GROUP BY d.account_id''', (best,today,today))
        expected = {row['account_id']:(row['tasks'],row['revenue'],row['views']) for row in expected}
        actual = {row['id']:(row['taskCount'],Decimal(str(row['revenue'])) if row['revenue'] is not None else None,row['plays'])
                  for row in detail['accounts']}
        report['checks']['drama_account_api_mismatch'] = int(expected != actual)
        report['expanded_drama'] = {'name':best,'accounts':detail['accounts']}
        report['checks']['success_snapshot_not_refreshed'] = sum(
            row['videos'] != row['refreshed_this_run'] for row in report['snapshot_freshness']
            if any(a['account_id']==row['account_id'] and a['run_id']==latest_run and a['status']=='complete' for a in report['accounts']))
        path = ROOT / '.tools' / ('star-collection-'+str(today)+'.json')
        path.write_text(json.dumps(report,ensure_ascii=False,default=str,indent=2),encoding='utf-8')
        print(json.dumps({'accounts':len(report['accounts']), 'statuses':{key:sum(a['status']==key for a in report['accounts']) for key in ('complete','failed','running')},
                          'totals':report['totals'],'checks':report['checks'],'api_collection':report['api_collection']},default=str),flush=True)
        assert not any(report['checks'].values()), 'Collection reconciliation failed'
    finally:
        db.close()


if __name__ == '__main__':
    main()
