"""Migrate and publish the existing drama snapshot alongside the business daily tables."""
from collect_star_drama_live import ROOT, drama_name, naive
from datetime import timedelta


def migrate(db, query):
    for statement in (ROOT / 'sql/drama-task-map-schema.sql').read_text(encoding='utf-8').split(';'):
        if statement.strip():
            query(db, statement)
    for statement in (ROOT / 'sql/star-drama-live.sql').read_text(encoding='utf-8').split(';'):
        if statement.strip():
            query(db, statement)
    additions = {
        'star_drama_live_item': {'title': 'TEXT NULL'},
        'star_drama_live_run': {'mode': "VARCHAR(20) NOT NULL DEFAULT 'legacy'"},
        'star_drama_live_account_run': {
            'queried_tasks': 'INT NOT NULL DEFAULT 0',
            'elapsed_ms': 'BIGINT NOT NULL DEFAULT 0',
        },
    }
    for table, columns in additions.items():
        existing = {row['Field'] for row in query(db, f'SHOW COLUMNS FROM {table}')}
        for name, definition in columns.items():
            if name not in existing:
                query(db, f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
    db.commit()


def save_drama_snapshot(cursor, run_id, account_id, items, anchor):
    rows = [(account_id, key, row['task_id'], drama_name(row['task_name']), row['task_name'] or '',
             row['title'], row['published_at'], row['current'][0], row['current'][1], run_id, naive(anchor))
            for key, row in items.items() if row['task_id']]
    for offset in range(0, len(rows), 250):
        cursor.executemany('''INSERT INTO star_drama_live_item
            (account_id,item_id,task_id,drama_name,task_name,title,published_at,
             cumulative_revenue,cumulative_views,run_id,collected_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE task_id=VALUES(task_id),drama_name=VALUES(drama_name),
              task_name=VALUES(task_name),title=VALUES(title),published_at=VALUES(published_at),
              cumulative_revenue=VALUES(cumulative_revenue),cumulative_views=VALUES(cumulative_views),
              run_id=VALUES(run_id),collected_at=VALUES(collected_at)''', rows[offset:offset+250])


def cached_tasks(db, query, account_id):
    rows = query(db, 'SELECT task_id,task_name FROM star_drama_live_item WHERE account_id=%s', (account_id,))
    return {row['task_id']: (row['task_name'], drama_name(row['task_name'])) for row in rows}


def discovery_start(db, query, account_id, start, force=False):
    """Use the already verified 30-day inventory, with a one-day overlap for new work.

    Only a successful unified run proves inventory coverage. Failed/legacy runs
    cannot enable the shortcut. All cached recent works still get fresh metrics.
    """
    if force:
        return start
    prior = query(db, '''SELECT r.published_from FROM star_drama_live_account_run ar
        JOIN star_drama_live_run r USING(run_id) WHERE ar.account_id=%s
        AND ar.status='complete' AND r.mode='hourly' ORDER BY r.started_at DESC LIMIT 1''', (account_id,))
    if not prior or prior[0]['published_from'] > start.date():
        return start
    rows = query(db, 'SELECT MAX(published_at) last_published FROM star_drama_live_item WHERE account_id=%s', (account_id,))
    last = rows[0]['last_published'] if rows else None
    if last is None:
        return start
    return max(start, last.replace(tzinfo=start.tzinfo) - timedelta(days=1))
