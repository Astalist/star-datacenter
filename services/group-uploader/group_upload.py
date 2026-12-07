"""Independent, visible-Edge uploader for one datacenter account group."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "services" / "scan"), str(Path(__file__).resolve().parent)]

import report_upload_status as status_client
import scan_service
import platform_api
from group_control_client import ManagedRun, UploadPaused, pause_requested
from media_queue import scan_group
from media_tools import configure_media_tools
from profile_storage import atomic_json
from upload_runtime import FileLease, resource_key


ACCOUNT_TURN_LIMIT = 10
IDLE_SECONDS = 12
ARCHIVE_ROOT = Path(r"\\172.16.1.250\局域网创量\Output旧")


class ArchiveFailure(RuntimeError):
    """A video may already be published but could not be moved out of the source queue."""


def load_environment():
    env_file = ROOT / ".env.local"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() in {"UPLOAD_STATUS_TOKEN", "DATACENTER_URL"}:
                os.environ.setdefault(key.strip(), value.strip().strip("\"").strip("'"))
    if not os.environ.get("UPLOAD_STATUS_TOKEN"):
        raise RuntimeError("中台缺少 UPLOAD_STATUS_TOKEN")


def account_rows(group_id: str) -> list[dict]:
    base = os.environ.get("DATACENTER_URL", "http://127.0.0.1:3000").rstrip("/")
    response = requests.get(
        base + "/api/upload/accounts",
        headers={"Authorization": "Bearer " + os.environ["UPLOAD_STATUS_TOKEN"]},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok") or not isinstance(payload.get("accounts"), list):
        raise RuntimeError("中台账号清单不可用")
    rows = [row for row in payload["accounts"]
            if (row.get("group") or {}).get("id") == group_id
            and row.get("status") == "online" and row.get("ready")
            and row.get("profilePath")
            and Path(row["profilePath"]).is_dir()
            and (row.get("group") or {}).get("folder")
            and Path(row["group"]["folder"]).is_dir()]
    profiles = set()
    for row in rows:
        profile = str(Path(row["profilePath"]).resolve()).casefold()
        if profile in profiles:
            raise RuntimeError("本组账号存在重复登录态目录")
        profiles.add(profile)
    return rows


def is_auth_error(error: Exception) -> bool:
    message = str(error).lower()
    markers = (
        "用户未登录", "登录态失效", "login_required", "status_code': 8",
        '"status_code": 8', "账号 id 与中台登记", "登录/注册", "请先登录",
        "http_status': 401", '"http_status": 401', "http status 401",
    )
    return (any(marker in message for marker in markers)
            or re.search(r"status[_ ]code['\"]?\s*[:=]\s*8\b", message) is not None)


def report_auth_failure(account: dict) -> bool:
    return status_client.report(
        account["accountId"], "auth_invalid", "重开 Edge 复核后仍被平台判定为登录失效",
        profile_revision=account.get("profileRevision"),
        expected_user_id=account.get("expectedUserId"), source="uploader",
    )


def publish_title(drama: str) -> str:
    name = " ".join(str(drama).split()).strip("《》 ")
    if not name:
        raise ValueError("文件名中没有发布标题")
    phrase = next((value for value in platform_api.TITLE_POOL if value and not value.startswith(name)), "短剧推荐")
    return f"{name}｜{phrase}"[:30].rstrip("-_ ，,。；;：:｜")


def video_duration(path: Path, ffprobe: str) -> int:
    result = subprocess.run(
        [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", str(path)],
        capture_output=True, timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    details = json.loads(result.stdout or b"{}").get("format", {})
    return max(1, int(float(details.get("duration", 0))))


class GroupUploader:
    def __init__(self, group_id: str, control_id: str):
        self.group_id = group_id
        self.control_id = control_id
        self.state = ROOT / ".tools" / "upload-runtime" / "groups" / resource_key(group_id)
        self.log_dir = self.state / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.queue_path = self.state / "account-queue.json"
        self.queue_ids = self._read_queue()
        self.offline_account_ids: set[str] = set()
        self.scan = scan_service.ScanService(ROOT / "services" / "scan" / "config.json")
        self.binaries = configure_media_tools(ROOT / "services" / "upload" / "config.json")
        self.managed = ManagedRun(group_id, control_id)
        self.media_cache = None
        self.archive = ARCHIVE_ROOT
        self.output = (self.log_dir / f"group_upload_{os.getpid()}.log").open(
            "a", encoding="utf-8", buffering=1
        )

    def log(self, message: str):
        line = f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S} {message}"
        print(line, flush=True)
        self.output.write(line + "\n")

    def _read_queue(self) -> list[str]:
        try:
            payload = json.loads(self.queue_path.read_text(encoding="utf-8"))
            accounts = payload.get("accounts") if isinstance(payload, dict) else None
            if (isinstance(payload, dict) and payload.get("group_id") == self.group_id
                    and payload.get("control_id") == self.control_id
                    and isinstance(accounts, list)
                    and all(isinstance(value, str) for value in accounts)):
                return list(dict.fromkeys(accounts))
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def _save_queue(self, accounts: list[dict]):
        self.queue_ids = [str(row["accountId"]) for row in accounts]
        atomic_json(self.queue_path, {
            "version": 1, "group_id": self.group_id, "control_id": self.control_id,
            "accounts": self.queue_ids,
            "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        })

    def _rotate_to_tail(self, accounts: list[dict], account: dict):
        account_id = str(account["accountId"])
        remaining = [row for row in accounts if str(row["accountId"]) != account_id]
        self._save_queue(remaining + [account])

    def _remove_offline_account(self, accounts: list[dict], account: dict):
        account_id = str(account["accountId"])
        self.offline_account_ids.add(account_id)
        remaining = [row for row in accounts if str(row["accountId"]) != account_id]
        self._save_queue(remaining)
        self.log(f"[掉线账号已移出队列] {account['name']}")

    def _ordered(self, rows: list[dict]) -> list[dict]:
        members = {str(row["accountId"]): row for row in rows
                   if str(row["accountId"]) not in self.offline_account_ids}
        order = [account_id for account_id in self.queue_ids if account_id in members]
        order.extend(sorted(set(members) - set(order)))
        queue = [members[account_id] for account_id in order]
        if order != self.queue_ids:
            self._save_queue(queue)
        return queue

    def _scan_media(self, group: dict) -> list[dict]:
        signature = (group.get("id"), group.get("folder"),
                     group.get("filePattern"), bool(group.get("recursive")))
        if self.media_cache and self.media_cache["signature"] == signature \
                and time.monotonic() - self.media_cache["at"] < 60:
            media = self.media_cache["media"]
        else:
            started = time.monotonic()
            media, rejected = scan_group(Path(group["folder"]),
                                         group.get("filePattern") or "*.mp4,*.mov",
                                         bool(group.get("recursive")))
            self.log(f"[素材扫描] {len(media)} 条耗时 {time.monotonic() - started:.1f}s")
            for item in rejected:
                self.log(f"[素材跳过] {item['name']}：{item['reason']}")
            self.media_cache = {"signature": signature, "at": time.monotonic(), "media": media}
        return media

    def _browser(self, account: dict):
        return self.scan.launch(scan_service.Account(
            str(account["accountId"]), account["name"], str(account["expectedUserId"]),
            int(account.get("port") or 0), Path(account["profilePath"]), True,
        ), close_existing=True)

    @staticmethod
    def _close_browser(browser):
        if browser is not None:
            browser.shutdown()

    def _verify_turn_login(self, account: dict, browser):
        credentials = platform_api.get_sts_from_browser(browser)
        if credentials[3] != str(account["expectedUserId"]):
            raise RuntimeError("登录态抖音账号 ID 与中台登记不一致")
        return credentials

    def _login_with_retry(self, account: dict, browser):
        for attempt in range(2):
            try:
                return browser, self._verify_turn_login(account, browser), False
            except Exception as error:
                if not is_auth_error(error):
                    if attempt:
                        self._close_browser(browser)
                    raise
                self.log(f"[登录失败] {account['name']} attempt={attempt + 1}：{error}")
                self._close_browser(browser)
                browser = None
                if attempt == 0:
                    self.log(f"[登录重试] {account['name']} 重开 Edge 复核")
                    browser = self._browser(account)
                    continue
                applied = report_auth_failure(account)
                self.log(f"[确认掉线] {account['name']} status_event_sent={applied}")
                return None, None, True
        return None, None, True

    def _accept_and_refresh(self, account: dict, browser, media: list[dict], accepted: dict) -> dict:
        by_task: dict[str, list[dict]] = {}
        for item in media:
            by_task.setdefault(item["task_id"], []).append(item)
        planned = 0
        for task_id, files in by_task.items():
            if task_id in accepted:
                planned += min(len(files), max(0, ACCOUNT_TURN_LIMIT - planned))
                if planned >= ACCOUNT_TURN_LIMIT:
                    break
                continue
            if planned >= ACCOUNT_TURN_LIMIT:
                break
            if pause_requested(self.group_id):
                raise UploadPaused("上传已暂停")
            remaining = ACCOUNT_TURN_LIMIT - planned
            earliest = min(item["coordinates"] for item in files[:remaining])
            local_time = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
            try:
                joined = platform_api.accept_task(browser, task_id,
                                                  pre_first=earliest > local_time)
            except (UploadPaused, platform_api.RiskControlBlocked):
                raise
            except platform_api.CreatorPageUnavailable as error:
                self.log(f"[任务详情页不可用，跳过该任务] {account['name']} task={task_id} {error}")
                continue
            except Exception as error:
                if is_auth_error(error):
                    raise
                self.log(f"[接稿任务跳过] {account['name']} task={task_id} {type(error).__name__}: {error}")
                continue
            self.log(f"[接稿成功] {account['name']} task={task_id}")
            for _ in range(3):
                time.sleep(1)
                try:
                    refreshed = {item["task_id"]: item
                                 for item in platform_api.accepted_tasks(browser, [task_id])
                                 if item.get("order_id")}
                    accepted.update(refreshed)
                except Exception as error:
                    if is_auth_error(error):
                        raise
                    self.log(f"[订单查询跳过] {account['name']} task={task_id} {type(error).__name__}")
                    break
                if task_id in accepted:
                    break
            if task_id not in accepted and joined.get("order_id"):
                accepted[task_id] = {"task_id": task_id, "name": "", "order_id": joined["order_id"]}
            if task_id not in accepted:
                self.log(f"[接稿未取得订单，继续下个任务] {account['name']} task={task_id}")
                continue
            planned += min(len(files), max(0, ACCOUNT_TURN_LIMIT - planned))
        return accepted

    def _archive(self, item: dict, group: dict):
        try:
            root = Path(group["folder"]).resolve(strict=True)
            source = Path(item["path"]).resolve(strict=True)
        except OSError as error:
            raise ArchiveFailure(f"归档源文件不可用：{item['path']}") from error
        if not source.is_relative_to(root):
            raise ArchiveFailure("拒绝归档分组取片目录以外的素材")
        try:
            self.archive.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ArchiveFailure(f"Output旧目录不可用：{self.archive}") from error
        for number in range(1, 101):
            filename = source.name if number == 1 else f"{source.stem}--{number}{source.suffix}"
            destination = self.archive / filename
            lock = FileLease(ROOT / ".tools" / "upload-runtime" / "archive-locks" /
                             resource_key(str(destination).casefold()), "归档文件正在使用中")
            try:
                lock.acquire()
            except RuntimeError:
                continue
            try:
                if destination.exists():
                    continue
                try:
                    shutil.move(str(source), str(destination))
                except OSError as error:
                    raise ArchiveFailure(f"无法移入 Output旧：{source.name}") from error
                self.log(f"[素材已归档到 Output旧] {source.name}")
                return
            finally:
                lock.release()
        raise ArchiveFailure(f"Output旧内同名文件过多，无法归档：{source.name}")

    def _upload_media(self, account: dict, group: dict, browser, credentials,
                      item: dict, accepted: dict) -> str:
        covers: tuple[Path, Path] = ()
        try:
            title = publish_title(item["drama"])
            video_id = platform_api.upload_video(credentials, item["path"])
            covers = platform_api.make_covers(item["path"], self.binaries)
            vertical_uri = platform_api.upload_cover(credentials, covers[0])
            horizontal_uri = platform_api.upload_cover(credentials, covers[1])
            order_id = accepted[item["task_id"]]["order_id"]
            duration = video_duration(item["path"], self.binaries["ffprobe"])
            result = platform_api.publish_video(
                browser, video_id, vertical_uri, horizontal_uri, title, order_id, duration,
                tags=["短剧", "好看的短剧", "短剧推荐", "AI短剧", "热门短剧"],
            )
            outcome = platform_api.classify_publish(result)
            publish_attempt = 1
            create = result.get("create") or {}
            if str(create.get("status_code")) == "4136":
                http = create.get("_http") or {}
                self.log(f"[发布回执] {account['name']} file={item['path'].name} attempt=1 "
                         f"code=4136 message={create.get('status_msg', '')} "
                         f"http={http.get('http_status')}")
                self.log(f"[发布降级重试] {account['name']} file={item['path'].name} "
                         "移除话题标签后重试一次")
                publish_attempt = 2
                result = platform_api.publish_video(
                    browser, video_id, vertical_uri, horizontal_uri, title, order_id, duration,
                    tags=[],
                )
                outcome = platform_api.classify_publish(result)
            if outcome == "success":
                self._archive(item, group)
                if getattr(self, "media_cache", None):
                    self.media_cache["media"] = [
                        candidate for candidate in self.media_cache["media"]
                        if candidate["path"] != item["path"]
                    ]
                return "success"
            create = result.get("create") or {}
            http = create.get("_http") or {}
            response_preview = str(http.get("body_preview") or "").replace("\r", " ").replace("\n", " ")
            self.log(f"[发布回执] {account['name']} file={item['path'].name} attempt={publish_attempt} "
                     f"code={create.get('status_code')} message={create.get('status_msg', '')} "
                     f"http={http.get('http_status')} error={create.get('error', '')} "
                     f"response={response_preview[:240]}")
            if (str(create.get("status_code")) == "8" or http.get("http_status") == 401
                    or is_auth_error(RuntimeError(str(create.get("status_msg") or create.get("error") or "")))):
                raise RuntimeError(f"发布接口提示用户未登录：{create.get('status_msg') or create.get('error')}")
            if outcome == "uncertain":
                return "uncertain"
            return "failure"
        except ArchiveFailure as error:
            self.log(f"[归档失败] {error}")
            return "success"
        finally:
            for cover in covers:
                cover.unlink(missing_ok=True)

    def _run_turn(self, account: dict, group: dict, media: list[dict]) -> tuple[int, str]:
        profile = Path(account["profilePath"])
        profile_lease = scan_service.ProfileLease(profile)
        lease_acquired = False
        browser = None
        successes = 0
        stage = "准备登录态"
        started = stage_started = time.monotonic()

        def next_stage(name: str):
            nonlocal stage_started, stage
            now = time.monotonic()
            self.log(f"[阶段耗时] {account['name']} {stage} {now - stage_started:.1f}s")
            stage, stage_started = name, now

        try:
            profile_lease.acquire()
            lease_acquired = True
            if pause_requested(self.group_id):
                raise UploadPaused("上传已暂停")
            self.log(f"[账号轮次开始] {account['name']} cap={ACCOUNT_TURN_LIMIT}")
            next_stage("启动可见 Edge")
            browser = self._browser(account)
            next_stage("登录校验")
            browser, credentials, invalid = self._login_with_retry(account, browser)
            if invalid:
                return 0, "账号已确认掉线"
            try:
                platform_api.require_creator_page(browser)
            except platform_api.CreatorPageUnavailable:
                browser.navigate_creator(platform_api.POST_PAGE)
                platform_api.require_creator_page(browser)
            next_stage("读取星图任务")
            candidate_tasks = list(dict.fromkeys(item["task_id"] for item in media))
            accepted = {row["task_id"]: row for row in platform_api.accepted_tasks(browser, candidate_tasks)
                        if row.get("order_id")}
            next_stage("接稿与订单确认")
            accepted = self._accept_and_refresh(account, browser, media, accepted)
            planned = [item for item in media if item["task_id"] in accepted][:ACCOUNT_TURN_LIMIT]
            self.log(f"[可发布素材] {account['name']} accepted={len(accepted)} media={len(planned)}")
            if not planned:
                return successes, "本轮没有可上传素材"
            next_stage("逐条上传发布")
            for item in planned:
                if successes >= ACCOUNT_TURN_LIMIT:
                    break
                if pause_requested(self.group_id):
                    raise UploadPaused("上传已暂停")
                platform_api.require_creator_page(browser)
                outcome = self._upload_media(account, group, browser, credentials,
                                             item, accepted)
                if outcome == "success":
                    successes += 1
                    self.log(f"[单条发布成功] {account['name']} {successes}/{ACCOUNT_TURN_LIMIT}")
                    continue
                raise RuntimeError("单条发布失败或未收到确定回执")
            reason = "达到本轮成功上限" if successes >= ACCOUNT_TURN_LIMIT else "本轮素材已用尽"
            return successes, reason
        except (UploadPaused, platform_api.CreatorPageUnavailable, platform_api.RiskControlBlocked):
            raise
        except Exception as error:
            self.log(f"[账号轮次失败] {account['name']} stage={stage}: {type(error).__name__}: {error}")
            if is_auth_error(error):
                self._close_browser(browser)
                browser = None
                try:
                    browser = self._browser(account)
                    self._verify_turn_login(account, browser)
                    self.log(f"[登录复核通过] {account['name']}，本轮结束并轮转")
                except Exception as retry_error:
                    if is_auth_error(retry_error):
                        applied = report_auth_failure(account)
                        self.log(f"[确认掉线] {account['name']} status_event_sent={applied}")
                        return successes, "账号已确认掉线"
                    self.log(f"[登录复核暂不可用] {account['name']} {type(retry_error).__name__}")
            return successes, f"{stage}失败，已轮转"
        finally:
            try:
                self._close_browser(browser)
            finally:
                if lease_acquired:
                    profile_lease.release()
            self.log(f"[账号轮次总耗时] {account['name']} {time.monotonic() - started:.1f}s 成功={successes}")

    def require_running(self):
        if pause_requested(self.group_id):
            raise UploadPaused("上传已暂停")

    def run(self):
        self.log(f"[分组调度已启动] group={self.group_id} 每账号每轮上限={ACCOUNT_TURN_LIMIT}")
        self.managed.start()
        status_client.flush()
        unavailable_accounts = set()
        while True:
            self.require_running()
            try:
                accounts = self._ordered(account_rows(self.group_id))
            except Exception as error:
                self.log(f"[刷新账号清单失败] {type(error).__name__}: {error}")
                time.sleep(IDLE_SECONDS)
                continue
            if not accounts:
                self.log("[暂无正常账号] 本组没有在线且登录态可用的账号")
                time.sleep(IDLE_SECONDS)
                continue
            group = accounts[0]["group"]
            try:
                media = self._scan_media(group)
            except Exception as error:
                self.log(f"[扫描取片目录失败] {type(error).__name__}: {error}")
                time.sleep(IDLE_SECONDS)
                continue
            if not media:
                time.sleep(IDLE_SECONDS)
                continue
            account = accounts[0]
            try:
                count, reason = self._run_turn(account, group, media)
            except platform_api.RiskControlBlocked:
                raise
            except platform_api.CreatorPageUnavailable as error:
                self.log(f"[创作者中心不可用] {account['name']}：{error}")
                unavailable_accounts.add(str(account['accountId']))
                self._rotate_to_tail(accounts, account)
                if all(str(row['accountId']) in unavailable_accounts for row in accounts):
                    self.require_running()
                    raise
                continue
            unavailable_accounts.clear()
            if reason == "账号已确认掉线":
                self._remove_offline_account(accounts, account)
                continue
            self._rotate_to_tail(accounts, account)
            self.log(f"[轮转队尾] {account['name']} success={count} reason={reason}")

    def close(self):
        self.managed.close()
        self.output.close()


def preview_group(group: dict):
    items, rejected = scan_group(Path(group["folder"]),
                                 group.get("filePattern") or "*.mp4,*.mov",
                                 bool(group.get("recursive")))
    print(json.dumps({
        "group": group.get("name"), "media_count": len(items),
        "rejected_count": len(rejected), "examples": [item["path"].name for item in items[:5]],
    }, ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", required=True)
    parser.add_argument("--control-id")
    args = parser.parse_args(argv)
    load_environment()
    if not args.control_id:
        base = os.environ.get("DATACENTER_URL", "http://127.0.0.1:3000").rstrip("/")
        response = requests.post(base + "/api/groups", json={"action": "start", "groupId": args.group},
                                 headers={"Origin": base}, timeout=20)
        response.raise_for_status()
        return
    state = ROOT / ".tools" / "upload-runtime" / "groups" / resource_key(args.group)
    group_lock = FileLease(state / "running.lock", "该分组已有独立上传进程").acquire()
    uploader = None
    try:
        uploader = GroupUploader(args.group, args.control_id)
        uploader.run()
    except UploadPaused:
        if uploader:
            uploader.log("[分组已暂停] Edge profile 已释放")
        return
    except (platform_api.CreatorPageUnavailable, platform_api.RiskControlBlocked) as error:
        uploader.managed.fail(str(error))
        return
    finally:
        if uploader:
            uploader.close()
        group_lock.release()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"[中台分组上传] {type(error).__name__}: {error}", file=sys.stderr, flush=True)
        raise SystemExit(1)

