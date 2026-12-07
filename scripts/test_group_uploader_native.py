"""Focused tests for the workspace-owned account-turn uploader."""
import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT / 'services/group-uploader'))
sys.path.insert(0, str(ROOT / 'services/scan'))

import platform_api
import scan_service
from group_upload import GroupUploader, account_rows, is_auth_error
from media_queue import parse_media, scan_group


class NativeUploaderTests(unittest.TestCase):
    def test_sts_credentials_are_read_inside_the_logged_in_browser(self):
        token_claims = {"PolicyString": {"Statement": [{"Condition": {"UserId": "123456789"}}]}}
        session_token = "test" + base64.b64encode(json.dumps(token_claims).encode()).decode().rstrip("=")
        auth = json.dumps({"AccessKeyID": "access", "SecretAccessKey": "secret",
                           "SessionToken": session_token})
        browser = Mock()
        browser.evaluate.return_value = json.dumps({
            "http_status": 200,
            "payload": {"status_code": 0, "auth": auth},
        })

        credentials = platform_api.get_sts_from_browser(browser)

        self.assertEqual(credentials, ("access", "secret", session_token, "123456789"))
        self.assertTrue(browser.evaluate.call_args.kwargs["await_promise"])
        self.assertIn("credentials:'include'", browser.evaluate.call_args.args[0])

    def test_author_id_is_captured_from_nested_task_response_data(self):
        response = Mock()
        response.url = "https://creator.douyin.com/web/api/third_party/star/detail"
        response.json.return_value = {"data": [{"task": {"author": {"author_id": "123456789"}}}]}
        captured = []

        platform_api._capture_author_id_response(response, captured)

        self.assertEqual(captured, ["123456789"])

    def test_one_edge_launch_per_account_turn_and_only_workspace_platform_adapter(self):
        scan = scan_service.ScanService(ROOT / 'services/scan/config.json')
        self.assertGreater(len(scan.accounts()), 0)
        source = (ROOT / 'services/group-uploader/group_upload.py').read_text(encoding='utf-8')
        self.assertIn('self.scan.launch(', source)
        self.assertIn('platform_api.upload_video(', source)
        self.assertIn('platform_api.publish_video(', source)
        self.assertNotIn('daily_run', source)
        self.assertNotIn('pure_http_v2', source)
        self.assertNotIn('headless_browser_boot', source)
        self.assertNotIn('success_history', source)
        self.assertNotIn('failed-accounts', source)

    def test_account_turn_is_not_filtered_for_missing_cdp_port(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile = root / 'edge-account'
            folder = root / 'videos'
            profile.mkdir()
            folder.mkdir()
            response = Mock()
            response.json.return_value = {
                'ok': True,
                'accounts': [{
                    'group': {'id': 'group-a', 'folder': str(folder)},
                    'status': 'online', 'ready': True, 'profilePath': str(profile),
                }],
            }
            with (patch.dict('os.environ', {
                    'DATACENTER_URL': 'http://datacenter.test', 'UPLOAD_STATUS_TOKEN': 'test'}),
                  patch('group_upload.requests.get', return_value=response)):
                rows = account_rows('group-a')

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['profilePath'], str(profile))

    def test_export_identity_uses_task_time_episode_and_script_timestamp(self):
        first = parse_media(Path('小巷人生-7711263157142634506-2026-11-25-175610_03.mp4'))
        second = parse_media(Path('小巷人生-7711263157142634506-2026-11-25-175610_04.mp4'))
        self.assertEqual(first['task_id'], '7711263157142634506')
        self.assertEqual(first['coordinates'], '20261125_175610')
        self.assertEqual(first['episode'], '03')
        self.assertNotEqual(first['episode'], second['episode'])

    def test_media_scan_rejects_invalid_names_and_files_outside_group(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / '标题缺任务号.mp4').write_bytes(b'x' * 1_048_577)
            valid = folder / '剧名-7711263157142634506-2026-11-25-175610_01.mp4'
            valid.write_bytes(b'x' * 1_048_577)
            media, rejected = scan_group(folder, '*.mp4', False)
            self.assertEqual([item['path'] for item in media], [valid.resolve()])
            self.assertEqual(len(rejected), 1)

    def test_confirmed_upload_moves_source_out_of_group_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_folder = root / 'input'
            archive = root / 'archive'
            source_folder.mkdir()
            archive.mkdir()
            source = source_folder / '小巷人生-7711263157142634506-2026-11-25-175610_03.mp4'
            source.write_bytes(b'video')
            worker = GroupUploader.__new__(GroupUploader)
            worker.group_id = 'group-a'
            worker.archive = archive
            worker.log = Mock()
            worker.binaries = {'ffprobe': 'ffprobe'}
            worker.media_cache = None
            item = {'path': source, 'task_id': '7711263157142634506', 'drama': '小巷人生'}
            with (patch('group_upload.platform_api.upload_video', return_value='video-id'),
                  patch('group_upload.platform_api.make_covers', return_value=(Path('v.jpg'), Path('h.jpg'))),
                  patch('group_upload.platform_api.upload_cover', side_effect=['vertical', 'horizontal']),
                  patch('group_upload.platform_api.publish_video', return_value={'create': {'status_code': 0}}),
                  patch('group_upload.video_duration', return_value=10),
                  patch('group_upload.FileLease') as lease,
                  patch.object(Path, 'unlink')):
                lease.return_value.acquire.return_value = lease.return_value
                result = worker._upload_media(
                    {'accountId': 'account-a', 'name': '账号'},
                    {'folder': str(source_folder)}, Mock(), ('ak', 'sk', 'token', 'uid'),
                    item, {item['task_id']: {'order_id': 'order-a'}})
            self.assertEqual(result, 'success')
            self.assertFalse(source.exists())
            self.assertTrue((archive / source.name).is_file())

    def test_star_component_conflict_retries_once_without_hashtags(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / '剧名-7711263157142634506-2026-11-25-175610_03.mp4'
            source.write_bytes(b'video')
            worker = GroupUploader.__new__(GroupUploader)
            worker.group_id = 'group-a'
            worker.log = Mock()
            worker.binaries = {'ffprobe': 'ffprobe'}
            worker.media_cache = None
            worker._archive = Mock()
            rejected = {'create': {'status_code': 4136,
                                   'status_msg': '星图组件任务无法和其他标签/组件共用'}}
            published = {'create': {'status_code': 0}}
            with (patch('group_upload.platform_api.upload_video', return_value='video-id'),
                  patch('group_upload.platform_api.make_covers', return_value=(Path('v.jpg'), Path('h.jpg'))),
                  patch('group_upload.platform_api.upload_cover', side_effect=['vertical', 'horizontal']),
                  patch('group_upload.platform_api.publish_video', side_effect=[rejected, published]) as publish,
                  patch('group_upload.video_duration', return_value=10),
                  patch.object(Path, 'unlink')):
                result = worker._upload_media(
                    {'accountId': 'account-a', 'name': '账号'}, {'folder': temporary}, Mock(),
                    ('ak', 'sk', 'token', 'uid'),
                    {'path': source, 'task_id': 'task-a', 'drama': '剧名'},
                    {'task-a': {'order_id': 'order-a'}},
                )

            self.assertEqual(result, 'success')
            self.assertEqual(publish.call_count, 2)
            self.assertEqual(publish.call_args_list[0].kwargs['tags'],
                             ['短剧', '好看的短剧', '短剧推荐', 'AI短剧', '热门短剧'])
            self.assertEqual(publish.call_args_list[1].kwargs['tags'], [])
            worker._archive.assert_called_once()
            self.assertTrue(source.exists())
            self.assertTrue(any('移除话题标签后重试一次' in call.args[0]
                                for call in worker.log.call_args_list))

    def test_uncertain_publish_keeps_source_video_available_for_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'video.mp4'
            source.write_bytes(b'video')
            worker = GroupUploader.__new__(GroupUploader)
            worker.group_id = 'group-a'
            worker.log = Mock()
            worker.binaries = {'ffprobe': 'ffprobe'}
            item = {'path': source, 'task_id': 'task-a', 'drama': '剧名'}
            uncertain = {'create': {'error': 'timeout', '_http': {'request_sent': True}}}
            with (patch('group_upload.platform_api.upload_video', return_value='video-id'),
                  patch('group_upload.platform_api.make_covers', return_value=(Path('v.jpg'), Path('h.jpg'))),
                  patch('group_upload.platform_api.upload_cover', side_effect=['vertical', 'horizontal']),
                  patch('group_upload.platform_api.publish_video', return_value=uncertain),
                  patch('group_upload.video_duration', return_value=10),
                  patch.object(Path, 'unlink')):
                result = worker._upload_media(
                    {'accountId': 'account-a', 'name': '账号'}, {'folder': str(root)}, Mock(),
                    ('ak', 'sk', 'token', 'uid'), item,
                    {'task-a': {'order_id': 'order-a'}})
            self.assertEqual(result, 'uncertain')
            self.assertTrue(source.exists())

    def test_failed_login_reopens_edge_and_confirms_offline_before_reporting(self):
        worker = GroupUploader.__new__(GroupUploader)
        worker.log = Mock()
        first, retry = Mock(), Mock()
        worker._browser = Mock(return_value=retry)
        account = {'name': 'Test'}
        with (patch.object(worker, '_verify_turn_login', side_effect=[
                RuntimeError('STS 失败：平台返回用户未登录'),
                RuntimeError('STS 失败：平台返回用户未登录')]),
              patch('group_upload.report_auth_failure', return_value=True) as report):
            browser, credentials, invalid = worker._login_with_retry(account, first)
        self.assertIsNone(browser)
        self.assertIsNone(credentials)
        self.assertTrue(invalid)
        first.shutdown.assert_called_once()
        retry.shutdown.assert_called_once()
        report.assert_called_once_with(account)

    def test_account_turn_stops_after_ten_confirmed_successes(self):
        worker = GroupUploader.__new__(GroupUploader)
        worker.group_id = 'group-test'
        worker.log = Mock()
        lease = Mock()
        worker.scan = Mock()
        browser = Mock()
        worker._browser = Mock(return_value=browser)
        worker._login_with_retry = Mock(return_value=(browser, ('ak', 'sk', 'st', 'uid'), False))
        worker._accept_and_refresh = Mock(side_effect=lambda _account, _browser, _media, accepted: accepted)
        worker._upload_media = Mock(return_value='success')
        worker._close_browser = Mock()
        accepted = {str(task): {'task_id': str(task), 'order_id': str(1000 + task)} for task in range(4)}
        media = [{'task_id': str(task), 'coordinates': f'20261125_17{task:04d}',
                  'path': Path(f'{task}-{episode}.mp4'),
                  'drama': f'drama-{task}'}
                 for task in range(4) for episode in range(3)]
        with (patch('group_upload.scan_service.ProfileLease', return_value=lease),
              patch('group_upload.platform_api.require_creator_page'),
              patch('group_upload.platform_api.accepted_tasks', return_value=list(accepted.values()))):
            self.assertEqual(worker._run_turn(
                {'name': 'Test', 'accountId': '100', 'expectedUserId': 'uid', 'port': 9401,
                 'profilePath': 'D:/profiles/edge-test'},
                {'folder': 'D:/videos'}, media), (10, '达到本轮成功上限'))
        self.assertEqual(worker._upload_media.call_count, 10)
        lease.release.assert_called_once()
        worker._close_browser.assert_called_once_with(browser)

    def test_platform_risk_control_stops_the_account_turn_without_rotation(self):
        worker = GroupUploader.__new__(GroupUploader)
        worker.group_id = 'group-test'
        worker.log = Mock()
        lease = Mock()
        worker._browser = Mock(return_value=Mock())
        browser = worker._browser.return_value
        worker._login_with_retry = Mock(return_value=(browser, ('ak', 'sk', 'token', 'uid'), False))
        worker._close_browser = Mock()

        with (patch('group_upload.scan_service.ProfileLease', return_value=lease),
              patch('group_upload.platform_api.require_creator_page',
                    side_effect=platform_api.RiskControlBlocked())):
            with self.assertRaises(platform_api.RiskControlBlocked):
                worker._run_turn(
                    {'name': '账号', 'accountId': '100', 'expectedUserId': 'uid',
                     'profilePath': 'D:/profiles/edge-test'},
                    {'folder': 'D:/videos'}, [])

        lease.release.assert_called_once()
        worker._close_browser.assert_called_once_with(browser)

    def test_explicit_login_rejection_keeps_video_for_later_retry(self):
        worker = GroupUploader.__new__(GroupUploader)
        worker.group_id = 'group-a'
        worker.log = Mock()
        worker.binaries = {'ffprobe': 'ffprobe'}
        worker.media_cache = None
        worker.require_running = Mock()
        item = {'path': Path('video.mp4'), 'task_id': '123', 'drama': '短剧'}
        accepted = {'123': {'order_id': '456'}}
        with (patch('group_upload.platform_api.upload_video', return_value='video-id'),
              patch('group_upload.platform_api.make_covers', return_value=(Path('v.jpg'), Path('h.jpg'))),
              patch('group_upload.platform_api.upload_cover', side_effect=['vertical', 'horizontal']),
              patch('group_upload.platform_api.publish_video', side_effect=RuntimeError('平台提示用户未登录')),
              patch('group_upload.pause_requested', return_value=False),
              patch('group_upload.video_duration', return_value=10),
              patch.object(Path, 'unlink')):
            with self.assertRaisesRegex(RuntimeError, '用户未登录'):
                worker._upload_media({'accountId': '1'}, {'folder': str(Path.cwd())}, Mock(),
                                     ('ak', 'sk', 'token', 'user'), item, accepted)

    def test_publish_login_expiry_is_preserved_for_account_reverification(self):
        worker = GroupUploader.__new__(GroupUploader)
        worker.group_id = 'group-a'
        worker.log = Mock()
        worker.binaries = {'ffprobe': 'ffprobe'}
        item = {'path': Path('video.mp4'), 'task_id': '123', 'drama': '短剧'}
        with (patch('group_upload.platform_api.upload_video', return_value='video-id'),
              patch('group_upload.platform_api.make_covers', return_value=(Path('v.jpg'), Path('h.jpg'))),
              patch('group_upload.platform_api.upload_cover', side_effect=['vertical', 'horizontal']),
              patch('group_upload.platform_api.publish_video', return_value={
                  'create': {'status_code': 8, 'status_msg': '用户未登录'},
              }),
              patch('group_upload.video_duration', return_value=10),
              patch.object(Path, 'unlink')):
            with self.assertRaisesRegex(RuntimeError, '用户未登录') as error:
                worker._upload_media(
                    {'accountId': '1', 'name': '账号'}, {'folder': str(Path.cwd())}, Mock(),
                    ('ak', 'sk', 'token', 'user'), item, {'123': {'order_id': '456'}})
        self.assertTrue(is_auth_error(error.exception))

    def test_failed_task_acceptance_skips_that_task_and_tries_the_next(self):
        worker = GroupUploader.__new__(GroupUploader)
        worker.group_id = 'group-test'
        worker.log = Mock()
        media = [
            {'task_id': 'task-a', 'coordinates': '20261125_180000'},
            {'task_id': 'task-b', 'coordinates': '20261125_175000'},
        ]
        accepted = {}
        with (patch('group_upload.pause_requested', return_value=False),
              patch('group_upload.platform_api.accept_task', side_effect=[
                  platform_api.CreatorPageUnavailable(),
                  {'task_id': 'task-b', 'order_id': 'order-b'},
              ]) as accept,
              patch('group_upload.platform_api.accepted_tasks', return_value=[
                  {'task_id': 'task-b', 'order_id': 'order-b'},
              ])):
            result = worker._accept_and_refresh(
                {'accountId': 'account-a', 'name': '账号'}, Mock(), media, accepted)
        self.assertEqual(result['task-b']['order_id'], 'order-b')
        self.assertNotIn('task-a', result)
        self.assertEqual(accept.call_count, 2)
        self.assertTrue(any('[任务详情页不可用，跳过该任务]' in call.args[0]
                            for call in worker.log.call_args_list))

    def test_task_signing_error_recovers_through_visible_dialog_confirmation(self):
        page = Mock(evaluate=Mock(return_value='{"accepted":true,"status":"2"}'))
        self.assertTrue(platform_api._page_accept_fallback(page))
        page.evaluate.assert_called_once()

    def test_generic_refresh_retry_page_is_not_classified_as_risk_control(self):
        browser = Mock(evaluate=Mock(return_value='页面暂时无法打开\n请刷新重试\n如果仍无法打开，请重新登录'))
        with (patch('platform_api.time.monotonic', side_effect=range(20)),
              patch('platform_api.time.sleep')):
            with self.assertRaises(platform_api.CreatorPageUnavailable):
                platform_api.require_creator_page(browser)

    def test_explicit_account_security_page_is_classified_as_risk_control(self):
        browser = Mock(evaluate=Mock(return_value='页面暂时无法打开\n为保护账号安全，请刷新重试'))
        with patch('platform_api.time.monotonic', side_effect=[0, 1]):
            with self.assertRaises(platform_api.RiskControlBlocked):
                platform_api.require_creator_page(browser)

    def test_task_acceptance_reuses_the_playwright_account_page(self):
        browser = Mock()
        page = Mock(url=platform_api.CREATOR + '/creator-micro/home')
        browser.page = page
        with patch.object(platform_api, 'require_creator_page', side_effect=platform_api.CreatorPageUnavailable):
            with self.assertRaises(platform_api.CreatorPageUnavailable):
                platform_api.accept_task(browser, '111111')
        page.goto.assert_called_once()
        page.remove_listener.assert_called_once()

    def test_task_acceptance_confirms_order_through_the_same_account_page(self):
        browser = Mock()
        page = Mock(url=platform_api.CREATOR + '/creator-micro/home')
        page.evaluate.side_effect = [
            '123456789', True,
            '{"sent":true,"result":{"status_code":0,"order_id":"order-1"}}',
        ]
        browser.page = page

        with patch.object(platform_api, 'require_creator_page'):
            result = platform_api.accept_task(browser, 'task-1')

        self.assertEqual(result, {
            'task_id': 'task-1', 'order_id': 'order-1', 'author_id': '123456789',
        })
        page.goto.assert_called_once()
        self.assertEqual(page.evaluate.call_count, 3)
        page.remove_listener.assert_called_once()

    def test_star_task_list_explicit_login_expiry_is_not_treated_as_empty_work(self):
        browser = Mock(evaluate=Mock(return_value='{"auth_invalid":true,"status_code":8}'))
        with self.assertRaisesRegex(RuntimeError, "用户未登录"):
            platform_api.accepted_tasks(browser, ["7711263157142634506"])

    def test_pause_finishes_the_current_video_before_exiting(self):
        worker = GroupUploader.__new__(GroupUploader)
        worker.group_id = 'group-test'
        worker.log = Mock()
        worker.binaries = {'ffprobe': 'ffprobe'}
        worker._archive = Mock()
        item = {'path': Path('video.mp4'), 'task_id': '123', 'drama': '短剧'}
        response = {'create': {'status_code': 0}}
        with (patch('group_upload.platform_api.upload_video', return_value='video-id'),
              patch('group_upload.platform_api.make_covers', return_value=(Path('v.jpg'), Path('h.jpg'))),
              patch('group_upload.platform_api.upload_cover', side_effect=['vertical', 'horizontal']),
              patch('group_upload.platform_api.publish_video', return_value=response),
              patch('group_upload.video_duration', return_value=10),
              patch('group_upload.pause_requested', return_value=True),
              patch.object(Path, 'unlink')):
            result = worker._upload_media({'accountId': '100'}, {'folder': str(Path.cwd())}, Mock(),
                                          ('ak', 'sk', 'st', 'uid'), item,
                                          {'123': {'order_id': '456'}})
        self.assertEqual(result, 'success')
        worker._archive.assert_called_once()


if __name__ == '__main__':
    unittest.main()
