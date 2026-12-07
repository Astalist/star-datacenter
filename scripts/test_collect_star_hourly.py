import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from collect_star_hourly import (CST, CollectionError, daily_values, recent_videos,
                                 collect_video_orders, collect_all_task_orders,
                                 include_cached_recent_videos, drop_stored_ownership_conflicts,
                                 video_metrics)
from star_collection_storage import discovery_start


class HourlyTests(unittest.TestCase):
    def test_repeat_uses_yesterday_not_previous_hour(self):
        history = [dict(stat_date=date(2026, 11, 16), cumulative_revenue=Decimal('100'), cumulative_views=200),
                   dict(stat_date=date(2026, 11, 17), cumulative_revenue=Decimal('110'), cumulative_views=230)]
        current, daily, adjustment = daily_values([Decimal('115'), 250], history, date(2026, 11, 17))
        self.assertEqual(daily, [Decimal('15'), 50])
        self.assertEqual(adjustment, [Decimal('5'), 20])
        self.assertEqual(daily_values(current, history + [dict(stat_date=date(2026, 11, 17),
                         cumulative_revenue=current[0], cumulative_views=current[1])], date(2026, 11, 17))[2], [0, 0])

    def test_null_preserves_same_day_value_and_corrections_can_be_negative(self):
        history = [dict(stat_date=date(2026, 11, 16), cumulative_revenue=Decimal('100'), cumulative_views=200),
                   dict(stat_date=date(2026, 11, 17), cumulative_revenue=Decimal('110'), cumulative_views=230)]
        self.assertEqual(daily_values([None, 190], history, date(2026, 11, 17)),
                         ([Decimal('110'), 190], [Decimal('10'), -10], [Decimal('0'), -40]))

    def test_zero_after_positive_revenue_reuses_last_positive_cumulative(self):
        history = [dict(stat_date=date(2026, 12, 3), cumulative_revenue=Decimal('192.980'), cumulative_views=200)]
        current, daily, adjustment = daily_values(
            [Decimal('0'), 200], history, date(2026, 12, 7))
        self.assertEqual(current, [Decimal('192.980'), 200])
        self.assertEqual(daily, [Decimal('0.000'), 0])
        self.assertEqual(adjustment, [Decimal('0.000'), 0])

    def test_positive_cumulative_can_be_corrected_down_by_a_valid_amount(self):
        history = [dict(stat_date=date(2026, 12, 3), cumulative_revenue=Decimal('192.980'), cumulative_views=200)]
        current, daily, adjustment = daily_values(
            [Decimal('190.000'), 200], history, date(2026, 12, 7))
        self.assertEqual(current, [Decimal('190.000'), 200])
        self.assertEqual(daily, [Decimal('-2.980'), 0])
        self.assertEqual(adjustment, [Decimal('-2.980'), 0])

    def test_first_seen_and_missing_metrics(self):
        self.assertEqual(daily_values([None, 25], [], date(2026, 11, 17)), ([None, 25], [None, 25], [None, 25]))

    def test_full_history_keeps_missing_metric_items_for_partial_publish(self):
        videos = {'1': {'views': None}, '2': {'views': None}}
        client = SimpleNamespace(get=Mock(return_value={'items': [
            {'id': '1', 'user_id': 'account-user', 'metrics': {'view_count': 42}},
        ]}))
        missing = video_metrics(client, videos, 'account-user', allow_missing=True)
        self.assertEqual(missing, {'2'})
        self.assertEqual(videos['1']['views'], 42)
        self.assertIsNone(videos['2']['views'])

    def test_regular_collection_keeps_missing_metric_items_for_partial_publish(self):
        videos = {'1': {'views': None}, '2': {'views': None}}
        client = SimpleNamespace(get=Mock(return_value={'items': [
            {'id': '1', 'user_id': 'account-user', 'metrics': {'view_count': 42}},
        ]}))
        missing = video_metrics(client, videos, 'account-user', allow_missing=True)
        self.assertEqual(missing, {'2'})
        self.assertEqual(videos['1']['views'], 42)
        self.assertIsNone(videos['2']['views'])

    def test_missing_views_reuse_the_last_saved_cumulative_value(self):
        history = [dict(stat_date=date(2026, 12, 2), cumulative_revenue=Decimal('8'), cumulative_views=200)]
        current, daily, adjustment = daily_values([Decimal('10'), None], history, date(2026, 12, 3))
        self.assertEqual(current, [Decimal('10'), 200])
        self.assertEqual(daily, [Decimal('2'), 0])
        self.assertEqual(adjustment, [Decimal('2'), 0])

    def test_older_material_delta_is_booked_on_full_pull_day(self):
        day = date(2026, 11, 30)
        history = [dict(stat_date=date(2026, 10, 1), cumulative_revenue=Decimal('100'), cumulative_views=200)]
        self.assertEqual(daily_values([Decimal('117'), 240], history, day)[1], [Decimal('17'), 40])
        self.assertEqual(daily_values([Decimal('23'), 45], [], day)[1], [Decimal('23'), 45])

    def test_weekly_full_reads_all_task_order_pages_not_only_recent_items(self):
        old = datetime(2025, 2, 3, tzinfo=CST)
        recent = datetime(2026, 11, 24, tzinfo=CST)
        def order(item, published, reward):
            return dict(item=dict(item_id=item, reward_amount=reward, title='clip'),
                        star_task_item_info=dict(task_id='1', publish_time=int(published.timestamp())))
        client = SimpleNamespace(get=Mock(side_effect=[
            dict(orders=[order('11', old, 12000)], pagination=dict(has_more=True)),
            dict(orders=[order('12', recent, 4500)], pagination=dict(has_more=False)),
        ]))
        end = datetime(2026, 11, 25, tzinfo=CST)
        items, queried, skipped = collect_all_task_orders(
            client, {'1': ('《旧剧》', '旧剧')}, end, 3, 'acct', {}, set())
        self.assertEqual(set(items), {'11', '12'})
        self.assertEqual(items['11']['revenue'], Decimal('12'))
        self.assertEqual(items['11']['published_at'], old.replace(tzinfo=None))
        self.assertEqual((queried, skipped), (1, 0))

    def test_weekly_full_excludes_known_ownership_conflicts_and_requires_dates(self):
        end = datetime(2026, 11, 25, tzinfo=CST)
        conflict = dict(item=dict(item_id='11', reward_amount=12000),
                         star_task_item_info=dict(task_id='1'))
        client = SimpleNamespace(get=Mock(return_value=dict(orders=[conflict], pagination=dict(has_more=False))))
        items, queried, skipped = collect_all_task_orders(
            client, {'1': ('task', None)}, end, 3, 'acct', {}, {'11'})
        self.assertEqual((items, queried, skipped), ({}, 1, 1))

        missing_date = dict(item=dict(item_id='12', reward_amount=12000),
                            star_task_item_info=dict(task_id='1'))
        client.get = Mock(return_value=dict(orders=[missing_date], pagination=dict(has_more=False)))
        with self.assertRaisesRegex(CollectionError, 'order_publish_time_missing'):
            collect_all_task_orders(client, {'1': ('task', None)}, end, 3, 'acct', {}, set())

    def test_weekly_full_drops_conflicts_with_existing_database_ownership(self):
        videos = {
            '11': {'task_id': '1'},
            '12': {'task_id': '2'},
        }
        with patch('collect_star_hourly.query', return_value=[
            {'material_id': '11', 'account_id': 'other-account', 'task_id': '1'},
            {'material_id': '12', 'account_id': 'acct', 'task_id': 'old-task'},
        ]):
            dropped = drop_stored_ownership_conflicts(None, 'acct', videos)
        self.assertEqual(dropped, 2)
        self.assertEqual(videos, {})

    def test_pinned_old_video_does_not_end_pagination(self):
        start = datetime(2026, 10, 19, tzinfo=CST)
        def work(item, published):
            return dict(aweme_id=item, author_user_id='7', create_time=int(published.timestamp()))
        client = SimpleNamespace(get=Mock(side_effect=[
            dict(aweme_list=[work('1', start-timedelta(days=90)), work('2', start)], has_more=True, max_cursor=123),
            dict(aweme_list=[work('3', start+timedelta(days=1))], has_more=False)]))
        self.assertEqual(set(recent_videos(client, start, start+timedelta(days=30), 10, '7')), {'2', '3'})

    def test_exact_string_uid_wins_over_upstream_rounded_numeric_uid(self):
        start = datetime(2026, 10, 19, tzinfo=CST)
        work = dict(aweme_id='7709046267174800659', author_user_id=7517567170919171000,
                    author={'uid': '7517567170919171132'}, create_time=int(start.timestamp()))
        client = SimpleNamespace(get=Mock(return_value=dict(aweme_list=[work], has_more=False)))
        self.assertEqual(len(recent_videos(client, start, start+timedelta(days=30), 1, '7517567170919171132')), 1)
        with self.assertRaisesRegex(CollectionError, 'work_identity_mismatch'):
            recent_videos(client, start, start+timedelta(days=30), 1, '9999999999999999999')

    def test_cached_discovery_does_not_reuse_old_metrics(self):
        start = datetime(2026, 10, 19, tzinfo=CST)
        videos = {'11': {'title': 'fresh'}}
        cache = [dict(item_id='11', published_at=start, task_name='task', title='old'),
                 dict(item_id='12', published_at=start, task_name='task', title='cached')]
        with patch('collect_star_hourly.query', return_value=cache):
            self.assertEqual(include_cached_recent_videos(None, 'a', videos, start, start+timedelta(days=30)), 1)
        self.assertEqual(videos['11']['title'], 'fresh')
        self.assertTrue(videos['12']['star'])
        self.assertIsNone(videos['12']['revenue'])
        self.assertIsNone(videos['12']['views'])

    def test_false_star_flag_is_not_a_required_star_order(self):
        start = datetime(2026, 10, 19, tzinfo=CST)
        work = dict(aweme_id='1', author={'uid':'7'}, create_time=int(start.timestamp()),
                    star_atlas_info={'log_extra':'{"is_star":false}'})
        client = SimpleNamespace(get=Mock(return_value=dict(aweme_list=[work], has_more=False)))
        self.assertFalse(recent_videos(client,start,start+timedelta(days=30),1,'7')['1']['star'])

    def test_old_task_with_recent_video_is_checked_by_exact_item(self):
        start = datetime(2026, 10, 19, tzinfo=CST)
        videos = {'11': dict(item_id='11', published_at=start.replace(tzinfo=None),
                            title='', anchor_name='旧剧', star=True, task_id=None, revenue=None)}
        client = SimpleNamespace(get=Mock(return_value=dict(orders=[
            dict(item=dict(item_id='11', reward_amount=1234), star_task_item_info=dict(task_id='1'))],
            pagination=dict(has_more=False))), requests=0)
        count = collect_video_orders(client, {'1': ('《旧剧》', '旧剧'), '2': ('《无关》', '无关')},
                                     videos, {}, start, start+timedelta(days=30), SimpleNamespace(page_limit=2), 'a')
        self.assertEqual(count, 1)
        self.assertEqual(videos['11']['revenue'], Decimal('1.234'))

    def test_unmatched_star_work_is_not_silently_saved(self):
        start = datetime(2026, 10, 19, tzinfo=CST)
        videos = {'11': dict(item_id='11', published_at=start.replace(tzinfo=None),
                            anchor_name='', star=True, task_id=None, revenue=None)}
        client = SimpleNamespace(get=Mock(return_value=dict(orders=[], pagination=dict(has_more=False))), requests=0)
        with self.assertRaisesRegex(CollectionError, 'star_orders_missing'):
            collect_video_orders(client, {'1': ('old', None)}, videos, {}, start,
                                 start+timedelta(days=30), SimpleNamespace(page_limit=2), 'a')

    def test_parallel_orders_keep_exact_mapping(self):
        start = datetime(2026, 10, 19, tzinfo=CST)
        videos = {str(n): dict(item_id=str(n), published_at=start.replace(tzinfo=None),
                              anchor_name='', star=True, task_id=None, revenue=None) for n in (11,12)}
        class Worker:
            def __init__(self, *args, **kwargs): pass
            def get(self, kind, params):
                tid = params['challenge_id']
                return dict(orders=[dict(item=dict(item_id=str(int(tid)+10), reward_amount=int(tid)*1000),
                    star_task_item_info=dict(task_id=tid))],pagination=dict(has_more=False))
            def close(self): pass
        client = SimpleNamespace(cookies={},pacer=None)
        with patch('collect_star_hourly.Client', Worker):
            queried = collect_video_orders(client, {'1':('one',None),'2':('two',None)}, videos,
                {'11':'1','12':'2'}, start,start+timedelta(days=30), SimpleNamespace(page_limit=2,task_workers=2),'a')
        self.assertEqual(queried,2)
        self.assertEqual(videos['11']['revenue'],Decimal('1'))
        self.assertEqual(videos['12']['task_id'],'2')

    def test_incremental_discovery_requires_prior_successful_coverage(self):
        start = datetime(2026,10,19,tzinfo=CST)
        query = Mock(return_value=[])
        self.assertEqual(discovery_start(None,query,'a',start),start)
        query = Mock(side_effect=[[{'published_from':start.date()}],
                                 [{'last_published':datetime(2026,11,16,12)}]])
        self.assertEqual(discovery_start(None,query,'a',start),datetime(2026,11,15,12,tzinfo=CST))
        self.assertEqual(discovery_start(None,query,'a',start,True),start)


if __name__ == '__main__':
    unittest.main()
