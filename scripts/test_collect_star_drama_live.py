"""Pure parser tests; no database, browser or network access."""
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from collect_star_drama_live import (CST, CollectionError, collect_orders, drama_name,
                                     next_collection_slot, order_item, recent_works,
                                     save_account, task_cards)


class DramaLiveTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 10, 19, tzinfo=CST)
        self.end = self.start + timedelta(days=30)
        self.task = '7690627435070524706'
        self.item = '7701673562171591977'

    def order(self, task=None, published=None, reward=123456):
        return {'item': {'item_id': self.item, 'reward_amount': reward},
                'star_task_item_info': {'task_id': task or self.task,
                                        'publish_time': published or int(self.start.timestamp())}}

    def test_drama_name_requires_one_unambiguous_bracketed_name(self):
        self.assertEqual(drama_name('【首发】《金刀旧梦》第二集《金刀旧梦》'), '金刀旧梦')
        self.assertIsNone(drama_name('《金刀旧梦》《另一部剧》'))
        self.assertIsNone(drama_name('品牌合作，无剧名'))

    def test_collection_runs_at_three_shanghai_time_slots(self):
        first = datetime(2026, 11, 20, 8, 30, tzinfo=CST)
        self.assertEqual(next_collection_slot(first),
                         (datetime(2026, 11, 20, 9, 0, tzinfo=CST), '09:00'))
        afternoon = datetime(2026, 11, 20, 9, 0, tzinfo=CST)
        self.assertEqual(next_collection_slot(afternoon),
                         (datetime(2026, 11, 20, 15, 0, tzinfo=CST), '15:00'))
        evening = datetime(2026, 11, 20, 20, 59, tzinfo=CST)
        self.assertEqual(next_collection_slot(evening),
                         (datetime(2026, 11, 20, 21, 0, tzinfo=CST), '21:00'))
        after_final = datetime(2026, 11, 20, 21, 1, tzinfo=CST)
        self.assertEqual(next_collection_slot(after_final),
                         (datetime(2026, 11, 21, 9, 0, tzinfo=CST), '09:00'))

    def test_order_keeps_exact_ids_and_source_units(self):
        row = order_item(self.order(), self.task, '《金刀旧梦》', '金刀旧梦', self.start, self.end)
        self.assertEqual(row['item_id'], self.item)
        self.assertEqual(row['revenue'], Decimal('123.456'))
        self.assertEqual(row['published_at'], self.start.replace(tzinfo=None))

    def test_publication_window_and_task_identity(self):
        self.assertIsNone(order_item(self.order(published=int(self.end.timestamp())),
                                      self.task, '', None, self.start, self.end))
        with self.assertRaises(CollectionError):
            order_item(self.order(task='123'), self.task, '', None, self.start, self.end)

    def test_work_publication_fills_missing_order_time(self):
        row = self.order()
        row['star_task_item_info'].pop('publish_time')
        parsed = order_item(row, self.task, '', None, self.start, self.end,
                            {self.item: self.start + timedelta(hours=2)})
        self.assertEqual(parsed['published_at'], (self.start + timedelta(hours=2)).replace(tzinfo=None))

    def test_recent_work_list_excludes_older_videos(self):
        rows = [{'aweme_id': self.item, 'create_time': int(self.start.timestamp())},
                {'aweme_id': '2', 'create_time': int((self.start - timedelta(days=1)).timestamp())}]
        client = SimpleNamespace(get=lambda *_: {'aweme_list': rows, 'has_more': False})
        self.assertEqual(list(recent_works(client, self.start, self.end, 2)), [self.item])

    def test_transient_empty_task_page_is_retried(self):
        responses = iter([{'status_code': 0, 'mission_cards': None, 'has_more': False},
                          {'status_code': 0, 'mission_cards': [{'id_str': self.task, 'name': '《金刀旧梦》'}],
                           'has_more': False}])
        client = SimpleNamespace(get=lambda *_: next(responses))
        self.assertEqual(task_cards(client, 2)[self.task][1], '金刀旧梦')

    def test_hourly_tasks_exclude_only_known_old_start_times(self):
        old = int((self.start - timedelta(days=31)).timestamp())
        recent = int((self.start + timedelta(days=1)).timestamp())
        cards = [{'id_str': '1', 'name': '《旧剧》', 'start_time': old},
                 {'id_str': '2', 'name': '《新剧》', 'start_time': recent},
                 {'id_str': '3', 'name': '《时间未知》'}]
        client = SimpleNamespace(get=lambda *_: {'mission_cards': cards, 'has_more': False})
        self.assertEqual(set(task_cards(client, 2, self.start)), {'2', '3'})
        self.assertEqual(set(task_cards(client, 2)), {'1', '2', '3'})

    def test_hourly_cleanup_preserves_full_only_tasks(self):
        db = MagicMock()
        cursor = db.cursor.return_value.__enter__.return_value
        save_account(db, 'run', 'account', {}, self.start, ['recent-task'], False)
        statements = [call.args for call in cursor.execute.call_args_list]
        self.assertEqual(len(statements), 2)
        self.assertIn('published_at<%s', statements[0][0])
        self.assertIn('task_id IN (%s)', statements[1][0])
        self.assertEqual(statements[1][1], ('account', 'recent-task', 'run'))
        self.assertEqual(db.commit.call_count, 1)

    def test_full_cleanup_replaces_entire_account_snapshot(self):
        db = MagicMock()
        cursor = db.cursor.return_value.__enter__.return_value
        save_account(db, 'run', 'account', {}, self.start, ['recent-task'], True)
        statements = [call.args for call in cursor.execute.call_args_list]
        self.assertEqual(len(statements), 2)
        self.assertIn('run_id<>%s', statements[1][0])
        self.assertNotIn('task_id IN', statements[1][0])

    def test_same_item_under_two_tasks_fails_account(self):
        other = '111222333444555666'
        calls = iter([{'orders': [self.order()], 'pagination': {'has_more': False}},
                      {'orders': [self.order(task=other)], 'pagination': {'has_more': False}}])
        client = SimpleNamespace(get=lambda *_: next(calls), requests=0)
        with self.assertRaisesRegex(CollectionError, 'item_multiple_tasks'):
            collect_orders(client, {self.task: ('《金刀旧梦》', '金刀旧梦'),
                                    other: ('《另一部剧》', '另一部剧')},
                           self.start, self.end, 2)


if __name__ == '__main__':
    unittest.main()
