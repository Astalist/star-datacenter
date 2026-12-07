"""Compatibility entry point for the native datacenter group uploader."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import report_upload_status as status_client
from media_tools import configure_media_tools
from upload_runtime import select_group


def configure_environment():
    envfile = ROOT / ".env.local"
    if envfile.is_file():
        for line in envfile.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() in {"UPLOAD_STATUS_TOKEN", "DATACENTER_URL"}:
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    if not os.environ.get("UPLOAD_STATUS_TOKEN"):
        raise RuntimeError("缺少 UPLOAD_STATUS_TOKEN，请检查中台本机配置")


def json_object(response, operation):
    try:
        payload = response.json()
    except ValueError as error:
        content_type = response.headers.get("Content-Type", "unknown")
        length = len(getattr(response, "content", b"") or b"")
        raise RuntimeError(
            f"{operation} 返回非 JSON：HTTP {response.status_code}，"
            f"Content-Type={content_type}，响应长度={length}"
        ) from error
    if not isinstance(payload, dict):
        raise RuntimeError(f"{operation} 返回格式错误")
    return payload


def scan_module():
    name = "_datacenter_scan_service"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / "services/scan/scan_service.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def manifest(group=None):
    url = os.environ.get("DATACENTER_URL", "http://127.0.0.1:3000").rstrip("/")
    response = requests.get(
        url + "/api/upload/accounts",
        headers={"Authorization": "Bearer " + os.environ["UPLOAD_STATUS_TOKEN"]},
        timeout=20,
    )
    payload = json_object(response, "中台账号清单")
    if not response.ok or not payload.get("ok") or not isinstance(payload.get("accounts"), list):
        raise RuntimeError(payload.get("error", "读取中台账号清单失败"))
    rows = payload["accounts"]
    if group:
        exact = [row for row in rows if (row.get("group") or {}).get("id") == group]
        rows = exact or [row for row in rows if (row.get("group") or {}).get("name") == group]
    profiles = set()
    folders = {}
    for row in rows:
        group_info = row.get("group") or {}
        root = Path(group_info.get("profileRoot") or payload.get("profileRoot") or ".").resolve()
        profile = Path(row["profilePath"]).resolve() if row.get("profilePath") else None
        if profile and profile.parent != root:
            row.update(ready=False, reason="登录态目录不在中台为账号分配的目录下")
            profile = None
        if profile and row.get("status") == "online" and row.get("ready"):
            if str(profile).casefold() in profiles:
                raise RuntimeError("本组账号的登录态目录重复")
            profiles.add(str(profile).casefold())
        row["profileExists"] = bool(profile and profile.is_dir())
        folder = group_info.get("folder")
        if folder not in folders:
            folders[folder] = bool(folder and Path(folder).is_dir())
        row["folderExists"] = folders[folder]
    return rows


def classify_failure(error):
    code = getattr(error, "code", "")
    if code in {"profile_busy", "browser_busy", "port_in_use", "account_not_ready", "upload_paused"}:
        return None
    message = str(error).lower()
    if "上传已暂停" in message:
        return None
    response = getattr(error, "response", None)
    if (getattr(response, "status_code", None) == 429 or
            any(marker in message for marker in (
                "too many requests", "rate limit", "请求过于频繁", "操作频繁", "限流"
            ))):
        return "rate_limited"
    if code == "not_logged_in" or any(marker in message for marker in (
        "login_required", "请先登录", "用户未登录", "登录失效", "登录/注册",
        "验证码登录", "账号身份不匹配", "status_code': 8", '"status_code": 8',
    )):
        return "auth_invalid"
    return "upload_error"


def emit_status(account, event, uid=None, source="uploader"):
    if not event:
        return False
    messages = {
        "auth_invalid": "上传验证发现登录态失效",
        "auth_verified": "上传器验证账号身份与登录态通过",
        "rate_limited": "上传流程遇到平台限流",
        "upload_error": "上传流程发生异常，请查看本组本地日志",
    }
    try:
        return status_client.report(
            account["account_id"], event, messages[event], verified_user_id=uid,
            source=source, profile_revision=account.get("_dc_profile_revision"),
            expected_user_id=account.get("user_id"),
        )
    except Exception:
        return False


def verify_logins(rows):
    scan = scan_module()
    service = scan.ScanService(ROOT / "services/scan/config.json")
    try:
        for row in rows:
            if (not row.get("profileExists") or row["status"] in {"offline", "paused"}
                    or row.get("group", {}).get("systemType") == "offline"):
                print(json.dumps({"account": row["name"], "verified": False,
                                  "reason": "账号未授权或登录态目录不可用"}, ensure_ascii=False))
                continue
            account = scan.Account(
                row["expectedUserId"], row["name"], row["expectedUserId"],
                int(row.get("port") or 0), Path(row["profilePath"]), True,
            )
            lease = scan.ProfileLease(account.profile)
            browser = None
            try:
                lease.acquire()
                browser = service.launch(account)
                profile = service.verifier.profile(browser)
                if profile["user_id"] != row["expectedUserId"] or profile["account_id"] != row["accountId"]:
                    raise RuntimeError("浏览器登录身份与中台登记不一致")
                emit_status(
                    {"account_id": row["accountId"], "user_id": row["expectedUserId"],
                     "_dc_profile_revision": row["profileRevision"]},
                    "auth_verified", profile["user_id"], source="verifier",
                )
                print(json.dumps({"account": profile["nickname"], "verified": True}, ensure_ascii=False))
            except Exception as error:
                if classify_failure(error) == "auth_invalid":
                    emit_status(
                        {"account_id": row["accountId"], "user_id": row["expectedUserId"],
                         "_dc_profile_revision": row["profileRevision"]},
                        "auth_invalid", source="verifier",
                    )
                print(json.dumps({"account": row["name"], "verified": False,
                                  "reason": getattr(error, "code", type(error).__name__)}, ensure_ascii=False))
            finally:
                try:
                    if browser is not None:
                        browser.shutdown()
                finally:
                    lease.release()
    finally:
        service.workers.shutdown(wait=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只核对账号、登录态和分组目录")
    parser.add_argument("--verify-login", action="store_true", help="核验登录态，不接稿、不发布")
    parser.add_argument("--dry", action="store_true", help="扫描并预览本地素材，不启动 Edge")
    parser.add_argument("--run", action="store_true", help="启动指定分组的本地调度器")
    parser.add_argument("--group", help="填写分组 ID 或完整名称")
    parser.add_argument("--control-id", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if (args.run or args.dry) and not args.group:
        parser.error("运行或预览分组时必须提供 --group")

    configure_environment()
    rows = manifest(args.group)
    if args.group:
        rows = select_group(rows, args.group)
    if not rows:
        raise RuntimeError("没有符合条件的已绑定账号")

    if args.check or not (args.verify_login or args.dry or args.run):
        print(json.dumps([{
            "accountId": row["accountId"], "name": row["name"],
            "profile": row.get("profilePath"), "profileExists": row["profileExists"],
            "group": row["group"], "folderExists": row["folderExists"],
            "canUpload": bool(row.get("ready") and row["profileExists"] and row["folderExists"]),
            "reason": row.get("reason") or ("" if row["folderExists"] else "取片目录不可用"),
        } for row in rows], ensure_ascii=False, indent=2))
        return

    if args.verify_login:
        status_client.flush()
        return verify_logins(rows)
    if args.run and not args.control_id:
        base = os.environ.get("DATACENTER_URL", "http://127.0.0.1:3000").rstrip("/")
        response = requests.post(
            base + "/api/groups", json={"action": "start", "groupId": rows[0]["group"]["id"]},
            headers={"Origin": base}, timeout=20,
        )
        payload = json_object(response, "分组启动请求")
        if not response.ok or not payload.get("ok"):
            raise RuntimeError(payload.get("error", "无法提交本组启动请求"))
        print("本组启动请求已提交，请在分组卡片查看进度")
        return
    if args.run:
        sys.path.insert(0, str(ROOT / "services/group-uploader"))
        from group_upload import main as group_upload_main
        command = ["--group", rows[0]["group"]["id"]]
        if args.control_id:
            command.extend(["--control-id", args.control_id])
        return group_upload_main(command)
    if args.dry:
        configure_media_tools()
        sys.path.insert(0, str(ROOT / "services/group-uploader"))
        from group_upload import preview_group
        return preview_group(rows[0]["group"])
    raise RuntimeError("没有匹配的中台本地上传操作")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("[中台分组上传] " + str(error), file=sys.stderr)
        raise SystemExit(1)

