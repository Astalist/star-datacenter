"""The former upload bridge is gone. These tests cover the native media adapter."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "services" / "group-uploader"))
from media_queue import parse_media, scan_group
from platform_api import classify_publish, publish_video
from group_upload import is_auth_error, publish_title


class NativeMediaTests(unittest.TestCase):
    def test_filename_identity_keeps_episode_variants_distinct(self):
        first = parse_media(Path("山间故事-7711263157142634506-2026-11-25-175610_03.mp4"))
        second = parse_media(Path("山间故事-7711263157142634506-2026-11-25-175610_04.mp4"))
        self.assertNotEqual(first["episode"], second["episode"])
        self.assertEqual(first["task_id"], second["task_id"])

    def test_group_scan_respects_file_patterns_recursion_and_root_boundary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "input"
            nested = root / "nested"
            nested.mkdir(parents=True)
            valid = root / "山间故事-7711263157142634506-2026-11-25-175610_03.mp4"
            valid.write_bytes(b"x" * 1_048_577)
            nested_file = nested / "河边传说-7711263157142634507-2026-11-25-175611_03.mp4"
            nested_file.write_bytes(b"x" * 1_048_577)
            ignored = root / "ignored.txt"
            ignored.write_text("ignored", encoding="utf-8")
            media, rejected = scan_group(root, "*.mp4", recursive=False)
            self.assertEqual([item["path"] for item in media], [valid.resolve()])
            self.assertEqual(rejected, [])
            media, rejected = scan_group(root, "*.mp4", recursive=True)
            self.assertEqual(len(media), 2)
            self.assertEqual(rejected, [])

    def test_publish_title_contains_drama_and_respects_platform_limit(self):
        title = publish_title("一段很长很长很长很长很长很长的剧名")
        self.assertLessEqual(len(title), 30)
        self.assertTrue(title.startswith("一段很长"))
        self.assertLessEqual(len(title), 30)

    def test_login_and_publish_failures_are_classified_conservatively(self):
        self.assertTrue(is_auth_error(RuntimeError("STS 失败：平台返回用户未登录")))
        self.assertFalse(is_auth_error(RuntimeError("接稿签名客户端未就绪")))
        self.assertEqual(classify_publish({"create": {"status_code": 0}}), "success")
        self.assertEqual(classify_publish({"create": {"status_code": 8}}), "failure")
        self.assertEqual(classify_publish({"create": {"error": "timeout",
                                                       "_http": {"request_sent": True}}}), "uncertain")

    def test_publish_preserves_http_error_preview_for_diagnostics(self):
        browser = Mock(evaluate=Mock(return_value=json.dumps({
            "detection": {"http_status": 200},
            "create": {"http_status": 403, "http_ok": False, "request_sent": True,
                       "body_length": 28, "body_preview": "request blocked by edge policy", "data": None},
        })))
        result = publish_video(browser, "video-id", "vertical", "horizontal", "剧名",
                               "order-id", 100, tags=[])
        self.assertEqual(result["create"]["error"], "empty_response")
        self.assertEqual(result["create"]["_http"]["http_status"], 403)
        self.assertEqual(result["create"]["_http"]["body_preview"], "request blocked by edge policy")

    def test_scan_and_group_process_use_workspace_owned_upload_code(self):
        config = json.loads((ROOT / "services/scan/config.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(Path(config["upload_project"]).resolve(), ROOT / "services" / "group-uploader")
        manager = (ROOT / "scripts/group_manager.py").read_text(encoding="utf-8")
        self.assertIn("services/group-uploader/group_upload.py", manager)
        source = (ROOT / "services/group-uploader/group_upload.py").read_text(encoding="utf-8")
        self.assertNotIn("daily_run", source)
        self.assertNotIn("pure_http_v2", source)
        self.assertNotIn("sqlite", source.casefold())
        self.assertNotIn("sqlite", (ROOT / "services/group-uploader/media_queue.py")
                         .read_text(encoding="utf-8").casefold())


if __name__ == "__main__":
    unittest.main()

