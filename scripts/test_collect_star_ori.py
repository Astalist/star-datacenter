"""Collector regressions with scripted HTTP responses and in-memory SQL writes.

Run: python -m unittest discover -s scripts -p test_collect_star_ori.py -v
No network, credentials, browser profiles or real database are accessed.
"""
import contextlib
import io
import json
import unittest
from collections import Counter
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from collect_star_ori import Collector, LimitReached, PATHS, parser


ACCOUNT = '73766422648'
ITEM = '7701673562171591977'
TASK = '7690627435070524706'
CREDENTIAL = {'aweme_id': ACCOUNT, 'cookie_content': 'test_session=fixture'}


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.output = contextlib.redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__, None, None, None)
        args = parser().parse_args(['--interval', '0'])
        self.session = Mock(headers={}, cookies=Mock())
        self.db = MagicMock()
        self.collector = Collector(args, self.db, SimpleNamespace(Session=lambda: self.session))
        self.collector.report_auth_failure = Mock()
        self.responses, self.records, self.finishes = [], {}, []

        def sql(query, params=()):
            if 'INSERT INTO ori_star_raw_response' in query:
                self.responses.append(params)
                return len(self.responses)
            if 'INSERT INTO ori_star_raw_record' in query:
                self.records[params[7]] = params
            elif 'UPDATE ori_star_collect_run' in query:
                self.finishes.append(params)
            else:
                raise AssertionError('Unexpected SQL')
            return 0

        self.collector.sql = sql
        cursor = self.db.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = lambda: [
            {'api_code': code, 'n': count}
            for code, count in Counter(row[2] for row in self.records.values()).items()
        ]

    def reply(self, *bodies):
        self.session.get.side_effect = [SimpleNamespace(
            status_code=200, content=json.dumps(body).encode('utf-8')) for body in bodies]

    def profile(self):
        return {'status_code': 0, 'user_profile': {'unique_id': ACCOUNT, 'uid': 'different-internal-uid'}}

    def calls(self):
        endpoints = {path: code for code, path in PATHS.items()}
        return [next(code for path, code in endpoints.items() if call.args[0].endswith(path))
                for call in self.session.get.call_args_list]

    def assert_finished(self, exit_code, status):
        self.assertEqual(self.collector.finish(), exit_code)
        self.assertEqual(self.finishes[-1][1], status)
        self.assertNotIn('Cookie', self.session.headers)
        self.assertEqual(self.session.cookies.clear.call_count, 2)

    def test_empty_works_discovers_recent_order_on_old_task(self):
        published = int((self.collector.start + timedelta(hours=12)).timestamp())
        old_date = int((self.collector.start - timedelta(days=90)).timestamp())
        order = {'star_task_item_info': {'item_id': ITEM, 'task_id': TASK, 'publish_time': published},
                 'order': {'id': '100', 'reward': 1234}}
        self.reply(self.profile(), {'status_code': 0, 'aweme_list': [], 'has_more': False},
                   {'status_code': 0, 'mission_cards': [{'id_str': TASK, 'start_time': old_date}], 'has_more': False},
                   {'status_code': 0, 'orders': [order,
                       {'star_task_item_info': {'item_id': '999', 'publish_time': old_date}}],
                    'pagination': {'has_more': False}},
                   {'status_code': 0, 'items': [{'id': ITEM, 'metrics': {'play_count': 20}}]})
        self.collector.collect_account(CREDENTIAL)
        self.assertEqual(self.calls(), ['account', 'works', 'tasks', 'orders', 'metrics'])
        self.assertEqual(self.session.get.call_args.kwargs['params']['ids'], ITEM)
        self.assertEqual({row[2] for row in self.records.values()}, {'account', 'tasks', 'orders', 'metrics'})
        saved_order = next(row for row in self.records.values() if row[2] == 'orders')
        self.assertEqual(json.loads(saved_order[10]), order)
        self.assertEqual(saved_order[4:7], (TASK, ITEM, '100'))
        self.assertEqual(self.collector.counts['accounts_completed'], 1)
        self.assert_finished(0, 'complete')

    def test_wrong_identity_retains_response_but_blocks_attribution(self):
        self.reply({'status_code': 0, 'user_profile': {'unique_id': '999'}})
        self.collector.collect_account(CREDENTIAL)
        self.assertEqual(self.calls(), ['account'])
        self.assertEqual(len(self.responses), 1)
        self.assertEqual(self.records, {})
        self.assertEqual(self.collector.issues[0]['code'], 'account_identity_mismatch')
        self.assertEqual(self.collector.counts['accounts_failed'], 1)
        self.assert_finished(2, 'failed')

    def test_missing_identity_does_not_fall_back_to_internal_uid(self):
        self.reply({'status_code': 0, 'user_profile': {'uid': ACCOUNT}})
        self.collector.collect_account(CREDENTIAL)
        self.assertEqual(self.calls(), ['account'])
        self.assertEqual(self.records, {})
        self.assertEqual(self.collector.issues[0]['code'], 'account_identity_missing')
        self.assert_finished(2, 'failed')

    def test_expired_login_is_failed_without_retry_or_zero_records_success(self):
        body = {'status_code': 8, 'status_msg': '用户未登录'}
        self.reply(body)
        self.collector.collect_account(CREDENTIAL)
        self.collector.report_auth_failure.assert_called_once_with(ACCOUNT)
        self.assertEqual(self.calls(), ['account'])
        self.assertEqual(self.records, {})
        self.assertEqual(json.loads(self.responses[0][14]), body)
        self.assertFalse(self.responses[0][11])
        self.assertEqual(self.responses[0][10], '8')
        self.assertEqual(self.responses[0][15], 'login_required')
        self.assertEqual(self.collector.issues[0]['code'], 'account:login_required')
        self.assert_finished(2, 'failed')

    def test_task_cap_stays_partial_with_empty_works(self):
        self.collector.args.max_tasks = 1
        self.reply(self.profile(), {'status_code': 0, 'aweme_list': [], 'has_more': False},
                   {'status_code': 0, 'mission_cards': [{'id_str': TASK}, {'id_str': '222'}], 'has_more': False},
                   {'status_code': 0, 'orders': [], 'pagination': {'has_more': False}})
        self.collector.collect_account(CREDENTIAL)
        self.assertEqual(self.calls(), ['account', 'works', 'tasks', 'orders'])
        self.assertEqual(self.collector.issues[0]['code'], 'task_limit')
        self.assert_finished(2, 'partial')

    def test_failed_work_endpoint_is_not_treated_as_empty_success(self):
        self.reply(self.profile(), {'status_code': 8})
        self.collector.collect_account(CREDENTIAL)
        self.assertEqual(self.calls(), ['account', 'works'])
        self.assertEqual(self.collector.counts['accounts_completed'], 0)
        self.assert_finished(2, 'failed')

    def test_request_cap_stays_partial_and_clears_credential(self):
        self.collector.args.max_requests = 2
        self.reply(self.profile(), {'status_code': 0, 'aweme_list': [], 'has_more': False})
        with self.assertRaises(LimitReached) as limited:
            self.collector.collect_account(CREDENTIAL)
        self.collector.issue(str(limited.exception))  # Same handler as main().
        self.assertEqual(self.calls(), ['account', 'works'])
        self.assert_finished(2, 'partial')


if __name__ == '__main__':
    unittest.main()
