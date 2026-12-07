"""上传、采集和登录校验共用的状态上报客户端。

环境变量 DATACENTER_URL / UPLOAD_STATUS_TOKEN。失败事件保存在本地 outbox，
下次启动调用 flush() 重试；event_id 和 observed_at 不变，避免重复或旧事件覆盖。
"""
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
import requests

OUTBOX = Path(os.environ.get("UPLOAD_STATUS_OUTBOX", str(Path(__file__).resolve().parent.parent / ".tools" / "upload-status-outbox")))

def load_runtime_settings():
    """上传器在一批任务开始前读取；登录态根目录变更从下一批生效。"""
    token = os.environ.get("UPLOAD_STATUS_TOKEN")
    if not token:
        raise RuntimeError("请配置 UPLOAD_STATUS_TOKEN")
    url = os.environ.get("DATACENTER_URL", "http://127.0.0.1:3000").rstrip("/")
    response = requests.get(url + "/api/settings/runtime", headers={"Authorization": "Bearer " + token}, timeout=15)
    response.raise_for_status()
    return response.json()["settings"]

def login_profile(account_profile, settings):
    """与扫码服务相同：根目录 + accounts.json 原 user_data_dir 的末级目录名。"""
    root = settings.get("loginProfileRoot", "")
    if not root or not Path(root).is_absolute():
        raise RuntimeError("请在中台其他设置中配置登录态绝对目录")
    folder = Path(account_profile).name
    target = (Path(root) / folder).resolve()
    if not folder or target.parent != Path(root).resolve():
        raise ValueError("无效账号目录")
    return target

def _send(payload):
    token = os.environ.get("UPLOAD_STATUS_TOKEN")
    if not token:
        raise RuntimeError("请配置 UPLOAD_STATUS_TOKEN")
    url = os.environ.get("DATACENTER_URL", "http://127.0.0.1:3000").rstrip("/")
    response = requests.post(url + "/api/accounts/status-events", json=payload,
                             headers={"Authorization": "Bearer " + token}, timeout=15)
    response.raise_for_status()
    if not response.json().get("ok"):
        raise RuntimeError("中台未接受状态事件")

def report(account_id, event, message="", verified_user_id=None, *, source="uploader",
           profile_revision=None, expected_user_id=None, observed_at=None):
    """event: auth_invalid / rate_limited / upload_error / paused / auth_verified.
    auth_verified 必须先验证真实身份，传 verified_user_id；Cookie 存在本身不算验证。
    message 只传简短原因，禁止包含 Cookie、Token、原始响应。
    返回 True 表示发送成功，False 表示已留在 outbox 等待重试。
    """
    if event not in {"auth_invalid", "rate_limited", "upload_error", "paused", "auth_verified"}:
        raise ValueError("未知状态事件")
    if event == "auth_verified" and not verified_user_id:
        raise ValueError("验证成功事件必须包含 verified_user_id")
    payload = dict(event_id=uuid.uuid4().hex, account_id=str(account_id), event=event, source=source,
                   observed_at=observed_at or datetime.now(timezone.utc).isoformat(), message=message[:500])
    if profile_revision is not None:
        payload['profile_revision'] = profile_revision
    if expected_user_id is not None:
        payload['expected_user_id'] = str(expected_user_id)
    if verified_user_id is not None:
        payload["verified_user_id"] = str(verified_user_id)
    OUTBOX.mkdir(parents=True, exist_ok=True)
    path = OUTBOX / (payload["event_id"] + ".json")
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    try:
        _send(payload)
        path.unlink(missing_ok=True)
        return True
    except (requests.RequestException, RuntimeError):
        return False

def flush():
    sent = 0
    for path in sorted(OUTBOX.glob("*.json")):
        try:
            _send(json.loads(path.read_text(encoding="utf-8")))
            path.unlink(missing_ok=True)
            sent += 1
        except (requests.RequestException, RuntimeError):
            continue
    return sent

if __name__ == "__main__":
    print(f"已补发 {flush()} 条状态事件")
