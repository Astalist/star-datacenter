import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from collect_star_drama_live import CST
from upload_audit_collect import (
    account_day_plan, audit_days, default_audit_day, direct_day_uploads,
    direct_review_statuses,
)


class UploadAuditAccountDayTest(unittest.TestCase):
    def test_every_online_account_gets_one_daily_row(self):
        accounts = [
            {'account_id': 'online-a'},
            {'account_id': 'online-b'},
        ]

        plan = account_day_plan(accounts)

        self.assertEqual([row[0] for row in plan], ['online-a', 'online-b'])
        self.assertEqual(plan[0][1]['account_id'], 'online-a')

    def test_direct_work_list_selects_only_the_audit_day(self):
        start = datetime(2026, 11, 20, tzinfo=CST)
        item = '7700000000000000001'
        client = SimpleNamespace(get=lambda *_: {
            'aweme_list': [
                {'aweme_id': item, 'create_time': int(start.timestamp()), 'desc': '当天作品'},
                {'aweme_id': '7700000000000000002',
                 'create_time': int((start - timedelta(seconds=1)).timestamp())},
            ],
            'has_more': False,
        })

        uploads = direct_day_uploads(client, start, start + timedelta(days=1), 2)

        self.assertEqual(list(uploads), [item])
        self.assertEqual(uploads[item]['title'], '当天作品')

    def test_direct_review_statuses_uses_requested_creator_items(self):
        uploads = {
            '7700000000000000001': {},
            '7700000000000000002': {},
        }
        client = SimpleNamespace(get=lambda *_: {
            'items': [
                {'id': '7700000000000000001', 'review': {'status': 2}},
                {'id': 'unrelated', 'review': {'status': 2}},
            ],
        })

        statuses = direct_review_statuses(client, uploads)

        self.assertEqual(set(statuses), {'7700000000000000001'})

    def test_audit_days_includes_both_backfill_boundaries(self):
        self.assertEqual(audit_days(None, '2026-11-19', '2026-11-21'),
                         ['2026-11-19', '2026-11-20', '2026-11-21'])

    def test_default_audit_day_is_previous_shanghai_calendar_day(self):
        now = datetime(2026, 11, 21, 0, 15, tzinfo=CST)

        self.assertEqual(default_audit_day(now), '2026-11-20')


if __name__ == '__main__':
    unittest.main()
