#!/usr/bin/env python3
"""Local Xingtu login service used by the account dashboard."""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import html
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse
from playwright.sync_api import sync_playwright

import requests
import psutil

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0,str(APP_DIR.parent.parent / 'scripts'))
GROUP_UPLOAD_DIR = APP_DIR.parent / 'group-uploader'
sys.path.insert(0, str(GROUP_UPLOAD_DIR))
from profile_storage import registry_lock, checked_profile, _browser_uses_profile
DEFAULT_CONFIG = APP_DIR / "config.json"
HOME_URL = "https://creator.douyin.com/creator-micro/home"
LOGIN_URL = "https://creator.douyin.com/creator-micro/content/post/video"
CREATOR_HOME_URL = "https://creator.douyin.com/"
TERMINAL_STATES = {"succeeded", "failed", "cancelled"}
FIRST_CDP_PORT = 9400


def _normalized_path(value: str | Path) -> str:
    return os.path.normcase(os.path.abspath(os.path.expandvars(str(value))))


def _process_port_and_profile(process: psutil.Process) -> tuple[int, str] | None:
    try:
        arguments = process.cmdline()
    except (psutil.AccessDenied, psutil.NoSuchProcess):
        return None
    # Edge renderers can inherit both CDP flags and exit between page navigations.
    if any(arg == "--type" or arg.startswith("--type=") for arg in arguments):
        return None
    port = 0
    profile = ""
    for index, argument in enumerate(arguments):
        if argument.startswith("--remote-debugging-port="):
            try:
                port = int(argument.split("=", 1)[1])
            except ValueError:
                return None
        elif argument == "--remote-debugging-port" and index + 1 < len(arguments):
            try:
                port = int(arguments[index + 1])
            except ValueError:
                return None
        elif argument.startswith("--user-data-dir="):
            profile = argument.split("=", 1)[1]
        elif argument == "--user-data-dir" and index + 1 < len(arguments):
            profile = arguments[index + 1]
    if not port:
        return None
    return port, _normalized_path(profile) if profile else ""


def _process_for_port(port: int) -> tuple[psutil.Process, str] | None:
    for process in psutil.process_iter(["name"]):
        try:
            if "msedge" not in (process.info["name"] or "").lower():
                continue
            details = _process_port_and_profile(process)
            if details and details[0] == port:
                return process, details[1]
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    return None


def _port_accepts_connections(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def _allocate_cdp_port(used: set[int]) -> int:
    for port in range(FIRST_CDP_PORT, 65536):
        if port not in used and not _port_accepts_connections(port):
            return port
    raise ApiError(503, "no_cdp_ports", "没有可用的 Edge 调试端口")


def _terminate_process_tree(process: psutil.Process) -> None:
    try:
        children = process.children(recursive=True)
    except (psutil.AccessDenied, psutil.NoSuchProcess):
        children = []
    targets = children + [process]
    for child in reversed(targets):
        try:
            child.terminate()
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            pass
    _, alive = psutil.wait_procs(targets, timeout=8)
    for child in alive:
        try:
            child.kill()
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            pass
    if alive:
        _, remaining = psutil.wait_procs(alive, timeout=8)
        if remaining:
            raise RuntimeError("Edge 进程未能关闭")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass
class Account:
    key: str
    name: str
    user_id: str
    port: int
    profile: Path
    enabled: bool

    def public(self) -> dict[str, Any]:
        return {
            "id": self.key,
            "name": self.name,
            "user_id": self.user_id,
            "port": self.port,
            "enabled": self.enabled,
            "profile_directory": self.profile.name,
            "profile_path": str(self.profile),
        }


@dataclass
class ScanJob:
    id: str
    account_id: str
    account_name: str
    expected_user_id: str
    state: str = "queued"
    message: str = "等待开始"
    error_code: str = ""
    requested_at: str = ""
    started_at: str = ""
    finished_at: str = ""
    verified_user_id: str = ""
    callback_state: str = "not_requested"
    auth_invalid: bool = False
    cancel_requested: bool = False
    profile_path: str = ""
    mode: str = "reauthorize"
    business_account_id: str = ""
    verified_account_id: str = ""
    registered_account_id: str = ""
    cdp_port: int = 0
    account_profile: dict[str, Any] | None = None
    profile_sync_error: str = ""
    old_profile_path: str = ""
    cleanup_pending: bool = False

    def public(self) -> dict[str, Any]:
        return asdict(self)


class ProfileLease:
    """跨扫码与上传进程的独占锁；锁文件保留，进程退出自动释放。"""
    def __init__(self, profile: Path):
        self.profile = Path(profile).resolve()
        self.handle = None

    def acquire(self, *, create: bool = False):
        lock_root=APP_DIR / '.profile-locks'
        lock_root.mkdir(parents=True,exist_ok=True)
        lock_path=lock_root / (hashlib.sha256(self.profile.name.casefold().encode()).hexdigest()+'.lock')
        handle = lock_path.open("a+b")
        try:
            if handle.tell() == 0:
                handle.write(b"0"); handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise ApiError(409, "profile_busy", "该账号正在扫码或上传，请等待当前任务结束")
        self.handle = handle
        try:
            if create:
                self.profile.mkdir(parents=True, exist_ok=True)
            if not self.profile.is_dir():
                raise ApiError(404, "profile_not_found", "登录态目录不存在，请重新授权")
        except BaseException:
            self.release()
            raise
        return self

    def release(self):
        if self.handle is not None:
            self.handle.close()
            self.handle = None


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def normalize_base_url(value: Any, *, allow_empty: bool = False) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("必须是 http/https URL")
    if parsed.username or parsed.password:
        raise ValueError("URL 不能包含用户名或密码")
    return text.rstrip("/")


def find_edge(configured: str = "") -> Path:
    candidates = []
    if configured:
        candidates.append(Path(os.path.expandvars(os.path.expanduser(configured))))
    found = shutil.which("msedge.exe")
    if found:
        candidates.append(Path(found))
    candidates.extend([
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ])
    for path in candidates:
        if path.is_file():
            return path
    raise RuntimeError("找不到 Microsoft Edge，请在 config.json 配置 edge_path")


class BrowserSession:
    """Connect one account's CDP port to its persistent Edge profile."""

    def __init__(self, profile: Path, *, port: int = 0, edge_path: Path | None = None,
                 headless: bool = False, close_existing: bool = False):
        self.profile = Path(profile).resolve()
        self.port = int(port or 0)
        self.edge_path = Path(edge_path) if edge_path else None
        self.playwright = sync_playwright().start()
        self._closed = False
        self.browser = None
        self.context = None
        self._process: subprocess.Popen | None = None
        self._shutdown_process: psutil.Process | None = None
        try:
            if self.port:
                self._connect_account_edge(headless, close_existing)
            else:
                self.context = self.playwright.chromium.launch_persistent_context(
                    user_data_dir=str(profile),
                    channel="msedge",
                    headless=headless,
                    args=["--disable-blink-features=AutomationControlled"],
                )
                self.browser = self.context.browser
            pages = self.context.pages
            self.page = pages[0] if pages else self.context.new_page()
            self.page.set_default_timeout(30000)
        except Exception:
            if self.port:
                self.shutdown()
            elif self.context is not None:
                try:
                    self.context.close()
                except Exception:
                    pass
                self.playwright.stop()
            else:
                self.playwright.stop()
            raise

    def _connect_account_edge(self, headless: bool, close_existing: bool) -> None:
        current = _process_for_port(self.port)
        if _port_accepts_connections(self.port):
            if not current or current[1] != _normalized_path(self.profile):
                raise ApiError(409, "cdp_port_busy", f"Edge 端口 {self.port} 已被其他浏览器或登录态占用")
            if close_existing:
                self._shutdown_process = current[0]
        else:
            edge = self.edge_path or find_edge()
            arguments = [
                str(edge),
                f"--remote-debugging-port={self.port}",
                f"--user-data-dir={self.profile}",
                "--remote-allow-origins=*",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-session-crashed-bubble",
                "--restore-last-session=false",
            ]
            if headless:
                arguments.append("--headless=new")
            arguments.append(CREATOR_HOME_URL)
            self.profile.mkdir(parents=True, exist_ok=True)
            self._process = subprocess.Popen(
                arguments, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            self._shutdown_process = psutil.Process(self._process.pid)
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                if self._process.poll() is not None:
                    raise RuntimeError(f"Edge 在端口 {self.port} 启动失败")
                if _port_accepts_connections(self.port):
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError(f"Edge 在端口 {self.port} 启动超时")
            current = _process_for_port(self.port)
            if not current or current[1] != _normalized_path(self.profile):
                raise ApiError(409, "cdp_profile_mismatch", f"Edge 端口 {self.port} 未绑定到指定登录态")
            self._shutdown_process = current[0]

        self.browser = self.playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{self.port}")
        if not self.browser.contexts:
            raise RuntimeError(f"Edge 端口 {self.port} 没有可用的持久化上下文")
        self.context = self.browser.contexts[0]

    @property
    def is_connected(self) -> bool:
        if self._closed:
            return False
        try:
            return bool(self.browser and self.browser.is_connected() and not self.page.is_closed())
        except Exception:
            return False

    def evaluate(self, expression: str, await_promise: bool = False,
                 timeout: int = 30) -> Any:
        """Evaluate JavaScript in the account page with a bounded wait."""
        timeout_ms = max(1, int(timeout * 1000))
        expression_with_timeout = (
            "Promise.race([(" + expression + "), "
            "new Promise((_, reject) => setTimeout(() => "
            "reject(new Error('Page evaluation timed out')), " + str(timeout_ms) + "))])"
        )
        deadline = time.monotonic() + timeout
        while True:
            try:
                return self.page.evaluate(expression_with_timeout)
            except Exception as error:
                message = str(error).lower()
                navigation_race = any(marker in message for marker in (
                    "execution context was destroyed",
                    "cannot find context with specified id",
                    "most likely because of a navigation",
                ))
                if not navigation_race or time.monotonic() >= deadline:
                    raise
                time.sleep(0.2)

    def navigate_creator(self, url: str, timeout: int = 25) -> None:
        self.page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)

    def cookies(self) -> list[dict[str, Any]]:
        return self.context.cookies()

    def cookie_dict(self) -> dict[str, str]:
        return {c["name"]: c["value"] for c in self.cookies()
                if c.get("domain", "").lstrip(".") == "douyin.com" or c.get("domain", "").endswith(".douyin.com")}

    def bring_to_front(self) -> None:
        if self.is_connected:
            self.page.bring_to_front()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if not self.port:
            try:
                self.context.close()
            except Exception:
                pass
        self.playwright.stop()

    def shutdown(self) -> None:
        """Close only the Edge process using this exact account port and profile."""
        process = self._shutdown_process
        try:
            if process is not None and process.is_running():
                if self.browser is not None:
                    try:
                        self.browser.new_browser_cdp_session().send("Browser.close")
                    except Exception:
                        # Edge may disconnect before acknowledging Browser.close.
                        pass
                try:
                    process.wait(timeout=5)
                except psutil.TimeoutExpired:
                    _terminate_process_tree(process)
        finally:
            self.close()


class LoginVerifier:
    def __init__(self, upload_project: Path):
        self.upload_project = upload_project

    def get_sts(self, cookies: dict[str, str]) -> tuple[Any, Any, Any, str]:
        from platform_api import get_sts
        ak, sk, st, uid = get_sts(cookies)
        return ak, sk, st, str(uid or "")

    def verify(self, browser: BrowserSession) -> str:
        cookies = browser.cookie_dict()
        if not cookies.get("sessionid") and not cookies.get("sessionid_ss"):
            raise ApiError(409, "not_logged_in", "尚未扫码登录")
        try:
            _ak, _sk, _st, uid = self.get_sts(cookies)
        except RuntimeError as error:
            if (re.search(r'''["']status_code["']\s*:\s*8\b''', str(error))
                    or "用户未登录" in str(error)):
                raise ApiError(409, "not_logged_in", "登录态已失效，请重新扫码") from None
            raise
        if not uid:
            raise ApiError(409, "identity_missing", "登录成功但未取得账号 ID")
        return uid

    def identity(self, browser: BrowserSession) -> tuple[str, str]:
        profile = self.profile(browser)
        return profile["user_id"], profile["account_id"]

    def profile(self, browser: BrowserSession, verified_uid: str = "") -> dict[str, Any]:
        uid = verified_uid or self.verify(browser)
        headers = {"Referer": HOME_URL, "User-Agent": "Mozilla/5.0"}
        token = os.environ.get("DOUYIN_CREATOR_ACCESS_TOKEN", "")
        if token:
            headers["Access-Token"] = token
        response = requests.get("https://creator.douyin.com/aweme/v1/creator/user/info/",
                                cookies=browser.cookie_dict(), headers=headers, timeout=10)
        response.raise_for_status()
        payload = response.json()
        if payload.get("status_code") == 8 or str(payload.get("status_code")) == '8':
            raise ApiError(409, "not_logged_in", "登录态已失效，请重新扫码")
        if payload.get("status_code") not in (None, 0):
            raise ApiError(502, "profile_unavailable", "平台暂未返回账号资料")
        profile = payload.get("user_profile") or {}
        account_id = str(profile.get("unique_id") or "").strip()
        if not account_id or len(account_id) > 64:
            raise ApiError(409, "identity_missing", "未取得抖音号，暂不能绑定中台账号")
        def count(key: str) -> int | None:
            value = profile.get(key)
            if isinstance(value, bool) or value is None:
                return None
            try:
                number = int(value)
                return number if 0 <= number <= 9007199254740991 and str(number) == str(value) else None
            except (ValueError, TypeError):
                return None

        avatar = profile.get("avatar_url")
        if isinstance(avatar, dict):
            avatar = next(iter(avatar.get("url_list") or []), None)
        if not isinstance(avatar, str) or urlparse(avatar).scheme not in ("http", "https"):
            avatar = None
        return {"account_id": account_id, "user_id": uid,
                "nickname": str(profile.get("nick_name") or "").strip() or None,
                "avatar_url": avatar, "followers": count("follower_count"),
                "following_count": count("following_count"), "total_favorited": count("total_favorited"),
                "signature": profile.get("signature") if isinstance(profile.get("signature"), str) else None,
                "region": profile.get("location") if isinstance(profile.get("location"), str) else None,
                "collected_at": now_iso()}


class ScanService:
    def __init__(self, config_path: Path):
        self.config_path = config_path.resolve()
        self.config = read_json(self.config_path)
        self.lock = threading.RLock()
        self.jobs: dict[str, ScanJob] = {}
        self.account_locks: dict[str, threading.Lock] = {}
        self.active_by_account: dict[str, str] = {}
        self.workers = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="scan")
        self.stopping = threading.Event()
        self.idempotency: dict[str, str] = {}
        self._validate_config()
        self.verified_jobs_path = APP_DIR.parent.parent / '.tools' / 'scan-verified-jobs.json'
        if self.verified_jobs_path.is_file():
            for item in read_json(self.verified_jobs_path):
                if item.get('mode') == 'enroll' and item.get('state') == 'succeeded':
                    job = ScanJob(**{key: value for key, value in item.items() if key in ScanJob.__dataclass_fields__})
                    self.jobs[job.id] = job

    def _persist_verified(self) -> None:
        path = getattr(self, 'verified_jobs_path', None)
        if not path:
            return
        with self.lock:
            jobs = [job.public() for job in self.jobs.values() if job.mode == 'enroll' and job.state == 'succeeded']
            atomic_write_json(path, jobs)

    def _validate_config(self) -> None:
        accounts_path = Path(os.path.expandvars(self.config["accounts_file"])).resolve()
        if not accounts_path.is_file():
            atomic_write_json(accounts_path, [])
        project = Path(os.path.expandvars(self.config["upload_project"])).resolve()
        if not (project / "platform_api.py").is_file():
            raise RuntimeError(f"upload_project 中缺少中台平台适配模块: {project}")
        if not str(self.config.get("api_token", "")).strip():
            raise RuntimeError("必须配置 api_token")
        self.accounts_path = accounts_path
        self.upload_project = project
        self.edge = find_edge(str(self.config.get("edge_path", "")))
        self.callback_url = normalize_base_url(self.config.get("callback_url", ""), allow_empty=True)
        self.callback_token = str(self.config.get("callback_token", ""))
        self.allowed_origins = set(self.config.get("allowed_origins", []))
        self.allow_origins = set(self.config.get("allow_origins", []))
        self.wait_seconds = max(30, min(1800, int(self.config.get("scan_timeout_seconds", 600))))
        self.poll_seconds = max(1.0, float(self.config.get("poll_interval_seconds", 2)))
        self.verifier = LoginVerifier(project)

    @staticmethod
    def _repair_missing_ports(data: list[dict[str, Any]]) -> bool:
        used: set[int] = set()
        missing: list[dict[str, Any]] = []
        for item in data:
            try:
                port = int(item.get("cdp_port") or 0)
            except (TypeError, ValueError):
                port = 0
            if port <= 0:
                missing.append(item)
                continue
            if port in used:
                raise RuntimeError(f"账号配置存在重复 cdp_port: {port}")
            used.add(port)
        for item in missing:
            port = _allocate_cdp_port(used)
            item["cdp_port"] = port
            used.add(port)
        return bool(missing)

    def accounts(self) -> list[Account]:
        with registry_lock(self.accounts_path):
            data = read_json(self.accounts_path)
            if not isinstance(data, list):
                raise RuntimeError("accounts_file 必须是账号数组")
            if self._repair_missing_ports(data):
                atomic_write_json(self.accounts_path, data)
        result = []
        for item in data:
            if not isinstance(item, dict):
                continue
            uid = str(item.get("user_id") or "").strip()
            name = str(item.get("name") or "").strip()
            try:
                port = int(item.get("cdp_port") or 0)
            except (TypeError, ValueError):
                port = 0
            profile_value = str(item.get("user_data_dir") or "").strip()
            profile = Path(profile_value)
            if not profile.is_absolute():
                profile = self.upload_project / profile
            if not uid or not profile_value or port <= 0:
                raise RuntimeError("账号配置必须包含 user_id、cdp_port 和 user_data_dir")
            key = uid or name or profile.name
            result.append(Account(key, name, uid, port, profile.resolve(), bool(item.get("enabled", True))))
        for field in ("key", "profile", "port"):
            if len({getattr(a, field) for a in result}) != len(result):
                raise RuntimeError(f"账号配置存在重复 {field}")
        return result

    def find_account(self, account_id: str) -> Account:
        wanted = str(account_id or "").strip().lower()
        if not wanted:
            raise ApiError(400, "missing_account", "缺少账号标识")
        for account in self.accounts():
            aliases = {account.key.lower(), account.name.lower()}
            if account.port:
                aliases.add(str(account.port))
            if account.user_id:
                aliases.add(account.user_id.lower())
            if wanted in aliases:
                return account
        raise ApiError(404, "account_not_found", f"账号不存在: {account_id}")

    def launch(self, account: Account, *, close_existing: bool = False) -> BrowserSession:
        account.profile.mkdir(parents=True, exist_ok=True)
        print(f"[launch] 账号={account.name} port={account.port} profile={account.profile}", flush=True)
        browser = BrowserSession(account.profile, port=account.port, edge_path=self.edge,
                                 close_existing=close_existing)
        try:
            browser.navigate_creator(CREATOR_HOME_URL, timeout=45)
            browser.page.wait_for_timeout(3000)
            return browser
        except Exception:
            browser.shutdown()
            raise

    def create_job(self, account_id: str, idempotency_key: str = "", profile_root: str = "") -> ScanJob:
        account = self.find_account(account_id)
        if profile_root:
            root = Path(profile_root)
            if not root.is_absolute():
                raise ApiError(400, "invalid_profile_root", "登录态根目录必须为绝对路径")
            root = root.resolve()
            target = (root / account.profile.name).resolve()
            if target.parent != root:
                raise ApiError(400, "invalid_profile_path", "账号目录不能超出登录态根目录")
            account.profile = target
        if not account.enabled:
            raise ApiError(409, "account_disabled", "该账号已停用")
        with self.lock:
            if idempotency_key and idempotency_key in self.idempotency:
                return self.jobs[self.idempotency[idempotency_key]]
            active_id = self.active_by_account.get(account.key)
            if active_id:
                active = self.jobs.get(active_id)
                if active and active.state not in TERMINAL_STATES:
                    raise ApiError(409, "scan_already_running", "该账号已有扫码任务")
            job = ScanJob(str(uuid.uuid4()), account.key, account.name, account.user_id,
                          requested_at=now_iso())
            job.profile_path = str(account.profile)
            self.jobs[job.id] = job
            self.active_by_account[account.key] = job.id
            if idempotency_key:
                self.idempotency[idempotency_key] = job.id
            self.workers.submit(self._run_job, job.id)
            return job

    def create_enrollment(self, account_id: str, request_id: str, profile_root: str) -> ScanJob:
        try:
            job_id = str(uuid.UUID(request_id))
        except (ValueError, TypeError, AttributeError):
            raise ApiError(400, "invalid_request_id", "新增扫码需要有效请求 ID")
        root = Path(profile_root)
        if not profile_root or not root.is_absolute() or len(account_id) > 64:
            raise ApiError(400, "invalid_profile_root", "登录态根目录或账号 ID 无效")
        root = root.resolve()
        with self.lock:
            if job_id in self.jobs:
                job = self.jobs[job_id]
                if job.mode != "enroll" or job.business_account_id != account_id:
                    raise ApiError(409, "request_conflict", "请求 ID 已用于其他扫码任务")
                return job
            for job in self.jobs.values():
                if account_id and job.mode == "enroll" and job.business_account_id == account_id and job.state not in TERMINAL_STATES:
                    raise ApiError(409, "scan_already_running", "该账号已有新增扫码任务")
            with registry_lock(self.accounts_path):
                data = read_json(self.accounts_path)
                if not isinstance(data, list):
                    raise ApiError(409, "accounts_format", "账号配置文件格式无效")
                if self._repair_missing_ports(data):
                    atomic_write_json(self.accounts_path, data)
                old = next((row for row in data if row.get("account_id") == account_id), None)
                previous_profile = str(old.get("user_data_dir") or "") if old else ""
                previous_name = Path(previous_profile).name if previous_profile else ""
                profile_name = previous_name if previous_name.startswith("edge-") else "edge-" + job_id
                profile_path = root / profile_name
                used_ports = {int(row["cdp_port"]) for row in data if int(row.get("cdp_port") or 0) > 0}
                active_ports = {job.cdp_port for job in self.jobs.values()
                                if job.cdp_port > 0 and job.state not in TERMINAL_STATES}
                old_port = int(old.get("cdp_port") or 0) if old else 0
                current = _process_for_port(old_port) if old_port else None
                profile_matches = bool(current and current[1] == _normalized_path(profile_path))
                port_in_use_by_other = _port_accepts_connections(old_port) and not profile_matches if old_port else False
                if old_port and old_port not in active_ports and not port_in_use_by_other:
                    cdp_port = old_port
                else:
                    cdp_port = _allocate_cdp_port(used_ports | active_ports)
            job = ScanJob(job_id, "enroll:" + job_id, account_id or "新增账号", "",
                          requested_at=now_iso(), profile_path=str(profile_path),
                          mode="enroll", business_account_id=account_id, cdp_port=cdp_port)
            self.jobs[job_id] = job
            self.workers.submit(self._run_enrollment, job_id)
            return job

    def _check_cancelled(self, job_id: str) -> None:
        with self.lock:
            if self.jobs[job_id].cancel_requested or self.stopping.is_set():
                raise ApiError(409, "cancelled", "扫码已取消")

    def _save_enrollment(self, job: ScanJob, uid: str, account_id: str) -> None:
        target = checked_profile(job.profile_path)
        if not target.is_dir():
            raise ApiError(409, "profile_missing", "新登录态目录不存在")
        with self.lock:
            if job.registered_account_id == uid:
                self._cleanup_previous(job)
                self._persist_verified()
                return
            data = read_json(self.accounts_path)
            if not isinstance(data, list):
                raise ApiError(409, "accounts_format", "账号配置文件格式无效")
            old = next((r for r in data if r.get('account_id') == account_id), None)
            previous = checked_profile(old['user_data_dir']) if old and old.get('user_data_dir') else None
            old_lease = None
            if previous and previous != target and previous.is_dir():
                old_lease = ProfileLease(previous).acquire()
                if _browser_uses_profile(previous):
                    old_lease.release()
                    raise ApiError(409, 'profile_busy', '旧登录态正在使用，请稍后重试保存')
            try:
                with registry_lock(self.accounts_path):
                    data = read_json(self.accounts_path)
                    old = next((r for r in data if r.get('account_id') == account_id), None)
                    if old and previous and checked_profile(old['user_data_dir']) != previous:
                        raise ApiError(409, 'profile_changed', '旧登录态位置已改变，请重试保存')
                    matches = [r for r in data if str(r.get('user_id')) == uid]
                    if any(r is not old for r in matches):
                        raise ApiError(409, 'binding_conflict', '此抖音身份已经绑定其他账号')
                    row = old if old is not None else {}
                    ports = set()
                    for other in data:
                        if other is row:
                            continue
                        try:
                            ports.add(int(other.get('cdp_port') or 0))
                        except (TypeError, ValueError):
                            continue
                    upload_port = int(job.cdp_port or 0)
                    if upload_port <= 0 or upload_port in ports:
                        raise ApiError(409, 'cdp_port_conflict', '账号调试端口已被占用，请重新发起授权')
                    row.update(name=(job.account_profile or {}).get('nickname') or 'douyin-' + account_id,
                               account_id=account_id, user_id=uid, cdp_port=upload_port,
                               user_data_dir=str(target), enabled=True)
                    if old is None:
                        data.append(row)
                    atomic_write_json(self.accounts_path, data)
                    job.registered_account_id = uid
                    job.old_profile_path = str(previous) if previous and previous != target else ''
                    job.cleanup_pending = bool(job.old_profile_path)
                    self._persist_verified()
                self._cleanup_previous(job, old_lease)
                self._persist_verified()
            finally:
                if old_lease:
                    old_lease.release()

    def _cleanup_previous(self, job: ScanJob, lease: ProfileLease | None = None) -> None:
        if not job.cleanup_pending:
            return
        previous = checked_profile(job.old_profile_path)
        owned_lease = lease is None
        if owned_lease and previous.is_dir():
            lease = ProfileLease(previous).acquire()
        try:
            with registry_lock(self.accounts_path):
                rows = read_json(self.accounts_path)
                if any(row.get('user_data_dir') and Path(row['user_data_dir']).resolve() == previous for row in rows):
                    raise ApiError(409, 'profile_reused', '旧目录已被账号使用，拒绝清理')
                if previous.is_dir():
                    if previous.is_symlink() or previous.is_junction():
                        raise ApiError(409, 'unsafe_profile', '旧登录态目录不是独立目录')
                    shutil.rmtree(previous)
            job.cleanup_pending = False
            job.profile_sync_error = ''
        except OSError as error:
            job.profile_sync_error = f'旧登录态清理待重试: {type(error).__name__}'
            raise ApiError(503, 'cleanup_pending', job.profile_sync_error)
        finally:
            if owned_lease and lease:
                lease.release()

    def commit_enrollment(self, job_id: str, account_id: str, uid: str) -> ScanJob:
        with self.lock:
            job = self.jobs.get(job_id)
            if not job or job.mode != 'enroll' or job.state != 'succeeded':
                raise ApiError(409, 'job_not_verified', '扫码尚未完成身份验证')
            if job.verified_account_id != account_id or job.verified_user_id != uid:
                raise ApiError(409, 'account_mismatch', '提交身份与扫码结果不一致')
        self._save_enrollment(job, uid, account_id)
        return job

    def _run_enrollment(self, job_id: str) -> None:
        job = self.jobs[job_id]
        account = Account(job.account_id, job.account_name, "", job.cdp_port, Path(job.profile_path), True)
        browser = None
        lease = ProfileLease(account.profile)
        try:
            self._check_cancelled(job_id)
            lease.acquire(create=True)
            self.update_job(job_id, state="waiting_scan", started_at=now_iso(), message="请在新打开的 Edge 中扫码登录")
            browser = self.launch(account)
            self._bring_to_front(browser)
            deadline = time.monotonic() + self.wait_seconds
            while time.monotonic() < deadline:
                self._check_cancelled(job_id)
                if not browser.is_connected:
                    raise ApiError(409, "browser_closed", "扫码浏览器已关闭，请重新发起扫码")
                try:
                    profile = self.verifier.profile(browser)
                    uid, actual_id = profile["user_id"], profile["account_id"]
                    break
                except (ApiError, requests.RequestException, RuntimeError):
                    self.update_job(job_id, message="等待扫码并读取账号身份")
                    time.sleep(self.poll_seconds)
            else:
                raise ApiError(408, "scan_timeout", "等待扫码或读取账号身份超时")
            if job.business_account_id and actual_id != job.business_account_id:
                raise ApiError(409, "account_mismatch", "扫码账号与当前账号不一致，请扫描目标账号")
            self.update_job(job_id, state="verifying", message="正在重启浏览器验证登录态")
            browser.shutdown()
            browser = self.launch(account)
            restored = None
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                self._check_cancelled(job_id)
                try:
                    restored = self.verifier.profile(browser)
                    break
                except (ApiError, requests.RequestException, RuntimeError):
                    time.sleep(1)
            if not restored or (restored["user_id"], restored["account_id"]) != (uid, actual_id):
                raise ApiError(409, "restore_failed", "重启后未恢复同一账号身份")
            browser.shutdown()
            browser = None
            self._check_cancelled(job_id)
            self.update_job(job_id, account_profile=restored)
            self.update_job(job_id, state="succeeded", finished_at=now_iso(), verified_user_id=uid,
                            verified_account_id=actual_id, message="扫码验证通过，等待中台保存绑定")
            self._persist_verified()
        except ApiError as exc:
            self.update_job(job_id, state="cancelled" if exc.code == "cancelled" else "failed",
                            error_code=exc.code, message=exc.message, finished_at=now_iso())
        except Exception:
            self.update_job(job_id, state="failed", error_code="internal_error", message="新增扫码失败，请检查服务配置", finished_at=now_iso())
        finally:
            if browser is not None:
                try:
                    browser.shutdown()
                except Exception:
                    pass
            lease.release()
            self._callback(job_id)

    def update_job(self, job_id: str, **fields: Any) -> None:
        with self.lock:
            job = self.jobs[job_id]
            for key, value in fields.items():
                setattr(job, key, value)

    def cancel_job(self, job_id: str) -> ScanJob:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise ApiError(404, "job_not_found", "扫码任务不存在")
            if job.state in TERMINAL_STATES:
                return job
            job.cancel_requested = True
            job.message = "正在取消"
            return job

    def mark_auth_invalid(self, job_id: str) -> None:
        with self.lock:
            if self.jobs[job_id].auth_invalid:
                return
            self.update_job(job_id, auth_invalid=True)
        self._callback(job_id)

    def _run_job(self, job_id: str) -> None:
        with self.lock:
            job = self.jobs[job_id]
            account = self.find_account(job.account_id)
            if job.profile_path:
                account.profile = Path(job.profile_path)
            lock = self.account_locks.setdefault(account.key, threading.Lock())
        with lock:
            browser = None
            lease = ProfileLease(account.profile)
            try:
                lease.acquire(create=True)
                self.update_job(job_id, state="waiting_scan", started_at=now_iso(),
                                message="请在 Edge 中扫码并确认")
                browser = self.launch(account)
                self._bring_to_front(browser)
                deadline = time.monotonic() + self.wait_seconds
                while time.monotonic() < deadline:
                    with self.lock:
                        if self.jobs[job_id].cancel_requested or self.stopping.is_set():
                            raise ApiError(409, "cancelled", "扫码已取消")
                    if not browser.is_connected:
                        raise ApiError(409, "browser_closed", "扫码浏览器已关闭，请重新发起扫码")
                    try:
                        uid = self.verifier.verify(browser)
                    except ApiError as exc:
                        if exc.code != "not_logged_in":
                            raise
                        self.mark_auth_invalid(job_id)
                        self.update_job(job_id, message="等待扫码确认")
                        time.sleep(self.poll_seconds)
                        continue
                    except (requests.RequestException, RuntimeError):
                        self.update_job(job_id, message="尚未取得有效登录态，等待扫码或网络恢复")
                        time.sleep(self.poll_seconds)
                        continue
                    if uid != account.user_id:
                        self.update_job(job_id, state="verifying", verified_user_id=uid,
                                        error_code="account_mismatch", message="扫码账号与目标账号不一致")
                        raise ApiError(409, "account_mismatch",
                                       f"请扫描目标账号 {account.user_id}，当前是 {uid}")
                    break
                else:
                    raise ApiError(408, "scan_timeout", "等待扫码超时")

                self.update_job(job_id, state="verifying", verified_user_id=uid,
                                message="已扫码，正在重启验证登录态")
                browser.shutdown()
                browser = self.launch(account)
                restored = ""
                verify_deadline = time.monotonic() + 30
                while time.monotonic() < verify_deadline:
                    try:
                        restored = self.verifier.verify(browser)
                        break
                    except ApiError as error:
                        if error.code == "not_logged_in":
                            self.mark_auth_invalid(job_id)
                        time.sleep(1)
                    except (requests.RequestException, RuntimeError):
                        time.sleep(1)
                if restored != account.user_id:
                    raise ApiError(409, "restore_failed", "浏览器重启后未能恢复同一账号")
                profile = None
                for attempt in range(2):
                    try:
                        profile = self.verifier.profile(browser, verified_uid=restored)
                        break
                    except ApiError as error:
                        if error.code == "not_logged_in":
                            self.mark_auth_invalid(job_id)
                            raise
                        if attempt == 0:
                            time.sleep(1)
                    except (requests.RequestException, RuntimeError):
                        if attempt == 0:
                            time.sleep(1)
                self.update_job(job_id, account_profile=profile,
                                profile_sync_error="" if profile else "账号资料获取失败，已保留原资料")
                browser.shutdown()
                browser = None
                with self.lock, registry_lock(self.accounts_path):
                    rows=read_json(self.accounts_path)
                    for row in rows:
                        if str(row.get('user_id'))==account.user_id:
                            previous=Path(row['user_data_dir']).resolve()
                            row['user_data_dir']=str(account.profile)
                            if previous!=account.profile.resolve() and previous.name==account.profile.name and previous.name.startswith('edge-') and previous.is_dir() and not previous.is_symlink() and not previous.is_junction():
                                shutil.rmtree(previous)
                    atomic_write_json(self.accounts_path,rows)
                self.update_job(job_id, state="succeeded", finished_at=now_iso(),
                                message="登录态已恢复并验证" + ("，账号资料已同步" if profile else "；账号资料获取失败，已保留原资料"), verified_user_id=restored)
            except ApiError as exc:
                state = "cancelled" if exc.code == "cancelled" else "failed"
                self.update_job(job_id, state=state, error_code=exc.code, message=exc.message,
                                finished_at=now_iso())
            except Exception as exc:
                print("[job error]", job_id, traceback.format_exc(), file=sys.stderr)
                self.update_job(job_id, state="failed", error_code="internal_error",
                                message="扫码验证发生内部错误，请检查扫码服务日志", finished_at=now_iso())
            finally:
                if browser is not None:
                    try:
                        browser.shutdown()
                    except Exception:
                        pass
                with self.lock:
                    finished = self.jobs[job_id]
                    if finished.state not in TERMINAL_STATES:
                        finished.state = "failed"
                        finished.error_code = "interrupted"
                        finished.message = "扫码任务中断"
                        finished.finished_at = now_iso()
                    self.active_by_account.pop(account.key, None)
                lease.release()
                self._callback(job_id)

    def _bring_to_front(self, browser: BrowserSession) -> None:
        try:
            browser.bring_to_front()
        except Exception:
            pass

    def _callback(self, job_id: str) -> None:
        with self.lock:
            job = self.jobs[job_id]
            callback_url = self.callback_url
            payload = job.public()
        if not callback_url:
            return
        payload = {key: value for key, value in payload.items() if key != "cancel_requested"}
        headers = {"Content-Type": "application/json", "User-Agent": "XingtuScanService/1.0"}
        if self.callback_token:
            headers["Authorization"] = f"Bearer {self.callback_token}"
        endpoint = callback_url + "/api/login/scan-events"
        for attempt in range(3):
            try:
                response = requests.post(endpoint, json=payload, headers=headers, timeout=60)
                state = f"delivered:{response.status_code}" if response.ok else f"failed:{response.status_code}"
                self.update_job(job_id, callback_state=state)
                if response.ok:
                    return
            except requests.RequestException as exc:
                self.update_job(job_id, callback_state=f"failed:{type(exc).__name__}")
            if attempt < 2:
                self.stopping.wait(2 ** attempt)

    def status(self, job_id: str) -> ScanJob:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise ApiError(404, "job_not_found", "扫码任务不存在")
            return job

    def public_accounts(self) -> list[dict[str, Any]]:
        with self.lock:
            active = dict(self.active_by_account)
        result = []
        for account in self.accounts():
            data = account.public()
            data["active_job_id"] = active.get(account.key, "")
            result.append(data)
        return result

    def shutdown(self) -> None:
        self.stopping.set()
        self.workers.shutdown(wait=False, cancel_futures=True)


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "XingtuScan/1.0"
    scan_service: ScanService
    api_token = ""
    allowed_origins: set[str] = set()
    allow_origins: set[str] = set()

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}")

    def _origin_allowed(self) -> bool:
        origin = self.headers.get("Origin", "")
        return not origin or "*" in self.allowed_origins or origin in self.allowed_origins

    def _authorized(self) -> bool:
        if not self.api_token:
            return True
        given = self.headers.get("X-Api-Key", "")
        if secrets.compare_digest(given, self.api_token):
            return True
        authorization = self.headers.get("Authorization", "")
        expected = f"Bearer {self.api_token}"
        return secrets.compare_digest(authorization, expected)

    def _headers(self, status: int, content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Api-Key, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        origin = self.headers.get("Origin", "")
        if origin and ("*" in self.allowed_origins or origin in self.allowed_origins):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _json(self, status: int, data: Any) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._headers(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, code: str, message: str) -> None:
        self._json(status, {"ok": False, "error": {"code": code, "message": message}})

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ApiError(400, "invalid_request", "Content-Length 无效")
        if length > 65536:
            raise ApiError(413, "request_too_large", "请求体过大")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "invalid_json", "请求体必须是 JSON")
        if not isinstance(value, dict):
            raise ApiError(400, "invalid_request", "请求体必须是 JSON 对象")
        return value

    def _dispatch(self, method: str) -> None:
        if not self._origin_allowed():
            return self._error(403, "origin_denied", "Origin 不在 allowed_origins 中")
        if method == "OPTIONS":
            self._headers(HTTPStatus.NO_CONTENT)
            self.end_headers()
            return
        if not self._authorized():
            return self._error(401, "unauthorized", "缺少或错误的 API Token")
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path.startswith("/api/login/scan"):
            return self._error(HTTPStatus.GONE, "scan_disabled", "扫码登录已停用，请通过登录态导入工具添加账号")
        if path in ("", "/"):
            return self._json(200, {"ok": True, "service": "xingtu-scan"})
        try:
            if path == "/health" and method == "GET":
                return self._json(200, {"ok": True, "service": "xingtu-scan", "version": "1.0"})
            if path == "/api/login/scan" and method == "POST":
                body = self._body()
                requested = str(body.get("account_id") or body.get("user_id") or "").strip()
                existing = next((row for row in read_json(self.scan_service.accounts_path)
                                 if row.get('account_id') == requested or str(row.get('user_id')) == requested), None)
                account_id = str(existing.get('account_id') if existing else requested)
                idem = str(body.get("idempotency_key") or self.headers.get("Idempotency-Key", "") or uuid.uuid4())
                profile_root = str(body.get("profile_root") or "").strip()
                job = self.scan_service.create_enrollment(account_id, idem, profile_root)
                return self._json(HTTPStatus.ACCEPTED, {"ok": True, "job": job.public()})
            if path == "/api/login/scan/new" and method == "POST":
                body = self._body()
                job = self.scan_service.create_enrollment(str(body.get("account_id") or ""),
                    str(body.get("idempotency_key") or ""), str(body.get("profile_root") or ""))
                return self._json(HTTPStatus.ACCEPTED, {"ok": True, "job": job.public()})
            if path.startswith("/api/login/scan/") and path.endswith("/commit") and method == "POST":
                job_id = path.removeprefix("/api/login/scan/").removesuffix("/commit").strip("/")
                body = self._body()
                job = self.scan_service.commit_enrollment(job_id, str(body.get('account_id') or ''), str(body.get('user_id') or ''))
                return self._json(200, {"ok": True, "job": job.public()})
            if path == "/api/login/scan" and method == "GET":
                return self._json(200, {"ok": True, "profile_storage_version": 2, "accounts": self.scan_service.public_accounts()})
            if path == "/api/login/scan/status" and method == "GET":
                job_id = (parse_qs(parsed.query).get("job_id") or [""])[0]
                return self._json(200, {"ok": True, "job": self.scan_service.status(job_id).public()})
            if path.startswith("/api/login/scan/") and path.endswith("/cancel") and method == "POST":
                job_id = path.removeprefix("/api/login/scan/").removesuffix("/cancel").strip("/")
                return self._json(200, {"ok": True, "job": self.scan_service.cancel_job(job_id).public()})
            return self._error(404, "not_found", "接口不存在")
        except ApiError as exc:
            return self._error(exc.status, exc.code, exc.message)
        except (ValueError, RuntimeError) as exc:
            return self._error(400, "invalid_request", str(exc))
        except Exception:
            print(traceback.format_exc(), file=sys.stderr)
            return self._error(500, "internal_error", "服务内部错误")

    def do_OPTIONS(self) -> None:
        self._dispatch("OPTIONS")

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def _dashboard(self) -> None:
        dashboard = APP_DIR / "dashboard.html"
        body = dashboard.read_bytes()
        self._headers(200, "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def create_handler(service: ScanService) -> type[ApiHandler]:
    class BoundHandler(ApiHandler):
        scan_service = service
        api_token = str(service.config.get("api_token", ""))
        allowed_origins = service.allowed_origins
        allow_origins = service.allow_origins
    return BoundHandler


def main() -> int:
    parser = argparse.ArgumentParser(description="Xingtu account scan service")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--host", default="")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--print-token", action="store_true")
    args = parser.parse_args()
    try:
        service = ScanService(Path(args.config))
        if args.print_token:
            print(service.config.get("api_token", ""))
        host = args.host or str(service.config.get("bind_host", "127.0.0.1"))
        port = args.port or int(service.config.get("port", 18765))
        if host not in ("127.0.0.1", "localhost", "::1"):
            print("[warning] 非回环地址会暴露扫码接口；请仅通过受信任网络访问", file=sys.stderr)
        server = ThreadingHTTPServer((host, port), create_handler(service))
        server.daemon_threads = True
        print(f"Xingtu scan service: http://{host}:{port}/")
        print(f"Accounts: {service.accounts_path}")
        print(f"Profiles: {len(service.public_accounts())} accounts")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("stopping...")
        finally:
            server.shutdown()
            server.server_close()
            service.shutdown()
        return 0
    except Exception as exc:
        print(f"startup failed: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
