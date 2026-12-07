"""Protocol tests only. Never opens a browser or calls the platform."""
import importlib.util
import json
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
import requests

spec = importlib.util.spec_from_file_location("scan_service", Path(__file__).resolve().parent.parent / "services/scan/scan_service.py")
scan = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = scan
spec.loader.exec_module(scan)

class ProtocolTest(unittest.TestCase):
    def test_account_port_skips_renderer_with_same_profile_and_port(self):
        flags = ['--remote-debugging-port=9472', '--user-data-dir=D:/profiles/edge-account']
        renderer = Mock(info={'name': 'msedge.exe'})
        renderer.cmdline.return_value = ['msedge.exe', '--type=renderer', *flags]
        root = Mock(info={'name': 'msedge.exe'})
        root.cmdline.return_value = ['msedge.exe', *flags]
        with patch.object(scan.psutil, 'process_iter', return_value=[renderer, root]):
            self.assertEqual(scan._process_for_port(9472),
                             (root, scan._normalized_path('D:/profiles/edge-account')))

    def test_playwright_session_owns_the_persistent_edge_profile(self):
        playwright = Mock()
        page = Mock()
        page.is_closed.return_value = False
        context = Mock(pages=[page])
        playwright.chromium.launch_persistent_context.return_value = context
        starter = Mock()
        starter.start.return_value = playwright

        with patch.object(scan, 'sync_playwright', return_value=starter):
            browser = scan.BrowserSession(Path('profile'))
            self.assertTrue(browser.is_connected)
            browser.navigate_creator('https://creator.douyin.com/test')
            browser.close()

        options = playwright.chromium.launch_persistent_context.call_args.kwargs
        self.assertEqual(options['user_data_dir'], 'profile')
        self.assertEqual(options['channel'], 'msedge')
        self.assertFalse(options['headless'])
        self.assertEqual(options['args'], ['--disable-blink-features=AutomationControlled'])
        self.assertNotIn('viewport', options)
        page.goto.assert_called_once_with('https://creator.douyin.com/test', wait_until='domcontentloaded', timeout=25000)
        context.close.assert_called_once()
        playwright.stop.assert_called_once()
        self.assertFalse(browser.is_connected)

    def test_account_port_attaches_to_existing_edge_without_closing_it(self):
        profile = Path('D:/profiles/edge-account')
        playwright = Mock()
        page = Mock()
        page.is_closed.return_value = False
        context = Mock(pages=[page])
        browser_connection = Mock(contexts=[context])
        playwright.chromium.connect_over_cdp.return_value = browser_connection
        starter = Mock()
        starter.start.return_value = playwright
        process = Mock()

        with patch.object(scan, 'sync_playwright', return_value=starter), \
                patch.object(scan, '_process_for_port', return_value=(process, scan._normalized_path(profile))), \
                patch.object(scan, '_port_accepts_connections', return_value=True), \
                patch.object(scan, '_terminate_process_tree') as terminate:
            browser = scan.BrowserSession(profile, port=9472)
            self.assertTrue(browser.is_connected)
            browser.close()

        playwright.chromium.connect_over_cdp.assert_called_once_with('http://127.0.0.1:9472')
        context.close.assert_not_called()
        terminate.assert_not_called()
        playwright.stop.assert_called_once()

    def test_upload_shutdown_closes_the_attached_account_process(self):
        profile = Path('D:/profiles/edge-upload')
        process = Mock()
        connection = Mock(contexts=[Mock(pages=[Mock()])])
        with patch.object(scan, 'sync_playwright') as starter, \
                patch.object(scan, '_process_for_port', return_value=(process, scan._normalized_path(profile))), \
                patch.object(scan, '_port_accepts_connections', return_value=True):
            starter.return_value.start.return_value.chromium.connect_over_cdp.return_value = connection
            browser = scan.BrowserSession(profile, port=9472, close_existing=True)
            browser.shutdown()

        connection.new_browser_cdp_session.return_value.send.assert_called_once_with('Browser.close')
        process.wait.assert_called_once()

    def test_registered_profile_gets_a_persisted_unique_cdp_port(self):
        with tempfile.TemporaryDirectory() as root:
            profile = Path(root) / 'edge-account'
            profile.mkdir()
            accounts_path = Path(root) / 'accounts.json'
            scan.atomic_write_json(accounts_path, [{
                'user_id': 'uid', 'name': '账号', 'user_data_dir': str(profile), 'enabled': True,
            }])
            service = scan.ScanService.__new__(scan.ScanService)
            service.accounts_path = accounts_path
            service.upload_project = Path(root)

            accounts = service.accounts()
            saved_port = scan.read_json(accounts_path)[0]['cdp_port']

        self.assertEqual(len(accounts), 1)
        self.assertGreaterEqual(accounts[0].port, scan.FIRST_CDP_PORT)
        self.assertEqual(accounts[0].profile, profile.resolve())
        self.assertEqual(saved_port, accounts[0].port)

    def test_duplicate_registered_cdp_ports_are_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            accounts_path = Path(root) / 'accounts.json'
            scan.atomic_write_json(accounts_path, [
                {'user_id': 'first', 'name': '账号一', 'cdp_port': 9400,
                 'user_data_dir': str(Path(root) / 'edge-first'), 'enabled': True},
                {'user_id': 'second', 'name': '账号二', 'cdp_port': 9400,
                 'user_data_dir': str(Path(root) / 'edge-second'), 'enabled': True},
            ])
            service = scan.ScanService.__new__(scan.ScanService)
            service.accounts_path = accounts_path
            service.upload_project = Path(root)

            with self.assertRaisesRegex(RuntimeError, '重复 cdp_port'):
                service.accounts()

    def enrollment_service(self, root, identities):
        service = scan.ScanService.__new__(scan.ScanService)
        service.lock = threading.RLock()
        service.jobs = {}
        service.workers = SimpleNamespace(submit=lambda *args: None)
        service.accounts_path = Path(root) / 'accounts.json'
        scan.atomic_write_json(service.accounts_path, [])
        service.accounts = lambda: []
        service.stopping = threading.Event()
        service.wait_seconds = 1
        service.poll_seconds = 0.001
        values = iter(identities)
        def profile(browser):
            uid, account_id = next(values)
            return {"user_id": uid, "account_id": account_id, "nickname": "已验证账号", "followers": 123, "collected_at": scan.now_iso()}
        service.verifier = SimpleNamespace(profile=profile)
        def launch(account, **kwargs):
            account.profile.mkdir(parents=True, exist_ok=True)
            (account.profile / 'Local State').write_text('{}', encoding='utf-8')
            cookies = account.profile / 'Default' / 'Network' / 'Cookies'
            cookies.parent.mkdir(parents=True, exist_ok=True)
            cookies.write_bytes(b'cookie')
            (account.profile / 'Default' / 'Preferences').write_text('cache', encoding='utf-8')
            return SimpleNamespace(close=lambda: None, shutdown=lambda: None, is_connected=True)
        service.launch = launch
        service._bring_to_front = lambda *a: None
        service._callback = lambda *a: None
        return service

    def test_new_scan_registers_only_after_reopen(self):
        with tempfile.TemporaryDirectory() as root:
            service = self.enrollment_service(root, [('uid', 'account'), ('uid', 'account')])
            job = service.create_enrollment('account', str(scan.uuid.uuid4()), root)
            self.assertEqual(scan.read_json(service.accounts_path), [])
            service._run_enrollment(job.id)
            self.assertEqual(job.state, 'succeeded')
            self.assertEqual(job.verified_account_id, 'account')
            self.assertEqual(job.account_profile['nickname'], '已验证账号')
            self.assertEqual(job.account_profile['followers'], 123)
            self.assertEqual(scan.read_json(service.accounts_path), [])
            self.assertTrue((Path(job.profile_path) / 'Local State').is_file())
            self.assertTrue((Path(job.profile_path) / 'Default' / 'Network' / 'Cookies').is_file())
            self.assertTrue((Path(job.profile_path) / 'Default' / 'Preferences').is_file())
            service.commit_enrollment(job.id, 'account', 'uid')
            self.assertEqual(scan.read_json(service.accounts_path)[0]['user_id'], 'uid')
            self.assertEqual(scan.read_json(service.accounts_path)[0]['name'], '已验证账号')

    def test_reauthorization_replaces_wrong_uid_only_after_commit(self):
        with tempfile.TemporaryDirectory() as root:
            service = self.enrollment_service(root, [('new-uid', 'account'), ('new-uid', 'account')])
            old = Path(root) / 'edge-old'
            old.mkdir()
            (old / 'marker').write_text('old', encoding='utf-8')
            scan.atomic_write_json(service.accounts_path, [{'account_id': 'account', 'user_id': 'wrong-uid', 'cdp_port': 9400, 'user_data_dir': str(old)}])
            job = service.create_enrollment('account', str(scan.uuid.uuid4()), root)
            service._run_enrollment(job.id)
            self.assertEqual(job.state, 'succeeded')
            self.assertTrue(old.exists())
            self.assertEqual(scan.read_json(service.accounts_path)[0]['user_id'], 'wrong-uid')
            service.commit_enrollment(job.id, 'account', 'new-uid')
            row = scan.read_json(service.accounts_path)[0]
            self.assertEqual((row['account_id'], row['user_id'], row['cdp_port']), ('account', 'new-uid', 9400))
            self.assertEqual(row['user_data_dir'], job.profile_path)
            self.assertTrue(old.exists())
            self.assertTrue((old / 'marker').is_file())
            self.assertFalse(job.cleanup_pending)

    def test_duplicate_identity_cannot_replace_other_account(self):
        with tempfile.TemporaryDirectory() as root:
            service = self.enrollment_service(root, [('shared-uid', 'target'), ('shared-uid', 'target')])
            other = Path(root) / 'edge-other'
            other.mkdir()
            rows = [{'account_id': 'other', 'user_id': 'shared-uid', 'cdp_port': 9400, 'user_data_dir': str(other)}]
            scan.atomic_write_json(service.accounts_path, rows)
            job = service.create_enrollment('target', str(scan.uuid.uuid4()), root)
            service._run_enrollment(job.id)
            with self.assertRaisesRegex(scan.ApiError, '其他账号'):
                service.commit_enrollment(job.id, 'target', 'shared-uid')
            self.assertEqual(scan.read_json(service.accounts_path), rows)
            self.assertTrue(other.exists())

    def test_new_enrollment_allocates_port_and_uses_account_profile_directory(self):
        with tempfile.TemporaryDirectory() as root:
            service = self.enrollment_service(root, [])
            first = service.create_enrollment('account', str(scan.uuid.uuid4()), root)
            self.assertGreaterEqual(first.cdp_port, scan.FIRST_CDP_PORT)
            self.assertEqual(Path(first.profile_path).parent, Path(root).resolve())
            self.assertEqual(Path(first.profile_path).name, 'edge-' + first.id)
            self.assertEqual(first.state, 'queued')

    def test_profile_uses_real_fields_and_excludes_private_values(self):
        verifier = scan.LoginVerifier(Path('.'))
        verifier.verify = lambda browser: 'uid'
        browser = SimpleNamespace(cookie_dict=lambda: {})
        payload = {'status_code': 0, 'user_profile': {'unique_id': 'account', 'nick_name': '真实名称', 'avatar_url': 'https://example.test/avatar.jpg', 'follower_count': 158987, 'following_count': 0, 'total_favorited': 918908, 'signature': '简介', 'mobile': 'private', 'secret_id': 'private'}}
        response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)
        with patch.object(scan.requests, 'get', return_value=response):
            profile = verifier.profile(browser)
        self.assertEqual(profile['nickname'], '真实名称')
        self.assertEqual(profile['followers'], 158987)
        self.assertEqual(profile['following_count'], 0)
        self.assertNotIn('mobile', profile)
        self.assertNotIn('secret_id', profile)

    def test_reauthorization_captures_profile_after_restore(self):
        with tempfile.TemporaryDirectory() as root:
            service = self.enrollment_service(root, [])
            service.config = {}
            service.account_locks = {}
            service.active_by_account = {}
            service.find_account = lambda _: scan.Account('uid', 'old', 'uid', 9400, Path(root), True)
            service.verifier = SimpleNamespace(verify=lambda browser: 'uid', profile=lambda browser, verified_uid: {'account_id': 'account', 'user_id': verified_uid, 'nickname': '新名称'})
            job = scan.ScanJob('job', 'uid', 'old', 'uid')
            service.jobs[job.id] = job
            service._run_job(job.id)
            self.assertEqual(job.state, 'succeeded')
            self.assertEqual(job.account_profile['nickname'], '新名称')

    def test_wrong_scan_or_restore_does_not_register(self):
        for identities in [[('uid', 'wrong')], [('uid', 'account'), ('other', 'account')]]:
            with tempfile.TemporaryDirectory() as root:
                service = self.enrollment_service(root, identities)
                job = service.create_enrollment('account', str(scan.uuid.uuid4()), root)
                service._run_enrollment(job.id)
                self.assertEqual(job.state, 'failed')
                self.assertEqual(scan.read_json(service.accounts_path), [])

    def test_closed_enrollment_browser_releases_job_for_retry(self):
        with tempfile.TemporaryDirectory() as root:
            service = self.enrollment_service(root, [])
            service.launch = lambda *args, **kwargs: SimpleNamespace(close=lambda: None, shutdown=lambda: None, is_connected=False)
            first = service.create_enrollment('account', str(scan.uuid.uuid4()), root)
            service._run_enrollment(first.id)
            self.assertEqual((first.state, first.error_code), ('failed', 'browser_closed'))
            second = service.create_enrollment('account', str(scan.uuid.uuid4()), root)
            self.assertNotEqual(first.id, second.id)
            self.assertEqual(second.state, 'queued')

    def test_closed_reauthorization_browser_releases_job(self):
        with tempfile.TemporaryDirectory() as root:
            service = self.enrollment_service(root, [])
            service.launch = lambda *args, **kwargs: SimpleNamespace(close=lambda: None, shutdown=lambda: None, is_connected=False)
            service.config = {}
            service.account_locks = {}
            service.active_by_account = {'uid': 'job'}
            service.find_account = lambda _: scan.Account('uid', 'old', 'uid', 9400, Path(root), True)
            job = scan.ScanJob('job', 'uid', 'old', 'uid')
            service.jobs[job.id] = job
            service._run_job(job.id)
            self.assertEqual((job.state, job.error_code), ('failed', 'browser_closed'))
            self.assertNotIn('uid', service.active_by_account)

    def test_profile_root_is_snapshotted_per_job(self):
        service = scan.ScanService.__new__(scan.ScanService)
        service.lock = threading.RLock()
        service.jobs = {}
        service.active_by_account = {}
        service.idempotency = {}
        service.workers = SimpleNamespace(submit=lambda *args: None)
        service.find_account = lambda _: scan.Account("uid", "name", "uid", 9274, Path("D:/old/edge-9274"), True)
        with tempfile.TemporaryDirectory() as root:
            job = service.create_job("uid", "request-1", root)
            self.assertEqual(Path(job.profile_path), Path(root).resolve() / "edge-9274")
            self.assertEqual(service.create_job("uid", "request-1", root).id, job.id)
            self.assertEqual(job.state, "queued")

    def test_json_headers_and_auth(self):
        service = SimpleNamespace(config={"api_token": "test"}, allowed_origins=set(), allow_origins=set())
        server = ThreadingHTTPServer(("127.0.0.1", 0), scan.create_handler(service))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            denied = requests.get(url + "/health", timeout=5)
            self.assertEqual(denied.status_code, 401)
            self.assertFalse(denied.json()["ok"])
            response = requests.get(url + "/health", headers={"Authorization": "Bearer test"}, timeout=5)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["ok"])
            self.assertEqual(int(response.headers["Content-Length"]), len(response.content))
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=5)

    def test_legacy_scan_endpoint_uses_new_enrollment(self):
        with tempfile.TemporaryDirectory() as root:
            accounts = Path(root) / 'accounts.json'
            scan.atomic_write_json(accounts, [{'account_id': 'account', 'user_id': 'old-uid'}])
            calls = []
            def create(account_id, request_id, profile_root):
                calls.append((account_id, request_id, profile_root))
                return scan.ScanJob(request_id, 'enroll:' + request_id, 'account', '', mode='enroll', business_account_id=account_id)
            service = SimpleNamespace(config={'api_token': 'test'}, allowed_origins=set(), allow_origins=set(),
                                      accounts_path=accounts, create_enrollment=create)
            server = ThreadingHTTPServer(('127.0.0.1', 0), scan.create_handler(service))
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            request_id = str(scan.uuid.uuid4())
            try:
                response = requests.post(f'http://127.0.0.1:{server.server_port}/api/login/scan',
                                         headers={'Authorization': 'Bearer test'},
                                         json={'account_id': 'old-uid', 'idempotency_key': request_id,
                                               'profile_root': root}, timeout=5)
                self.assertEqual(response.status_code, 202)
                self.assertEqual(response.json()['job']['mode'], 'enroll')
                self.assertEqual(calls, [('account', request_id, root)])
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=5)

if __name__ == "__main__":
    unittest.main()
