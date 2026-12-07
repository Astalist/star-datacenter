"""Pause and one-video-turn checks for the native group uploader."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'services' / 'group-uploader'))
from group_upload import ACCOUNT_TURN_LIMIT, GroupUploader
from group_control_client import UploadPaused


class UploadPauseTest(unittest.TestCase):
    def test_paused_group_cannot_start_the_next_video(self):
        worker = GroupUploader.__new__(GroupUploader)
        worker.group_id = 'group-test'
        with patch('group_upload.pause_requested', return_value=True):
            with self.assertRaises(UploadPaused):
                worker.require_running()

    def test_one_account_has_one_inflight_video_and_ten_success_turn_cap(self):
        source = (ROOT / 'services/group-uploader/group_upload.py').read_text(encoding='utf-8')
        self.assertEqual(ACCOUNT_TURN_LIMIT, 10)
        self.assertIn('for item in planned:', source)
        self.assertIn('if successes >= ACCOUNT_TURN_LIMIT:', source)
        self.assertNotIn('ThreadPoolExecutor', source)

    def test_database_group_state_is_not_shared_with_other_group_worker(self):
        worker = GroupUploader.__new__(GroupUploader)
        worker.group_id = 'group-alpha'
        with patch('group_upload.pause_requested', side_effect=lambda group: group == 'group-beta'):
            worker.require_running()


if __name__ == '__main__':
    unittest.main()
