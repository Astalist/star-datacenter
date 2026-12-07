"""Load final audit aggregates once; scans/status changes do not invalidate them."""
from __future__ import annotations
import json

from collect_star_hourly import ROOT, load_env, db_connect, query


def main():
    load_env(ROOT / '.env.local')
    db = db_connect()
    try:
        for statement in (ROOT / 'sql/upload-audit-rate.sql').read_text(encoding='utf-8').split(';'):
            if statement.strip():
                query(db, statement)
        db.commit()
        rows = query(db, '''SELECT stat_date,account_id,uploaded_count,normal_count,reviewing_count,
            rejected_count,reduced_count,private_count,deleted_count,pending_count,pass_rate,checked_at,
            finalized_at,is_final,error_code FROM account_upload_audit_day
            WHERE is_final=1 AND error_code IS NULL ORDER BY stat_date,account_id''')
        payload = [{key: str(value) if key in ('stat_date','checked_at','finalized_at') else value
                    for key, value in row.items()} for row in rows]
        (ROOT / '.tools/upload-audit-runtime.json').write_text(
            json.dumps(payload, ensure_ascii=False, default=str), encoding='utf-8')
        print(json.dumps({'status': 'complete', 'rows': len(payload)}), flush=True)
    finally:
        db.close()


if __name__ == '__main__':
    main()
