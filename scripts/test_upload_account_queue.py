"""Group queue rotation and confirmed-offline handling."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'services' / 'group-uploader'))
from group_control_client import UploadPaused
from group_upload import GroupUploader, is_auth_error


class AccountQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.uploader = GroupUploader.__new__(GroupUploader)
        self.uploader.group_id = 'group-a'
        self.uploader.control_id = 'run-two'
        self.uploader.queue_path = Path(self.temp.name) / 'account-queue.json'
        self.uploader.queue_ids = []
        self.uploader.offline_account_ids = set()
        self.uploader.log = Mock()
        self.accounts = [{'accountId': value, 'name': value} for value in ('1', '2', '3')]

    def test_new_run_queues_every_online_group_account(self):
        self.uploader.queue_path.write_text(json.dumps({
            'version': 1, 'group_id': 'group-a', 'control_id': 'run-one', 'accounts': ['2'],
        }), encoding='utf-8')
        self.assertEqual(self.uploader._read_queue(), [])
        ordered = self.uploader._ordered(self.accounts)
        self.assertEqual([row['accountId'] for row in ordered], ['1', '2', '3'])
        saved = json.loads(self.uploader.queue_path.read_text(encoding='utf-8'))
        self.assertEqual(saved['control_id'], 'run-two')
        self.assertEqual(saved['accounts'], ['1', '2', '3'])

    def test_non_auth_failure_rotates_account_to_queue_tail(self):
        self.uploader.queue_ids = ['1', '2', '3']
        self.uploader._rotate_to_tail(self.accounts, self.accounts[0])
        self.assertEqual(self.uploader.queue_ids, ['2', '3', '1'])

    def test_confirmed_offline_account_is_removed_from_queue(self):
        self.uploader.queue_ids = ['1', '2', '3']
        self.uploader._remove_offline_account(self.accounts, self.accounts[1])
        ordered = self.uploader._ordered(self.accounts)
        self.assertEqual([row['accountId'] for row in ordered], ['1', '3'])
        self.assertIn('2', self.uploader.offline_account_ids)

    def test_only_confirmed_login_errors_trigger_login_retry(self):
        self.assertTrue(is_auth_error(RuntimeError('STS 失败：平台返回用户未登录')))
        self.assertTrue(is_auth_error(RuntimeError('发布接口提示用户未登录')))
        self.assertFalse(is_auth_error(RuntimeError('connection timeout')))
        self.assertFalse(is_auth_error(RuntimeError('no signed gateway client')))

    def test_login_is_reopened_once_and_confirmed_expiry_is_reported(self):
        uploader = GroupUploader.__new__(GroupUploader)
        uploader.log = Mock()
        existing = Mock()
        reopened = Mock()
        uploader._browser = Mock(return_value=reopened)
        account = {'name': 'Test'}
        with (patch.object(uploader, '_verify_turn_login', side_effect=[
                RuntimeError('用户未登录'), RuntimeError('用户未登录')]),
              patch('group_upload.report_auth_failure', return_value=True) as report):
            browser, credentials, invalid = uploader._login_with_retry(account, existing)
        self.assertIsNone(browser)
        self.assertIsNone(credentials)
        self.assertTrue(invalid)
        existing.shutdown.assert_called_once()
        reopened.shutdown.assert_called_once()
        uploader._browser.assert_called_once_with(account)
        report.assert_called_once_with(account)

    def test_pause_signal_is_checked_before_starting_a_turn(self):
        uploader = GroupUploader.__new__(GroupUploader)
        uploader.group_id = 'group-a'
        with patch('group_upload.pause_requested', return_value=True):
            with self.assertRaises(UploadPaused):
                uploader.require_running()

    def test_process_entry_uses_only_group_control_and_visible_edge_path(self):
        source = (ROOT / 'services/group-uploader/group_upload.py').read_text(encoding='utf-8')
        manager = (ROOT / 'scripts/group_manager.py').read_text(encoding='utf-8')
        self.assertIn('services/group-uploader/group_upload.py', manager)
        self.assertIn('self.scan.launch(', source)
        self.assertIn('row.get("status") == "online"', source)
        self.assertNotIn('headless_browser_boot', source)
        self.assertNotIn('daily_run', source)
        self.assertNotIn('pure_http_v2', source)


if __name__ == '__main__':
    unittest.main()
