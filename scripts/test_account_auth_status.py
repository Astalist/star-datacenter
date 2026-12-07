"""No real platform calls: auth failures propagate, network failures do not log out."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
import report_upload_status as transport
from account_auth_status import AuthFailureReporter, is_auth_failure, confirm_active_profile_failure
from collect_star_drama_live import Client, CollectionError, profile_cookies, scan_module


class AuthStatusTests(unittest.TestCase):
    def test_idle_profile_cookie_collection_uses_playwright_without_a_port(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / 'edge-account'
            profile.mkdir()
            config = Path(directory) / 'scan-config.json'
            config.write_text('{"edge_path":"msedge.exe"}', encoding='utf-8')
            browser = Mock()
            browser.cookie_dict.return_value = {'sessionid': 'test'}
            lease = Mock()
            profile_lease = Mock()
            profile_lease.acquire.return_value = lease
            scan = SimpleNamespace(
                ProfileLease=Mock(return_value=profile_lease),
                find_edge=Mock(return_value=Path('msedge.exe')),
                BrowserSession=Mock(return_value=browser),
            )
            account = {'profile_path': str(profile)}
            with (patch('collect_star_drama_live.SCAN_CONFIG', config),
                  patch('collect_star_drama_live.creator_processes', return_value=[])):
                cookies = profile_cookies(account, scan)

        self.assertEqual(cookies, {'sessionid': 'test'})
        scan.BrowserSession.assert_called_once_with(profile.resolve(), headless=True)
        browser.navigate_creator.assert_called_once()
        browser.close.assert_called_once()
        lease.release.assert_called_once()

    def test_only_confirmed_auth_failures_mark_offline(self):
        for code in ['account_http_200_status_8', 'works_http_200_status_8',
                     'tasks_http_200_status_8', 'metrics_http_401_status_None', 'star_login_http_200_status_8',
                     'orders_http_200_status_11001', 'creator_session_missing',
                     'profile_has_no_douyin_cookies', 'account_identity_mismatch']:
            self.assertTrue(is_auth_failure(CollectionError(code)), code)
        for code in ['tasks_http_200_status_7', 'orders_http_200_status_1',
                     'works_http_429_status_8', 'account_ReadTimeout',
                     'star_session_refresh_transport', 'star_session_refresh_rejected',
                     'profile_in_use', 'profile_missing']:
            self.assertFalse(is_auth_failure(CollectionError(code)), code)

    def test_failure_uses_shared_endpoint_once_per_credential_snapshot(self):
        reporter = AuthFailureReporter({'account_id':'123', 'expected_user_id':'456', 'profile_revision':7})
        with patch('account_auth_status.status_client.report',return_value=True) as report:
            reporter.failed(CollectionError('account_http_200_status_8'))
            reporter.failed(CollectionError('works_http_200_status_8'))
            self.assertEqual(report.call_count,1)
            self.assertEqual(report.call_args.kwargs['source'],'collector')
            self.assertEqual(report.call_args.kwargs['profile_revision'],7)
            self.assertEqual(report.call_args.kwargs['observed_at'],reporter.observed_at)

    def test_http_client_reports_before_raising(self):
        auth=Mock()
        response=Mock(status_code=200,json=Mock(return_value={'status_code':8}))
        session=Mock(headers={},get=Mock(return_value=response))
        args=SimpleNamespace(timeout=1,max_requests_per_account=10)
        with patch('collect_star_drama_live.requests.Session',return_value=session):
            client=Client({},Mock(),args,auth=auth)
            with self.assertRaisesRegex(CollectionError,'account_http_200_status_8'):
                client.get('account')
        self.assertEqual(auth.failed.call_count,1)
        self.assertEqual(session.get.call_count,1)

    def test_offline_delivery_is_durable_and_keeps_original_identity(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(transport,'OUTBOX',Path(directory)):
            with patch.object(transport,'_send',side_effect=requests.ConnectionError):
                self.assertFalse(transport.report('123','auth_invalid','test',source='collector',
                    profile_revision=7,expected_user_id='456',observed_at='2026-11-17T10:00:00+00:00'))
            saved=json.loads(next(Path(directory).glob('*.json')).read_text(encoding='utf-8'))
            with patch.object(transport,'_send') as send:
                self.assertEqual(transport.flush(),1)
                self.assertEqual(send.call_args.args[0],saved)
                self.assertFalse(list(Path(directory).glob('*.json')))

    def test_standalone_verification_distinguishes_expiry_from_business_error(self):
        scan=scan_module()
        verifier=scan.LoginVerifier(Path('.'))
        browser=Mock(cookie_dict=Mock(return_value={}))
        for status,expected in [(8,'not_logged_in'),(7,'profile_unavailable')]:
            response=Mock(json=Mock(return_value={'status_code':status}))
            with patch.object(scan.requests,'get',return_value=response):
                with self.assertRaises(scan.ApiError) as error:
                    verifier.profile(browser,verified_uid='456')
                self.assertEqual(error.exception.code,expected)

    def test_sts_expiry_is_reported_as_auth_not_transport(self):
        scan=scan_module()
        verifier=scan.LoginVerifier(Path('.'))
        browser=Mock(cookie_dict=Mock(return_value={'sessionid':'test-only'}))
        with patch.object(verifier,'get_sts',side_effect=RuntimeError("STS failed: {'status_code': 8}")):
            with self.assertRaises(scan.ApiError) as error:
                verifier.verify(browser)
            self.assertEqual(error.exception.code,'not_logged_in')

    def test_legacy_cookie_error_does_not_log_out_valid_current_profile(self):
        account={'account_id':'123','expected_user_id':'456','profile_revision':7}
        client=Mock(get=Mock(return_value={'user_profile':{'unique_id':'123'}}))
        with patch.multiple('collect_star_drama_live',db_connect=Mock(return_value=Mock()),
                accounts_for_run=Mock(return_value=([account],1)),profile_cookies=Mock(return_value={}),
                scan_module=Mock(),Client=Mock(return_value=client)), \
                patch('account_auth_status.AuthFailureReporter') as reporter:
            confirm_active_profile_failure('123')
            reporter.return_value.failed.assert_not_called()
            client.get.side_effect=CollectionError('account_http_200_status_8')
            confirm_active_profile_failure('123')
            self.assertEqual(reporter.return_value.failed.call_count,1)


if __name__=='__main__':
    unittest.main()
