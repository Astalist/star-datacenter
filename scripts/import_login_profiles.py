"""Import existing Douyin Edge profiles into an account upload group.

The default mode verifies identities and prints a plan. Pass --apply to copy,
verify, register, and activate profiles while keeping the source directories.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymysql
import psutil
import requests

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
SCAN_DIR = ROOT / "services" / "scan"
UPLOAD_DIR = ROOT / "services" / "group-uploader"
STATE_DIR = ROOT / ".tools" / "group-control" / "profile-imports"
REGISTRY_PATH = SCAN_DIR / "accounts.json"
CONFIG_PATH = SCAN_DIR / "config.json"

sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(UPLOAD_DIR))
sys.path.insert(0, str(SCAN_DIR))

import scan_service as scan  # noqa: E402
from profile_storage import atomic_json, checked_profile, registry_lock, signature  # noqa: E402
from upload_runtime import FileLease  # noqa: E402

TRANSIENT_ROOT_FILES = {
    "SingletonCookie",
    "SingletonLock",
    "SingletonSocket",
    "DevToolsActivePort",
}


class ImportErrorWithMessage(Exception):
    pass


def load_environment() -> None:
    env_file = ROOT / ".env.local"
    if not env_file.is_file():
        raise ImportErrorWithMessage("找不到 .env.local，无法连接中台数据库")
    needed = {
        "MYSQL_HOST",
        "MYSQL_PORT",
        "MYSQL_USER",
        "MYSQL_PASSWORD",
        "MYSQL_DATABASE",
    }
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() in needed:
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    missing = sorted(key for key in needed if not os.environ.get(key))
    if missing:
        raise ImportErrorWithMessage(".env.local 缺少数据库设置：" + ", ".join(missing))


def connect_database():
    return pymysql.connect(
        host=os.environ["MYSQL_HOST"],
        port=int(os.environ["MYSQL_PORT"]),
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.environ["MYSQL_DATABASE"],
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
        connect_timeout=10,
        read_timeout=30,
        write_timeout=30,
    )


def read_registry() -> list[dict[str, Any]]:
    if not REGISTRY_PATH.exists() or not REGISTRY_PATH.read_text(encoding="utf-8-sig").strip():
        return []
    try:
        rows = json.loads(REGISTRY_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ImportErrorWithMessage(f"扫码服务账号登记文件不是有效 JSON：{REGISTRY_PATH}") from error
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ImportErrorWithMessage("扫码服务账号登记文件必须是 JSON 数组")
    return rows


def read_registry_locked() -> list[dict[str, Any]]:
    with registry_lock(REGISTRY_PATH):
        return read_registry()


def load_manifest(path: Path | None, profiles: list[str]) -> list[Path]:
    values: list[Any] = list(profiles)
    if path:
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as error:
            raise ImportErrorWithMessage(f"无法读取导入清单：{path}") from error
        if isinstance(payload, dict):
            manifest_profiles = payload.get("profiles", [])
            if not isinstance(manifest_profiles, list):
                raise ImportErrorWithMessage("清单中的 profiles 必须是数组")
            values.extend(manifest_profiles)
        elif isinstance(payload, list):
            values.extend(payload)
        else:
            raise ImportErrorWithMessage("清单必须是数组或包含 profiles 数组的 JSON 对象")
    if not values:
        raise ImportErrorWithMessage("请用 --profile 或 --manifest 指定现成登录态目录")
    if len(values) > 500:
        raise ImportErrorWithMessage("单次最多导入 500 个登录态")

    result = []
    seen = set()
    for item in values:
        if isinstance(item, str):
            value = item
        elif isinstance(item, dict):
            value = next((item.get(key) for key in ("path", "profile_path", "profile") if item.get(key)), None)
        else:
            value = None
        if not isinstance(value, str) or not value.strip():
            raise ImportErrorWithMessage("每个导入项必须是目录路径，或包含 path/profile_path 的对象")
        profile = checked_profile(Path(value.strip()))
        validate_profile_files(profile)
        key = os.path.normcase(str(profile))
        if key in seen:
            raise ImportErrorWithMessage(f"清单中重复指定了登录态目录：{profile}")
        seen.add(key)
        result.append(profile)
    return result


def choose_group(connection, selector: str, *, allow_running: bool = False) -> dict[str, Any]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id,group_key,name,profile_root,folder,system_type,deleted,desired_running,run_state "
            "FROM account_upload_group WHERE deleted=0 AND (group_key=%s OR name=%s) ORDER BY id",
            (selector, selector),
        )
        rows = cursor.fetchall()
    if not rows:
        raise ImportErrorWithMessage(f"找不到目标分组：{selector}")
    if len(rows) > 1:
        raise ImportErrorWithMessage(f"分组名称不唯一，请改用 group_key：{selector}")
    group = rows[0]
    if group.get("system_type") == "offline":
        raise ImportErrorWithMessage("不能将登录态导入掉线分组")
    if active_group(group) and not allow_running:
        raise ImportErrorWithMessage(f"请先暂停目标分组：{group['name']}")
    root_value = str(group.get("profile_root") or "").strip()
    root = Path(root_value)
    if not root_value or not root.is_absolute():
        raise ImportErrorWithMessage("目标分组没有有效的绝对登录态目录")
    folder = Path(str(group.get("folder") or ""))
    if not folder.is_absolute() or not folder.is_dir():
        raise ImportErrorWithMessage(f"目标分组取片目录不存在或不可访问：{folder}")
    group["profile_root"] = str(root.resolve())
    return group


def active_group(group: dict[str, Any]) -> bool:
    return bool(int(group.get("desired_running") or 0)) or group.get("run_state") in {
        "starting",
        "running",
        "pausing",
    }


def profile_has_links(profile: Path) -> bool:
    for current, directories, files in os.walk(profile, followlinks=False):
        base = Path(current)
        for name in directories + files:
            candidate = base / name
            if base == profile and name in TRANSIENT_ROOT_FILES and candidate.is_symlink():
                continue
            if candidate.is_symlink() or (hasattr(candidate, "is_junction") and candidate.is_junction()):
                return True
    return False


def validate_profile_files(profile: Path) -> None:
    if not profile.is_dir():
        raise ImportErrorWithMessage(f"登录态目录不存在：{profile}")
    cookies = (profile / "Default" / "Network" / "Cookies", profile / "Default" / "Cookies")
    if not (profile / "Local State").is_file() or not any(path.is_file() for path in cookies):
        raise ImportErrorWithMessage(f"目录缺少 Edge 登录态文件：{profile}")
    if profile_has_links(profile):
        raise ImportErrorWithMessage(f"目录含有链接或联接点，拒绝导入：{profile}")


def profile_file_signature(profile: Path) -> dict[str, int]:
    return {
        name: size
        for name, size in signature(profile).items()
        if Path(name).parts[0] not in TRANSIENT_ROOT_FILES
    }


def verify_identity(profile: Path, edge_path: Path, reserved_ports: set[int]) -> dict[str, Any]:
    validate_profile_files(profile)
    if scan._browser_uses_profile(profile):
        raise ImportErrorWithMessage(f"登录态正在被 Edge 使用，请先由你手动关闭对应浏览器：{profile}")

    lease = scan.ProfileLease(profile).acquire()
    browser = None
    try:
        if scan._browser_uses_profile(profile):
            raise ImportErrorWithMessage(f"登录态刚被其他程序打开，请稍后重试：{profile}")
        port = scan._allocate_cdp_port(reserved_ports)
        reserved_ports.add(port)
        browser = scan.BrowserSession(profile, port=port, edge_path=edge_path)
        identity = scan.LoginVerifier(UPLOAD_DIR).profile(browser)
        return identity
    finally:
        try:
            if browser:
                tracked_processes = set()
                if browser._process:
                    try:
                        root_process = psutil.Process(browser._process.pid)
                        tracked_processes.add(root_process)
                        tracked_processes.update(root_process.children(recursive=True))
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                try:
                    browser.shutdown()
                finally:
                    matching = []
                    wanted = scan._normalized_path(profile)
                    for process in tracked_processes:
                        try:
                            if "msedge" not in (process.name() or "").lower():
                                continue
                            for argument in process.cmdline():
                                if argument.startswith("--user-data-dir="):
                                    value = argument.split("=", 1)[1].strip('"')
                                    if scan._normalized_path(value) == wanted:
                                        matching.append(process)
                                        break
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            continue
                    for process in reversed(matching):
                        try:
                            process.terminate()
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            pass
                    _, alive = psutil.wait_procs(matching, timeout=5)
                    for process in alive:
                        try:
                            process.kill()
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            pass
                    psutil.wait_procs(alive, timeout=3)
                    if scan._browser_uses_profile(profile):
                        raise ImportErrorWithMessage(f"本次验证启动的 Edge 未能退出：{profile}")
        finally:
            lease.release()


def load_accounts_and_groups(connection):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT account_id,account_status,account_group,total_follows FROM account_info ORDER BY account_id"
        )
        accounts = cursor.fetchall()
        cursor.execute(
            "SELECT id,group_key,name,profile_root,folder,system_type,deleted,desired_running,run_state "
            "FROM account_upload_group WHERE deleted=0"
        )
        groups = cursor.fetchall()
        cursor.execute(
            "SELECT account_id,scan_account_id,expected_user_id,profile_path,profile_action,profile_revision,enabled "
            "FROM account_login_binding"
        )
        bindings = cursor.fetchall()
    return (
        {str(row["account_id"]): row for row in accounts},
        {int(row["id"]): row for row in groups},
        {str(row["account_id"]): row for row in bindings},
    )


def match_account(
    profile: dict[str, Any],
    accounts: dict[str, dict[str, Any]],
    *,
    create_missing: bool,
) -> dict[str, Any]:
    account_id = str(profile.get("account_id") or "").strip()
    user_id = str(profile.get("user_id") or "").strip()
    if not account_id or not user_id:
        raise ImportErrorWithMessage("平台没有返回可用于匹配的抖音账号 ID 和用户 ID")
    account = accounts.get(account_id)
    if not account:
        if not create_missing:
            raise ImportErrorWithMessage(f"登录态账号 ID 不在中台现有账号中：{account_id}，如属全新账号请加 --create-accounts")
        account = {"account_id": account_id, "account_group": 0, "total_follows": None}
    return {"account_id": account_id, "user_id": user_id, "account": account, "profile": profile}


def preflight(
    connection,
    group: dict[str, Any],
    profiles: list[Path],
    edge_path: Path,
    *,
    allow_running_group: bool = False,
    create_missing_accounts: bool = False,
) -> list[dict[str, Any]]:
    accounts, groups, bindings = load_accounts_and_groups(connection)
    registry = read_registry_locked()
    reserved_ports = {
        int(row.get("cdp_port") or 0)
        for row in registry
        if str(row.get("cdp_port") or "").isdigit() and int(row.get("cdp_port") or 0) > 0
    }
    seen_accounts: set[str] = set()
    seen_uids: set[str] = set()
    plans = []

    required_ports: set[int] = set()
    for source in profiles:
        port_match = re.fullmatch(r"edge-(\d+)", source.name, re.IGNORECASE)
        if not port_match:
            raise ImportErrorWithMessage(f"登录态目录名必须带有 edge-端口号：{source.name}")
        port = int(port_match.group(1))
        if port < scan.FIRST_CDP_PORT or port > 65535:
            raise ImportErrorWithMessage(f"目录 {source.name} 中的端口号无效")
        if port in required_ports:
            raise ImportErrorWithMessage(f"多个登录态目录使用了端口 {port}")
        required_ports.add(port)

    for source in profiles:
        if scan._browser_uses_profile(source):
            raise ImportErrorWithMessage(f"登录态正在被 Edge 使用，请先由你手动关闭对应浏览器：{source}")
        port_match = re.fullmatch(r"edge-(\d+)", source.name, re.IGNORECASE)
        port = int(port_match.group(1))
        existing_port = next((row for row in registry if int(row.get("cdp_port") or 0) == port), None)
        if existing_port:
            raise ImportErrorWithMessage(f"端口 {port} 已登记，拒绝复用")
        if port in reserved_ports:
            raise ImportErrorWithMessage(f"端口 {port} 已分配给其他登录态，拒绝复用")
        current = scan._process_for_port(port)
        if scan._port_accepts_connections(port):
            raise ImportErrorWithMessage(f"端口 {port} 已被其他进程占用，拒绝复用")

        verification_ports = set(reserved_ports) | required_ports
        identity = verify_identity(source, edge_path, verification_ports)
        item = match_account(identity, accounts, create_missing=create_missing_accounts)
        account_id, user_id = item["account_id"], item["user_id"]
        if account_id in seen_accounts or user_id in seen_uids:
            raise ImportErrorWithMessage(f"导入清单中出现重复账号身份：{account_id}")
        seen_accounts.add(account_id)
        seen_uids.add(user_id)

        binding = bindings.get(account_id)
        if binding and str(binding.get("expected_user_id") or "") not in ("", user_id):
            raise ImportErrorWithMessage(
                f"中台账号 {account_id} 已绑定不同的抖音用户 ID，拒绝覆盖旧身份"
            )
        if binding and not int(binding.get("enabled") or 0):
            raise ImportErrorWithMessage(f"中台账号 {account_id} 的登录态绑定已停用")
        for other in bindings.values():
            if str(other.get("account_id")) != account_id and user_id in {
                str(other.get("expected_user_id") or ""),
                str(other.get("scan_account_id") or ""),
            }:
                raise ImportErrorWithMessage(f"抖音用户 ID {user_id} 已绑定到另一个中台账号")
        for row in registry:
            row_account_id = str(row.get("account_id") or "")
            row_user_id = str(row.get("user_id") or "")
            if row_account_id == account_id and row_user_id != user_id:
                raise ImportErrorWithMessage(f"扫码登记中的账号 ID {account_id} 已对应另一个登录身份")
            if row_user_id == user_id and row_account_id != account_id:
                raise ImportErrorWithMessage(f"扫码登记中的用户 ID {user_id} 已对应另一个账号")

        current_group = groups.get(int(item["account"]["account_group"] or 0))
        if current_group and active_group(current_group) and not (
            allow_running_group and int(current_group["id"]) == int(group["id"])
        ):
            raise ImportErrorWithMessage(
                f"账号 {account_id} 当前所在分组仍在运行，请先暂停：{current_group['name']}"
            )
        target_root = Path(group["profile_root"]).resolve()
        if target_root == source or target_root.is_relative_to(source):
            raise ImportErrorWithMessage(f"目标登录态目录位于源 profile 内部，拒绝导入：{source}")
        target = target_root / source.name
        reserved_ports.add(port)
        plans.append({
            **item,
            "source": source,
            "target": target,
            "port": port,
            "group": group,
            "allow_running_group": allow_running_group,
        })

    for plan in plans:
        plan["reserved_ports"] = set(reserved_ports)
    return plans


def log_plan(plans: list[dict[str, Any]], apply: bool) -> None:
    mode = "执行导入" if apply else "预演，不修改数据库或账号登记"
    print(f"{mode}，目标分组：{plans[0]['group']['name']} ({plans[0]['group']['group_key']})")
    print("将逐个短暂启动 Edge 验证抖音账号 ID，完成后关闭本脚本启动的浏览器。")
    for item in plans:
        profile = item["profile"]
        print(
            f"  {item['account_id']}  {profile.get('nickname') or ''}  "
            f"uid={item['user_id']}  port={item['port']}"
        )
        print(f"    {item['source']} -> {item['target']}")


def copy_profile(plan: dict[str, Any], staging: Path) -> None:
    source = plan["source"]
    target = plan["target"]
    root = target.parent
    root.mkdir(parents=True, exist_ok=True)
    if target.exists() or staging.exists():
        raise ImportErrorWithMessage(f"目标目录已存在，拒绝覆盖：{target}")
    if scan._browser_uses_profile(source):
        raise ImportErrorWithMessage(f"源登录态正在被浏览器使用，拒绝复制：{source}")

    def ignore_root_transients(directory: str, names: list[str]) -> set[str]:
        if Path(directory).resolve() == source:
            return set(names).intersection(TRANSIENT_ROOT_FILES)
        return set()

    shutil.copytree(source, staging, ignore=ignore_root_transients)
    if profile_file_signature(source) != profile_file_signature(staging):
        raise ImportErrorWithMessage(f"登录态目录复制校验失败，源目录已保留：{source}")
    staging.rename(target)
    if profile_file_signature(source) != profile_file_signature(target):
        raise ImportErrorWithMessage(f"目标目录校验失败，源目录已保留：{source}")


def verify_copied_profile(plan: dict[str, Any], edge_path: Path) -> None:
    identity = verify_identity(plan["target"], edge_path, set(plan["reserved_ports"]))
    if (str(identity.get("account_id") or "") != plan["account_id"]
            or str(identity.get("user_id") or "") != plan["user_id"]):
        raise ImportErrorWithMessage(f"复制后的登录态身份与源目录不一致：{plan['source']}")


def scanner_registry_entry(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": str(plan["profile"].get("nickname") or ("douyin-" + plan["account_id"])),
        "account_id": plan["account_id"],
        "user_id": plan["user_id"],
        "cdp_port": plan["port"],
        "user_data_dir": str(plan["target"]),
        "enabled": True,
    }


def profile_collected_at(profile: dict[str, Any]) -> datetime:
    value = str(profile.get("collected_at") or "")
    try:
        captured = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        captured = datetime.now(timezone.utc)
    if captured.tzinfo:
        captured = captured.astimezone().replace(tzinfo=None)
    return captured


def save_account_profile(cursor, account_id: str, profile: dict[str, Any]) -> None:
    cursor.execute(
        "INSERT INTO account_profile(account_id,nickname,avatar_url,signature,region,following_count,total_favorited,collected_at) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
        "nickname=COALESCE(VALUES(nickname),nickname),avatar_url=COALESCE(VALUES(avatar_url),avatar_url),"
        "signature=COALESCE(VALUES(signature),signature),region=COALESCE(VALUES(region),region),"
        "following_count=COALESCE(VALUES(following_count),following_count),"
        "total_favorited=COALESCE(VALUES(total_favorited),total_favorited),collected_at=VALUES(collected_at)",
        (
            account_id,
            profile.get("nickname"),
            profile.get("avatar_url"),
            profile.get("signature"),
            profile.get("region"),
            profile.get("following_count"),
            profile.get("total_favorited"),
            profile_collected_at(profile),
        ),
    )
    followers = profile.get("followers")
    if isinstance(followers, int) and not isinstance(followers, bool) and followers >= 0:
        cursor.execute("UPDATE account_info SET total_follows=%s WHERE account_id=%s", (followers, account_id))


def write_database_binding(connection, plan: dict[str, Any]) -> None:
    group = plan["group"]
    account_id = plan["account_id"]
    user_id = plan["user_id"]
    now = datetime.now().astimezone().replace(tzinfo=None)
    connection.begin()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id,group_key,name,profile_root,system_type,deleted,desired_running,run_state "
                "FROM account_upload_group WHERE id=%s FOR UPDATE",
                (group["id"],),
            )
            current_target = cursor.fetchone()
            if not current_target or current_target["deleted"] or current_target["system_type"] == "offline":
                raise ImportErrorWithMessage("目标分组已删除或不可用于上传")
            if active_group(current_target) and not plan.get("allow_running_group"):
                raise ImportErrorWithMessage(f"目标分组已启动，请先暂停：{current_target['name']}")
            if os.path.normcase(str(Path(current_target["profile_root"]).resolve())) != os.path.normcase(
                str(Path(group["profile_root"]).resolve())
            ):
                raise ImportErrorWithMessage("预演后目标分组登录态目录发生变化，请重新运行")

            cursor.execute(
                "INSERT INTO account_info(account_id,total_tasks,account_status,account_group,platform) "
                "VALUES(%s,0,'offline',%s,'抖音') ON DUPLICATE KEY UPDATE account_id=VALUES(account_id)",
                (account_id, group["id"]),
            )
            cursor.execute("SELECT account_group FROM account_info WHERE account_id=%s FOR UPDATE", (account_id,))
            account = cursor.fetchone()
            if not account:
                raise ImportErrorWithMessage(f"中台账号已不存在：{account_id}")
            current_group_id = int(account["account_group"] or 0)
            if current_group_id and current_group_id != int(group["id"]):
                cursor.execute(
                    "SELECT id,name,desired_running,run_state FROM account_upload_group WHERE id=%s FOR UPDATE",
                    (current_group_id,),
                )
                current_group = cursor.fetchone()
                if current_group and active_group(current_group) and not (
                    plan.get("allow_running_group") and current_group_id == int(group["id"])
                ):
                    raise ImportErrorWithMessage(
                        f"账号 {account_id} 当前所在分组已启动，请先暂停：{current_group['name']}"
                    )

            cursor.execute(
                "SELECT account_id,expected_user_id,profile_revision FROM account_login_binding "
                "WHERE account_id=%s FOR UPDATE",
                (account_id,),
            )
            binding = cursor.fetchone()
            cursor.execute(
                "SELECT account_id FROM account_login_binding "
                "WHERE (expected_user_id=%s OR scan_account_id=%s) AND account_id<>%s LIMIT 1 FOR UPDATE",
                (user_id, user_id, account_id),
            )
            if cursor.fetchone():
                raise ImportErrorWithMessage(f"抖音用户 ID {user_id} 已绑定其他中台账号")
            if binding and binding["expected_user_id"] not in ("", user_id):
                raise ImportErrorWithMessage(f"中台账号 {account_id} 已绑定不同抖音身份，拒绝覆盖")

            cursor.execute(
                "SELECT id FROM account_scan_job WHERE account_id=%s "
                "AND state NOT IN ('succeeded','failed','cancelled') LIMIT 1",
                (account_id,),
            )
            if cursor.fetchone():
                raise ImportErrorWithMessage(f"账号 {account_id} 正在扫码，暂不能导入")

            cursor.execute("SELECT profile_path FROM account_login_binding WHERE profile_path=%s LIMIT 1", (str(plan["target"]),))
            if cursor.fetchone():
                raise ImportErrorWithMessage(f"目标目录已登记给其他账号：{plan['target']}")

            if binding:
                cursor.execute(
                    "UPDATE account_login_binding SET scan_account_id=%s,expected_user_id=%s,enabled=1,"
                    "profile_path=%s,desired_profile_root='',profile_action='none',profile_revision=profile_revision+1,"
                    "profile_error='' WHERE account_id=%s",
                    (user_id, user_id, str(plan["target"]), account_id),
                )
            else:
                cursor.execute(
                    "INSERT INTO account_login_binding(account_id,scan_account_id,expected_user_id,enabled,profile_path,"
                    "desired_profile_root,profile_action,profile_revision,profile_error) "
                    "VALUES(%s,%s,%s,1,%s,'','none',1,'')",
                    (account_id, user_id, user_id, str(plan["target"])),
                )

            cursor.execute(
                "INSERT INTO account_group_assignment(account_id,upload_group_id) VALUES(%s,%s) "
                "ON DUPLICATE KEY UPDATE upload_group_id=VALUES(upload_group_id)",
                (account_id, group["id"]),
            )
            cursor.execute("UPDATE account_info SET account_status='online',account_group=%s WHERE account_id=%s",
                           (group["id"], account_id))
            save_account_profile(cursor, account_id, plan["profile"])
            cursor.execute(
                "INSERT INTO account_status_event(event_id,account_id,status,source,error_code,message,observed_at,applied) "
                "VALUES(%s,%s,'online','import','profile_imported',%s,%s,1)",
                (
                    "import:" + plan["import_id"],
                    account_id,
                    f"现有登录态验证通过，已导入分组 {group['name']}",
                    now,
                ),
            )
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def write_registry_entry(plan: dict[str, Any]) -> None:
    with registry_lock(REGISTRY_PATH):
        rows = read_registry()
        own_row = None
        used_ports = set()
        for row in rows:
            if str(row.get("account_id") or "") == plan["account_id"]:
                if str(row.get("user_id") or "") != plan["user_id"]:
                    raise ImportErrorWithMessage(f"扫码登记账号 {plan['account_id']} 已绑定其他身份")
                own_row = row
            elif str(row.get("user_id") or "") == plan["user_id"]:
                raise ImportErrorWithMessage(f"扫码登记用户 {plan['user_id']} 已绑定其他账号")
            else:
                try:
                    port = int(row.get("cdp_port") or 0)
                except (TypeError, ValueError):
                    port = 0
                if port > 0:
                    used_ports.add(port)

        preferred_port = int(plan["port"])
        current = scan._process_for_port(preferred_port)
        process_matches = bool(current and current[1] == scan._normalized_path(plan["target"]))
        if preferred_port in used_ports or (scan._port_accepts_connections(preferred_port) and not process_matches):
            raise ImportErrorWithMessage(f"端口 {preferred_port} 已被占用，拒绝为该登录态改分配端口")
        plan["port"] = preferred_port
        entry = scanner_registry_entry(plan)
        rows = [row for row in rows if str(row.get("account_id") or "") != plan["account_id"]]
        rows.append(entry)
        rows.sort(key=lambda row: int(row.get("cdp_port") or 0))
        atomic_json(REGISTRY_PATH, rows)


def import_one(connection, plan: dict[str, Any], edge_path: Path) -> None:
    import_id = uuid.uuid4().hex
    plan["import_id"] = import_id
    plan["target"] = Path(plan["target"])
    staging = plan["target"].parent / (".importing-" + import_id)
    journal_path = STATE_DIR / (import_id + ".json")
    journal = {
        "import_id": import_id,
        "phase": "prepared",
        "source": str(plan["source"]),
        "target": str(plan["target"]),
        "staging": str(staging),
        "account_id": plan["account_id"],
        "user_id": plan["user_id"],
        "group_key": plan["group"]["group_key"],
        "group_id": plan["group"]["id"],
        "group_name": plan["group"]["name"],
        "port": plan["port"],
        "profile": plan["profile"],
    }
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    atomic_json(journal_path, journal)

    try:
        copy_profile(plan, staging)
        verify_copied_profile(plan, edge_path)
        journal["phase"] = "target_verified"
        atomic_json(journal_path, journal)

        write_database_binding(connection, plan)
        journal["phase"] = "database_committed"
        atomic_json(journal_path, journal)

        write_registry_entry(plan)
        journal["port"] = plan["port"]
        journal["phase"] = "registry_committed"
        atomic_json(journal_path, journal)
    except Exception:
        if journal.get("phase") in {"prepared", "target_verified"}:
            committed = False
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT expected_user_id,profile_path FROM account_login_binding WHERE account_id=%s",
                        (plan["account_id"],),
                    )
                    binding = cursor.fetchone()
                committed = bool(
                    binding
                    and str(binding["expected_user_id"]) == plan["user_id"]
                    and Path(binding["profile_path"]).resolve() == plan["target"].resolve()
                )
            except Exception:
                committed = True
            if committed:
                journal["phase"] = "database_commit_uncertain"
                atomic_json(journal_path, journal)
            elif plan["target"].exists() and scan._browser_uses_profile(plan["target"]):
                journal["phase"] = "rollback_pending_profile_busy"
                atomic_json(journal_path, journal)
            else:
                if plan["target"].exists():
                    shutil.rmtree(plan["target"])
                if staging.exists():
                    shutil.rmtree(staging)
                journal["phase"] = "rolled_back"
                atomic_json(journal_path, journal)
        raise

    journal["phase"] = "complete"
    journal["source_removed"] = not plan["source"].exists()
    atomic_json(journal_path, journal)


def recover_pending(connection) -> None:
    if not STATE_DIR.is_dir():
        return
    for journal_path in sorted(STATE_DIR.glob("*.json")):
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
        if journal.get("phase") in {"complete", "rolled_back"}:
            continue
        account_id = str(journal.get("account_id") or "")
        user_id = str(journal.get("user_id") or "")
        target = checked_profile(Path(str(journal.get("target") or "")))
        source = checked_profile(Path(str(journal.get("source") or "")))
        staging = Path(str(journal.get("staging") or ""))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT b.expected_user_id,b.profile_path,a.account_group "
                "FROM account_login_binding b JOIN account_info a ON a.account_id=b.account_id WHERE b.account_id=%s",
                (account_id,),
            )
            binding = cursor.fetchone()
        if binding and str(binding["expected_user_id"]) == user_id and Path(binding["profile_path"]).resolve() == target:
            plan = {
                "import_id": journal["import_id"],
                "account_id": account_id,
                "user_id": user_id,
                "target": target,
                "source": source,
                "port": int(journal["port"]),
                "profile": journal["profile"],
            }
            write_registry_entry(plan)
            journal["port"] = plan["port"]
            journal["phase"] = "complete"
            journal["source_removed"] = not source.exists()
            atomic_json(journal_path, journal)
            print(f"已恢复完成导入：{account_id}")
        else:
            if target.exists() and scan._browser_uses_profile(target):
                raise ImportErrorWithMessage(f"未提交目标目录仍在使用中，恢复暂缓：{target}")
            if target.exists():
                shutil.rmtree(target)
            if staging.exists():
                shutil.rmtree(staging)
            journal["phase"] = "rolled_back"
            atomic_json(journal_path, journal)
            print(f"已回滚未提交导入：{account_id}")


def has_pending_imports() -> bool:
    if not STATE_DIR.is_dir():
        return False
    for journal_path in STATE_DIR.glob("*.json"):
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
        if journal.get("phase") not in {"complete", "rolled_back"}:
            return True
    return False


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="按登录态实际抖音账号 ID 匹配中台账号，并导入指定上传分组。"
    )
    parser.add_argument("--group", required=True, help="目标分组 group_key 或唯一分组名称")
    parser.add_argument("--profile", action="append", default=[], help="登录态目录，可重复指定")
    parser.add_argument("--manifest", type=Path, help="JSON 数组或包含 profiles 数组的清单文件")
    parser.add_argument("--apply", action="store_true", help="执行目录导入、账号绑定和在线激活")
    parser.add_argument("--create-accounts", action="store_true",
                        help="身份验证通过后为全新账号创建基础档案")
    parser.add_argument("--allow-running-group", action="store_true",
                        help="保留目标组运行状态，激活后上传器可能立即处理新账号")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    lease = None
    connection = None
    try:
        profiles = load_manifest(args.manifest, args.profile)
        load_environment()
        connection = connect_database()
        group = choose_group(connection, args.group, allow_running=args.allow_running_group)
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        edge_path = scan.find_edge(str(config.get("edge_path") or ""))

        lease = FileLease(str(STATE_DIR / "import.lock"), "另一批登录态正在导入").acquire(timeout=5)
        if args.apply:
            recover_pending(connection)
        elif has_pending_imports():
            raise ImportErrorWithMessage("发现未完成导入记录，预演模式不会执行恢复，请加 --apply 后处理")
        plans = preflight(connection, group, profiles, edge_path,
                          allow_running_group=args.allow_running_group,
                          create_missing_accounts=args.create_accounts)
        log_plan(plans, args.apply)
        if not args.apply:
            print("预演完成。确认账号和分组后，加 --apply 才会导入并激活账号。")
            return 0

        for plan in plans:
            import_one(connection, plan, edge_path)
            print(f"已导入并激活：{plan['account_id']} -> {plan['group']['name']}")
        base = os.environ.get("DATACENTER_URL", "http://127.0.0.1:3000").rstrip("/")
        try:
            requests.get(base + "/api/accounts/status-events", timeout=10)
        except requests.RequestException:
            pass
        print("批量导入完成。")
        return 0
    except (ImportErrorWithMessage, scan.ApiError, OSError, ValueError, pymysql.MySQLError) as error:
        print(f"导入未完成：{error}", file=sys.stderr)
        return 1
    finally:
        if connection:
            connection.close()
        if lease:
            lease.release()


if __name__ == "__main__":
    raise SystemExit(main())
