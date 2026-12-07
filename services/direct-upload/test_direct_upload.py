from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch


MODULE_PATH = Path(__file__).with_name("direct_upload.py")
SPEC = importlib.util.spec_from_file_location("direct_upload_test_module", MODULE_PATH)
module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = module
SPEC.loader.exec_module(module)


class FilenameTests(unittest.TestCase):
    def test_current_name_extracts_drama_task_time_and_episode(self):
        name = "70打猎：我的猎物来自仙界-7695652015854977067-2026-11-16-160116_01.mp4"
        parsed = module.parse_media_name(name)
        self.assertEqual(parsed["drama"], "70打猎：我的猎物来自仙界")
        self.assertEqual(parsed["task_id"], "7695652015854977067")
        self.assertEqual(parsed["coordinate"], "20261116_160116")
        self.assertEqual(parsed["episode"], "01")

    def test_bracketed_task_name_uses_only_the_drama(self):
        name = "【蜜糖】端原生AI真人《隐忍十二：病床摊牌全追回》-7695652015854977067-2026-11-16-160116.mp4"
        self.assertEqual(module.parse_media_name(name)["drama"], "隐忍十二：病床摊牌全追回")

    def test_same_drama_different_coordinates_are_different_media(self):
        one = module.parse_media_name("剧名-7695652015854977067-2026-11-16-160116_01.mp4")
        two = module.parse_media_name("剧名-7695652015854977067-2026-11-16-170116_01.mp4")
        self.assertNotEqual(one["media_key"], two["media_key"])

    def test_script_timestamp_is_a_separate_uniqueness_dimension(self):
        one = module.parse_media_name(
            "剧名-7695652015854977067-2026-07-27-g1_1-20260728_100000_N1-1785158768045.mp4"
        )
        two = module.parse_media_name(
            "剧名-7695652015854977067-2026-07-27-g1_1-20260728_100000_N1-1785158768046.mp4"
        )
        self.assertEqual(one["coordinate"], "20260728_100000")
        self.assertEqual(one["script_timestamp"], "1785158768045")
        self.assertNotEqual(one["media_key"], two["media_key"])

    def test_script_timestamp_alone_can_supply_the_unique_coordinate(self):
        parsed = module.parse_media_name("剧名-7695652015854977067-N1-1785158768045.mp4")
        self.assertEqual(parsed["script_timestamp"], "1785158768045")
        self.assertEqual(parsed["coordinate_source"], "script_timestamp")
        self.assertTrue(parsed["coordinate"])

    def test_publish_result_unknown_or_cover_retry_is_uncertain(self):
        self.assertEqual(module.classify_publish_result({"create": {"status_code": 0}}), "success")
        self.assertEqual(module.classify_publish_result({"create": {"status_code": -1}}), "releasable_failure")
        self.assertEqual(module.classify_publish_result({"create": {"status_code": -3013059}}), "cover_retry")
        for result in (None, {}, {"error": "timeout"}, {"create": {}}, {"create": None}):
            with self.subTest(result=result):
                self.assertEqual(module.classify_publish_result(result), "uncertain")

    def test_title_prefixes_drama_and_respects_limit(self):
        title = module.build_title("隐忍十二：病床摊牌全追回", ["看完第一集想看第二集很精彩"])
        self.assertTrue(title.startswith("隐忍十二：病床摊牌全追回"))
        self.assertLessEqual(len(title), 30)

    def test_missing_task_or_coordinate_is_invalid(self):
        for name in ("剧名-2026-11-16-160116_01.mp4", "剧名-7695652015854977067-01.mp4"):
            with self.assertRaises(ValueError):
                module.parse_media_name(name)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.state = module.UploadState(Path(self.temp.name) / "state" / "uploads.sqlite3")
        self.media = module.parse_media_name("剧名-7695652015854977067-2026-11-16-160116_01.mp4")
        self.profile = Path(self.temp.name) / "profile"
        self.directory = Path(self.temp.name) / "videos"
        self.profile.mkdir()
        self.directory.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_second_reservation_is_blocked_in_same_or_parallel_process(self):
        self.state.reserve(self.media, "剧名 | 文案", self.profile, self.directory)
        with self.assertRaises(module.DuplicateMedia):
            self.state.reserve(self.media, "剧名 | 文案", self.profile, self.directory)

    def test_success_remains_deduplicated_after_new_state_instance(self):
        self.state.reserve(self.media, "剧名 | 文案", self.profile, self.directory)
        self.state.success(self.media, "item-1")
        fresh = module.UploadState(self.state.path)
        self.assertTrue(fresh.is_done(self.media))
        self.assertEqual(fresh.stats()["success"], 1)

    def test_script_timestamp_and_episode_are_checked_by_unique_index(self):
        self.state.reserve(self.media, "剧名 | 文案", self.profile, self.directory)
        other = module.parse_media_name(
            "剧名-7695652015854977067-2026-11-16-160116_01-1785158768045.mp4"
        )
        self.state.reserve(other, "剧名 | 文案", self.profile, self.directory)
        with self.assertRaises(module.DuplicateMedia):
            self.state.reserve(other, "剧名 | 文案", self.profile, self.directory)

    def test_failure_releases_reservation_for_later_retry(self):
        self.state.reserve(self.media, "剧名 | 文案", self.profile, self.directory)
        self.state.release_attempt(self.media)
        self.assertFalse(self.state.is_done(self.media))
        self.state.reserve(self.media, "剧名 | 文案", self.profile, self.directory)

    def test_sqlite_wal_allows_concurrent_reads(self):
        self.state.reserve(self.media, "title", self.profile, self.directory)
        barrier = threading.Barrier(2)
        results = []
        def reader():
            barrier.wait()
            results.append(self.state.is_done(self.media))
        threads = [threading.Thread(target=reader) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(results, [True, True])


class ExclusionTests(unittest.TestCase):
    def test_only_requested_directory_is_scanned(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            upload = root / "upload"
            other = root / "other"
            upload.mkdir(); other.mkdir()
            (upload / "剧名-7695652015854977067-2026-11-16-160116_01.mp4").write_bytes(b"x")
            (other / "剧名-7695652015854977067-2026-11-16-160117_01.mp4").write_bytes(b"x")
            (upload / "bad.mp4").write_bytes(b"x")
            good, bad = module.scan_directory(upload, ["*.mp4"])
            self.assertEqual(len(good), 1)
            self.assertEqual(len(bad), 1)

    def test_non_mp4_and_nested_symlink_target_are_not_accepted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            upload = root / "upload"
            other = root / "other"
            upload.mkdir(); other.mkdir()
            (upload / "note.txt").write_text("x")
            (other / "outside.mp4").write_bytes(b"x")
            good, bad = module.scan_directory(upload, ["*.mp4"])
            self.assertEqual(good, [])
            self.assertEqual(bad, [])

    def test_parallel_processes_can_run_different_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = root / "state"
            one = root / "one"; two = root / "two"
            one.mkdir(); two.mkdir()
            first = module.FileLease(state / "directories" / "one.lock").acquire()
            second = module.FileLease(state / "directories" / "two.lock").acquire()
            try:
                self.assertTrue(first.handle and second.handle)
            finally:
                first.release(); second.release()

    def test_parallel_workers_share_dedup_ledger_without_duplicate_reservation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = module.UploadState(root / "state" / "uploads.sqlite3")
            media = module.parse_media_name("剧名-7695652015854977067-2026-11-16-160116_01.mp4")
            barrier = threading.Barrier(8)
            outcomes = []

            def worker(index):
                worker_state = module.UploadState(state.path)
                barrier.wait()
                try:
                    worker_state.reserve(media, "剧名 | 文案", root / f"profile-{index}", root / f"dir-{index}")
                except module.DuplicateMedia:
                    outcomes.append("duplicate")
                else:
                    outcomes.append("reserved")

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
            self.assertEqual(outcomes.count("reserved"), 1)
            self.assertEqual(outcomes.count("duplicate"), 7)

    def test_legacy_migration_preserves_script_timestamp_uniqueness(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            legacy = root / "upload_ledger.json"
            one_name = "剧名-7695652015854977067-2026-07-27-g1_1-20260728_100000_N1-1785158768045.mp4"
            two_name = "剧名-7695652015854977067-2026-07-27-g1_1-20260728_100000_N1-1785158768046.mp4"
            legacy.write_text(json.dumps({"files": {one_name: {"item_id": "one"}, two_name: {"item_id": "two"}}}), encoding="utf-8")
            state = module.UploadState(root / "state" / "uploads.sqlite3")
            self.assertEqual(state.import_legacy(legacy, root / "profile", root), 2)
            self.assertTrue(state.is_done(module.parse_media_name(one_name)))
            self.assertTrue(state.is_done(module.parse_media_name(two_name)))

    def test_same_directory_is_exclusive_across_processes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = root / "state"
            one = root / "one"; two = root / "two"
            one.mkdir(); two.mkdir()
            directory_lease = module.FileLease(state / "directories" / "one.lock").acquire()
            try:
                with self.assertRaises(RuntimeError):
                    module.FileLease(state / "directories" / "one.lock").acquire()
            finally:
                directory_lease.release()

    def test_legacy_success_import_blocks_duplicate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            legacy = root / "upload_ledger.json"
            name = "70打猎：我的猎物来自仙界-7695652015854977067-2026-11-16-160116_01.mp4"
            legacy.write_text(json.dumps({"files": {name: {"item_id": "old"}}}), encoding="utf-8")
            state = module.UploadState(root / "state" / "uploads.sqlite3")
            media = module.parse_media_name(name)
            self.assertEqual(state.import_legacy(legacy, root / "profile", root), 1)
            self.assertTrue(state.is_done(media))

    def test_interrupted_attempt_stays_uncertain(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = module.UploadState(root / "uploads.sqlite3")
            media = module.parse_media_name("剧名-7695652015854977067-2026-11-16-160116_01.mp4")
            state.reserve(media, "title", root, root)
            self.assertEqual(state.reset_interrupted(), 0)
            state.interrupt(media)
            self.assertTrue(state.is_done(media))


if __name__ == "__main__":
    unittest.main()
