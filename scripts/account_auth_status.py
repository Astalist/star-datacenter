"""Report confirmed authorization failures without treating transport errors as logout."""
import re
import threading
from datetime import datetime, timezone

import report_upload_status as status_client


def is_auth_failure(error):
    code = str(error)
    return code in {
        'profile_has_no_douyin_cookies', 'creator_session_missing',
        'account_identity_mismatch', 'work_identity_mismatch', 'metrics_identity_mismatch',
    } or bool(re.fullmatch(r'(account|works|tasks|orders|metrics|star_login)_http_(200_status_8|401_status_\S+)', code)) \
        or code == 'orders_http_200_status_11001'


class AuthFailureReporter:
    def __init__(self, account):
        self.account = account
        # Date the observation by the credential snapshot, not by a delayed callback.
        self.observed_at = datetime.now(timezone.utc).isoformat()
        self.reported = False
        self.lock = threading.Lock()

    def failed(self, error):
        if not is_auth_failure(error):
            return False
        with self.lock:
            if self.reported:
                return True
            delivered = status_client.report(self.account['account_id'], 'auth_invalid',
                '数据采集验证发现登录态失效，请重新扫码授权', source='collector',
                profile_revision=self.account['profile_revision'],
                expected_user_id=self.account['expected_user_id'], observed_at=self.observed_at)
            self.reported = True
            if not delivered:
                print('[账号状态] 登录失效事件已保存，等待中台恢复后补发', flush=True)
        return True


def confirm_active_profile_failure(account_id):
    """Legacy source cookies may be stale while the current scanned profile is valid.

    Recheck the active binding before attributing a legacy credential failure to
    the dashboard account. No source credentials are copied into its profile.
    """
    from types import SimpleNamespace
    from collect_star_drama_live import (db_connect, accounts_for_run, Client, Pacer,
        profile_cookies, scan_module)
    db, client = None, None
    try:
        db = db_connect()
        accounts, _ = accounts_for_run(db, {str(account_id)})
        account = accounts[0]
        auth = AuthFailureReporter(account)
        try:
            client = Client(profile_cookies(account, scan_module()), Pacer(.1),
                SimpleNamespace(timeout=15, max_requests_per_account=10), auth=auth)
            body = client.get('account')
            if str((body.get('user_profile') or {}).get('unique_id') or '') != str(account_id):
                auth.failed('account_identity_mismatch')
        except Exception as error:
            auth.failed(error)
    except Exception:
        print('[账号状态] 原始采集未能核验当前绑定，已保留原始采集错误记录', flush=True)
    finally:
        if client:
            client.close()
        if db:
            db.close()
