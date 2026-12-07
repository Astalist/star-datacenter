"""One profile / one media directory uploader with cross-process deduplication.

This is a deliberately small orchestration layer around the existing upload
project.  Each process owns one profile and one directory, while all processes
share the same SQLite database and file leases.  The defaults are read-only;
passing --run is required before a task can be accepted or published.
"""
from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from media_tools import configure_media_tools
CONFIG_PATH = ROOT / "services" / "direct-upload" / "config.json"
PROCESS_RUN_ID = uuid.uuid4().hex
TASK_ID_RE = re.compile(r"(?<!\d)(\d{18,20})(?!\d)")
# Legacy DateTime strings can follow the task ID.  Search the whole stem so a
# YYYYMMDD_HHMMSS coordinate that precedes the task ID is accepted too.
TIME_RE = re.compile(
    r"(?<!\d)(20\d{6}_\d{6}|20\d{2}-\d{2}-\d{2}-\d{6})(?!\d)"
)
# Older export names append a millisecond script timestamp after the calendar
# coordinate. It is a separate uniqueness dimension: two files can share the
# same task/date/episode but still be distinct exports.
SCRIPT_TS_RE = re.compile(r"(?<!\d)(\d{13})(?!\d)")
EPISODE_RE = re.compile(r"(?:_|\s)(\d{1,4})$|第\s*(\d+)\s*[集话]")
MULTIPLE_DRAMA_RE = re.compile(r"《([^》]+)》")


class ConfigError(RuntimeError):
    pass


class DuplicateMedia(RuntimeError):
    pass


class FileLease:
    """A process-wide, cross-process exclusive lease using an OS file lock."""

    def __init__(self, path: Path, message: str = "资源正在被另一个上传程序使用"):
        self.path = Path(path)
        self.message = message
        self.handle = None

    def acquire(self, timeout: float = 0):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        deadline = time.monotonic() + max(0, timeout)
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.handle = handle
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    handle.close()
                    raise RuntimeError(self.message) from None
                time.sleep(0.05)

    def release(self):
        if self.handle is not None:
            self.handle.close()
            self.handle = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.release()


def stable_key(value: str) -> str:
    return hashlib.sha256(value.casefold().encode("utf-8")).hexdigest()[:32]


def load_config(path: Path = CONFIG_PATH) -> dict:
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError as error:
        raise ConfigError(f"配置文件不存在: {path}") from error
    except json.JSONDecodeError as error:
        raise ConfigError(f"配置文件不是有效 JSON: {path}: {error}") from error
    project = Path(str(config.get("uploadProject") or "")).expanduser()
    if not str(project) or not project.is_dir():
        raise ConfigError("uploadProject 必须是现有旧上传器的绝对目录")
    state = Path(str(config.get("stateDir") or "")).expanduser()
    if not str(state):
        raise ConfigError("stateDir 不能为空")
    if not state.is_absolute():
        state = (ROOT / state).resolve()
    patterns = config.get("filePatterns") or ["*.mp4"]
    if not isinstance(patterns, list) or not all(isinstance(x, str) and x.strip() for x in patterns):
        raise ConfigError("filePatterns 必须是非空字符串数组")
    return {**config, "uploadProject": project.resolve(), "stateDir": state.resolve(), "filePatterns": patterns}


def normalize_profile(value: str) -> Path:
    profile = Path(value).expanduser()
    if not profile.is_absolute():
        raise ConfigError("--profile 必须是绝对路径")
    profile = profile.resolve()
    if not profile.is_dir():
        raise ConfigError(f"profile 目录不存在: {profile}")
    if not any((profile / name).exists() for name in ("Local State", "Preferences", "Default")):
        raise ConfigError("profile 目录不像 Edge 用户数据目录，需要指定具体 profile 子目录")
    return profile


def normalize_directory(value: str) -> Path:
    directory = Path(value).expanduser()
    if not directory.is_absolute():
        raise ConfigError("--upload-dir 必须是绝对路径")
    directory = directory.resolve()
    if not directory.is_dir():
        raise ConfigError(f"上传目录不存在: {directory}")
    return directory


def parse_media_name(filename: str) -> dict:
    """Extract task, drama, unique timestamp, and episode from the filename."""
    stem = Path(filename).stem
    task = TASK_ID_RE.search(stem)
    if not task:
        raise ValueError("文件名未找到 18-20 位任务 ID")
    prefix = stem[: task.start()].rstrip("- _")
    coordinate_match = TIME_RE.search(stem)
    search_from = coordinate_match.end() if coordinate_match else task.end()
    script_search = stem[search_from:]
    timestamp_match = SCRIPT_TS_RE.search(script_search)
    script_timestamp = timestamp_match.group(1) if timestamp_match else ""
    coordinate_source = "calendar"
    if coordinate_match:
        coordinate = coordinate_match.group(1)
        if "-" in coordinate:
            year, month, day, clock = coordinate.split("-")
            coordinate = f"{year}{month}{day}_{clock}"
        suffix = stem[coordinate_match.end() :]
    elif script_timestamp:
        try:
            coordinate = datetime.fromtimestamp(int(script_timestamp) / 1000).strftime("%Y%m%d_%H%M%S")
        except (OverflowError, OSError, ValueError) as error:
            raise ValueError(f"13 位脚本时间戳无效: {script_timestamp}") from error
        coordinate_source = "script_timestamp"
        suffix = stem[task.end() :]
    else:
        raise ValueError(
            "文件名未找到 YYYYMMDD_HHMMSS、YYYY-MM-DD-HHMMSS 或 13 位脚本时间戳"
        )
    try:
        datetime.strptime(coordinate, "%Y%m%d_%H%M%S")
    except ValueError as error:
        raise ValueError(f"时间坐标无效: {coordinate}") from error
    episode_text = suffix
    if timestamp_match:
        timestamp_start = timestamp_match.start()
        timestamp_end = timestamp_match.end()
        episode_text = suffix[:timestamp_start] + suffix[timestamp_end:]
    episode = ""
    match = EPISODE_RE.search(episode_text)
    if match:
        episode = match.group(1) or match.group(2) or ""
    bracketed = MULTIPLE_DRAMA_RE.findall(prefix)
    if len(set(bracketed)) == 1:
        drama = bracketed[0]
    elif bracketed:
        raise ValueError("剧名片段中存在多个不同《剧名》")
    else:
        drama = prefix.strip()
    if not drama:
        raise ValueError("文件名任务 ID 前缺少剧名")
    # Episode/unique coordinate is intentionally part of this identity.  The
    # same task can legitimately have several videos; the full media file must
    # remain globally unique while the drama is used for the publish title.
    identity = f"{task.group(1)}|{coordinate}|{episode}|{script_timestamp}"
    return {
        "file": filename,
        "task_id": task.group(1),
        "drama": drama.strip(),
        "coordinate": coordinate,
        "coordinate_source": coordinate_source,
        "episode": episode,
        "script_timestamp": script_timestamp,
        "media_key": stable_key(identity),
    }


def build_title(drama: str, title_pool: list[str], max_chars: int = 30) -> str:
    """Prefix the normal publish copy with the drama name under the 30-char limit."""
    drama = " ".join(str(drama or "").split()).strip("《》 ")
    if not drama:
        raise ValueError("发布标题缺少剧名")
    candidates = []
    for item in [*title_pool, "短剧推荐"]:
        text = " ".join(str(item or "").split()).strip()
        if text and not text.startswith(drama):
            candidates.append(f"{drama}｜{text}")
    if not candidates:
        return drama[:max_chars]
    return min(candidates, key=lambda value: (len(value) > max_chars, len(value))) [:max_chars].rstrip(
        "-_ ，,。；;：:｜"
    )


def classify_publish_result(result) -> str:
    """Classify whether a publish response is safe to retry.

    A response without a recognizable create status might still represent a
    request that reached the platform.  Such a response is retained as
    ``uncertain`` so another process never publishes the same media again.
    """
    if not isinstance(result, dict):
        return "uncertain"
    create = result.get("create")
    if isinstance(create, dict) and "status_code" in create:
        status = create.get("status_code")
        if status == 0:
            return "success"
        if status == -3013059:
            # The legacy uploader retries once with local covers.
            return "cover_retry"
        return "releasable_failure"
    if "error" in result:
        return "uncertain"
    return "uncertain"


class UploadState:
    """SQLite-backed global deduplication and per-process evidence."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._schema_ready = False
        self._schema_guard = threading.Lock()

    def _ensure_schema(self):
        """Initialize/upgrade the shared database exactly once per process.

        DDL and ``journal_mode=WAL`` require a write lock and can fail on a
        busy WAL even with a long busy timeout.  Holding one cross-process
        migration lease makes simultaneous starts deterministic, while the
        ordinary upload transaction stays small and concurrent.
        """
        if self._schema_ready:
            return
        with self._schema_guard:
            if self._schema_ready:
                return
            schema_lease = FileLease(
                self.path.with_name(self.path.name + ".schema.lock"),
                "上传台账初始化繁忙",
            ).acquire(timeout=60)
            try:
                db = sqlite3.connect(self.path, timeout=30)
                db.row_factory = sqlite3.Row
                try:
                    db.execute("PRAGMA busy_timeout=30000")
                    db.execute("PRAGMA journal_mode=WAL")
                    db.execute("PRAGMA synchronous=FULL")
                    db.executescript("""
                        CREATE TABLE IF NOT EXISTS uploads (
                            media_key TEXT PRIMARY KEY,
                            file_name TEXT NOT NULL,
                            task_id TEXT NOT NULL,
                            drama TEXT NOT NULL,
                            coordinate TEXT NOT NULL,
                            episode TEXT NOT NULL DEFAULT '',
                            script_timestamp TEXT NOT NULL DEFAULT '',
                            title TEXT NOT NULL,
                            profile TEXT NOT NULL,
                            upload_dir TEXT NOT NULL,
                            state TEXT NOT NULL,
                            run_id TEXT NOT NULL DEFAULT '',
                            item_id TEXT NOT NULL DEFAULT '',
                            video_id TEXT NOT NULL DEFAULT '',
                            created_at TEXT NOT NULL,
                            updated_at TEXT NOT NULL
                        );
                        CREATE INDEX IF NOT EXISTS uploads_task ON uploads(task_id);
                        CREATE TABLE IF NOT EXISTS rejects (
                            path_key TEXT PRIMARY KEY,
                            file_name TEXT NOT NULL,
                            reason TEXT NOT NULL,
                            updated_at TEXT NOT NULL
                        );
                        CREATE TABLE IF NOT EXISTS metadata (
                            key TEXT PRIMARY KEY,
                            value TEXT NOT NULL
                        );
                    """)
                    columns = {row[1] for row in db.execute("PRAGMA table_info(uploads)").fetchall()}
                    if "run_id" not in columns:
                        db.execute("ALTER TABLE uploads ADD COLUMN run_id TEXT NOT NULL DEFAULT ''")
                    if "script_timestamp" not in columns:
                        db.execute("ALTER TABLE uploads ADD COLUMN script_timestamp TEXT NOT NULL DEFAULT ''")
                    migrated = db.execute(
                        "SELECT value FROM metadata WHERE key='script_timestamp_migration_v1'"
                    ).fetchone()
                    if not migrated:
                        rows = db.execute(
                            "SELECT media_key,file_name FROM uploads WHERE script_timestamp=''"
                        ).fetchall()
                        for row in rows:
                            try:
                                parsed = parse_media_name(Path(row["file_name"]).name)
                            except ValueError:
                                continue
                            if parsed["script_timestamp"]:
                                db.execute(
                                    "UPDATE uploads SET script_timestamp=? WHERE media_key=?",
                                    (parsed["script_timestamp"], row["media_key"]),
                                )
                        db.execute(
                            "INSERT INTO metadata(key,value) "
                            "VALUES('script_timestamp_migration_v1','done')"
                        )
                    db.execute("DROP INDEX IF EXISTS uploads_coordinate")
                    db.execute(
                        "CREATE UNIQUE INDEX uploads_coordinate "
                        "ON uploads(task_id, coordinate, episode, script_timestamp)"
                    )
                    db.commit()
                finally:
                    db.close()
            finally:
                schema_lease.release()
            self._schema_ready = True

    @contextlib.contextmanager
    def connect(self):
        self._ensure_schema()
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA busy_timeout=30000")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def is_done(self, media: dict) -> bool:
        with self.connect() as db:
            row = db.execute(
                "SELECT state FROM uploads WHERE media_key=? OR "
                "(task_id=? AND coordinate=? AND episode=? AND script_timestamp=?)",
                (media["media_key"], media["task_id"], media["coordinate"],
                 media["episode"], media["script_timestamp"]),
            ).fetchone()
        return bool(row and row["state"] in ("uploading", "uncertain", "success"))

    def reserve(self, media: dict, title: str, profile: Path, directory: Path):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self.connect() as db:
            row = db.execute(
                "SELECT state,profile FROM uploads WHERE media_key=? OR "
                "(task_id=? AND coordinate=? AND episode=? AND script_timestamp=?)",
                (media["media_key"], media["task_id"], media["coordinate"],
                 media["episode"], media["script_timestamp"]),
            ).fetchone()
            if row:
                raise DuplicateMedia(f"该视频已在 {row['state']} 状态，跳过重复上传")
            try:
                db.execute(
                    """INSERT INTO uploads(media_key,file_name,task_id,drama,coordinate,episode,
                       script_timestamp,title,profile,upload_dir,state,run_id,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,'uploading',?,?,?)""",
                    (media["media_key"], media["file"], media["task_id"], media["drama"],
                     media["coordinate"], media["episode"], media["script_timestamp"],
                     title, str(profile), str(directory), PROCESS_RUN_ID, now, now),
                )
            except sqlite3.IntegrityError:
                raise DuplicateMedia("该视频已被另一个上传程序领取，跳过重复上传") from None

    def success(self, media: dict, item_id: str = "", video_id: str = ""):
        with self.connect() as db:
            db.execute(
                """UPDATE uploads SET state='success',item_id=?,video_id=?,updated_at=?
                   WHERE media_key=?""",
                (str(item_id or ""), str(video_id or ""),
                 time.strftime("%Y-%m-%d %H:%M:%S"), media["media_key"]),
            )

    def release_attempt(self, media: dict):
        """Release a transient platform/network failure for a later retry."""
        with self.connect() as db:
            db.execute("DELETE FROM uploads WHERE media_key=? AND state='uploading'", (media["media_key"],))

    def interrupt(self, media: dict):
        """Preserve an attempt whose remote result is uncertain."""
        with self.connect() as db:
            db.execute(
                "UPDATE uploads SET state='uncertain',updated_at=? "
                "WHERE media_key=? AND state='uploading'",
                (time.strftime("%Y-%m-%d %H:%M:%S"), media["media_key"]),
            )

    def interrupt_media(self, media: dict) -> None:
        self.interrupt(media)

    def reject(self, media: dict, reason: str):
        """Permanently skip a corrupt/invalid file so it is not retried."""
        with self.connect() as db:
            db.execute("DELETE FROM uploads WHERE media_key=? AND state='uploading'", (media["media_key"],))
            db.execute(
                """INSERT INTO rejects(path_key,file_name,reason,updated_at) VALUES(?,?,?,?)
                   ON CONFLICT(path_key) DO UPDATE SET reason=excluded.reason,
                   updated_at=excluded.updated_at""",
                (media["media_key"], media["file"], str(reason)[:500],
                 time.strftime("%Y-%m-%d %H:%M:%S")),
            )

    def import_legacy(self, path: Path, profile: Path, directory: Path, filename_key=None) -> int:
        """Import historical successful file names without ever overwriting new evidence."""
        path = Path(path)
        if not path.is_file():
            return 0
        stat = path.stat()
        marker = f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
        with self.connect() as db:
            old = db.execute("SELECT value FROM metadata WHERE key='legacy_source'").fetchone()
            if old and old["value"] == marker:
                return 0
            try:
                ledger = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                return 0
            imported = 0
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            for key, value in (ledger.get("files") or {}).items():
                try:
                    media = parse_media_name(Path(filename_key(key) if filename_key else key).name)
                except ValueError:
                    continue
                cursor = db.execute(
                    """INSERT OR IGNORE INTO uploads(media_key,file_name,task_id,drama,coordinate,
                       episode,script_timestamp,title,profile,upload_dir,state,item_id,video_id,
                       created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,'success',?,?,?,?)""",
                    (media["media_key"], media["file"], media["task_id"], media["drama"],
                     media["coordinate"], media["episode"], media["script_timestamp"],
                     "", str(profile), str(directory),
                     str((value or {}).get("item_id") or ""), "",
                     str((value or {}).get("time") or now), now),
                )
                imported += max(0, cursor.rowcount)
            db.execute(
                "INSERT INTO metadata(key,value) VALUES('legacy_source',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (marker,),
            )
        return imported

    def reset_interrupted(self, profile=None) -> int:
        """Leave interrupted attempts uncertain rather than risk a duplicate."""
        with self.connect() as db:
            if profile:
                cursor = db.execute(
                    "UPDATE uploads SET state='uncertain' WHERE state='uploading' "
                    "AND run_id<>? AND profile=?",
                    (PROCESS_RUN_ID, str(profile)),
                )
            else:
                cursor = db.execute(
                    "UPDATE uploads SET state='uncertain' WHERE state='uploading' AND run_id<>?",
                    (PROCESS_RUN_ID,),
                )
            return max(0, cursor.rowcount)

    def is_rejected(self, media: dict) -> bool:
        with self.connect() as db:
            return db.execute("SELECT 1 FROM rejects WHERE path_key=?", (media["media_key"],)).fetchone() is not None

    def stats(self) -> dict:
        with self.connect() as db:
            rows = db.execute("SELECT state,COUNT(*) AS count FROM uploads GROUP BY state").fetchall()
            rejected = db.execute("SELECT COUNT(*) FROM rejects").fetchone()[0]
        return {row["state"]: row["count"] for row in rows} | {"rejected": rejected}


def scan_directory(directory: Path, patterns: list[str]) -> tuple[list[dict], list[dict]]:
    good, bad = [], []
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or not any(fnmatch.fnmatchcase(path.name.casefold(), p.casefold()) for p in patterns):
            continue
        try:
            real = path.resolve(strict=True)
            if not real.is_relative_to(directory.resolve()):
                raise ValueError("文件超出上传目录")
            good.append(parse_media_name(real.name))
        except (OSError, ValueError) as error:
            bad.append({"file": str(path), "reason": str(error)})
    return good, bad


def _module(name: str, path: Path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_adapter(config: dict):
    project = config["uploadProject"]
    sys.path.insert(0, str(project))
    return _module("direct_upload_legacy", project / "daily_run.py")


def identity(module, port: int):
    """Read the saved login identity without accepting a task or publishing."""
    cookies, _ = module.get_cookies(cdp_port=port, lock_post_page=False)
    _, _, _, user_id = module.get_sts(cookies)
    if not user_id:
        raise RuntimeError("无法从 profile 读取抖音登录身份")
    return str(user_id)


@dataclass
class ProcessIdentity:
    profile: Path
    directory: Path
    port: int
    state: UploadState
    profile_lease: FileLease
    port_lease: FileLease
    directory_lease: FileLease
    browser_owned: list[bool] | None = None

    def close(self):
        self.directory_lease.release()
        self.port_lease.release()
        self.profile_lease.release()


class DirectUploader:
    def __init__(self, config: dict, profile: Path, directory: Path, run: bool = False, verify: bool = False):
        self.config = config
        self.profile = profile
        self.directory = directory
        self.run_enabled = run
        self.verify = verify
        self.state = UploadState(config["stateDir"] / "uploads.sqlite3")
        self._runner = None
        self._title_context = threading.local()
        self._recorded_legacy_markers = set()

    def acquire_profile(self):
        profile_key = stable_key(str(self.profile))
        state_dir = self.config["stateDir"]
        profile_lease = FileLease(state_dir / "profiles" / f"{profile_key}.lock", "该 profile 已被另一个上传程序使用")
        profile_lease.acquire()
        return profile_lease

    @property
    def runner(self):
        if self._runner is None:
            self._runner = load_adapter(self.config)
        return self._runner

    def acquire_directory(self):
        lease = FileLease(
            self.config["stateDir"] / "directories" / f"{stable_key(str(self.directory))}.lock",
            "该上传目录已有另一个上传程序在运行",
        )
        lease.acquire()
        return lease

    def acquire_process(self, port: int, port_lease: FileLease, profile_lease: FileLease,
                        directory_lease: FileLease) -> ProcessIdentity:
        return ProcessIdentity(self.profile, self.directory, port, self.state,
                               profile_lease, port_lease, directory_lease)

    def install_runner(self, process: ProcessIdentity):
        runner = self.runner
        original_upload = runner.upload_video
        original_publish = runner.publish_via_cdp
        original_account = runner.run_account
        planner = runner.planner
        original_ledger_add = planner.ledger_add
        original_mark_bad = planner.ledger_mark_bad_file
        state, media_dir, profile = self.state, self.directory, self.profile
        title_context = self._title_context
        title_pool = [str(x).strip() for x in getattr(runner.C, "PUBLISH_TITLES", []) if str(x).strip()]
        media_locks = {}
        media_locks_guard = threading.Lock()

        def media_path(file_key):
            path = (media_dir / str(file_key)).resolve()
            if not path.is_relative_to(media_dir.resolve()):
                raise RuntimeError("素材必须位于指定上传目录，拒绝使用其他路径")
            if not path.is_file():
                # Legacy ledger keys can be rooted at an older NAS prefix.
                # Only the basename is safe after the upload directory has
                # already been fixed for this process.
                candidate = (media_dir / path.name).resolve()
                if candidate.is_file():
                    return str(candidate)
            return str(path)

        def upload_media(*args, **kwargs):
            path = args[4] if len(args) > 4 else kwargs.get("video_path", "")
            media = parse_media_name(Path(path).name)
            title = build_title(media["drama"], title_pool)
            title_context.media = media
            title_context.title = title
            with media_locks_guard:
                lease = media_locks.get(media["media_key"])
                owns_lease = lease is None
                if owns_lease:
                    lease = FileLease(self.config["stateDir"] / "media" / f"{media['media_key']}.lock", "该视频正被另一个程序上传")
                    lease.acquire()
                    media_locks[media["media_key"]] = lease
            try:
                if state.is_done(media):
                    raise DuplicateMedia("该视频已经上传，跳过")
                state.reserve(media, title, profile, media_dir)
                try:
                    return original_upload(*args, **kwargs)
                except BaseException:
                    # The raw video upload may already have reached the
                    # platform, but publish has not started.  Releasing the
                    # local claim is safe and lets a later attempt resume.
                    state.release_attempt(media)
                    raise
            finally:
                # The success callback and the publish call happen in the same
                # account worker.  Release only when this invocation owns the
                # in-process lease; another concurrent call still holds the
                # real reservation in SQLite.
                if owns_lease:
                    with media_locks_guard:
                        if media_locks.get(media["media_key"]) is lease:
                            media_locks.pop(media["media_key"], None)
                    lease.release()

        def publish_media(*args, **kwargs):
            # A worker thread can stay alive for more than one publish.  Read
            # the current context before every client call so a previous
            # video's title is never reused.
            entry = getattr(title_context, "entry", None)
            if entry:
                path = media_path(entry["file"])
                media = parse_media_name(Path(path).name)
                title = build_title(media["drama"], title_pool)
            else:
                media = getattr(title_context, "media", None)
                title = getattr(title_context, "title", "")
            if media and title:
                call_args = list(args)
                if len(call_args) > 3:
                    call_args[3] = title
                else:
                    kwargs["title"] = title
            try:
                result = original_publish(*call_args if media and title else args, **kwargs)
            except BaseException:
                if media:
                    # The create request may have reached the platform even
                    # though no response came back.  Conservatively retain it
                    # as uncertain instead of risking a duplicate.
                    state.interrupt(media)
                raise
            outcome = classify_publish_result(result)
            create = (result or {}).get("create") or {}
            if media and outcome == "success":
                item_id = (create.get("item_id") or (create.get("aweme") or {}).get("aweme_id")
                           or create.get("aweme_id") or "")
                video_id = args[1] if len(args) > 1 else kwargs.get("video_id", "")
                state.success(media, item_id, video_id)
            elif media and outcome == "releasable_failure":
                # -3013059 has an automatic local-cover retry in the legacy
                # runner. All other explicit create failures can be retried.
                state.release_attempt(media)
            elif media:
                # cover_retry and anything unclassifiable stay reserved until
                # the legacy retry succeeds or a human resolves the uncertainty.
                state.interrupt(media)
            return result

        def ledger_add(ledger, filename, port, task_id, item_id, date_str, video_id=""):
            result = original_ledger_add(ledger, filename, port, task_id, item_id, date_str, video_id=video_id)
            try:
                media = parse_media_name(Path(filename).name)
                state.success(media, item_id, video_id)
            except ValueError:
                pass
            return result

        def mark_bad(ledger, filename, reason=""):
            result = original_mark_bad(ledger, filename, reason)
            try:
                state.reject(parse_media_name(Path(filename).name), reason)
            except ValueError:
                pass
            return result

        def run_account(account, entries, ledger, summary, **kwargs):
            # The legacy planner only returns one profile's entries, but a
            # second guard prevents an accidental future change from crossing
            # the explicit directory boundary.
            root = media_dir.resolve()
            for entry in entries:
                path = (media_dir / entry["file"]).resolve()
                if not path.is_relative_to(root):
                    raise RuntimeError("拒绝上传指定目录外的素材")
            return original_account(account, entries, ledger, summary, **kwargs)

        runner.C.DATACENTER_GROUP_MODE = True
        runner.C.NAS_BASE = [str(media_dir)]
        runner.C.media_path = media_path
        runner.C.iter_media_files = lambda: self._iter_files(media_dir)
        runner.upload_video = upload_media
        runner.publish_via_cdp = publish_media
        runner.run_account = run_account
        planner.ledger_add = ledger_add
        planner.ledger_mark_bad_file = mark_bad
        runner.C.load_accounts = lambda: [{
            "name": profile.name,
            "port": process.port,
            "user_data_dir": str(profile),
            "user_id": self.user_id,
            "title_tags": runner.C.TAGS,
        }]
        runner.C.CONCURRENCY = 1
        runner.C.ACCOUNT_BATCH_CAP = max(1, int(self.config.get("batchCap", 39)))
        runner.C.DAILY_CAP = max(1, int(self.config.get("dailyCap", runner.C.DAILY_CAP)))
        runner.C.DAILY_TARGET = max(1, int(self.config.get("dailyTarget", runner.C.DAILY_TARGET)))
        runner.C.ACCOUNT_DAILY_MIN = max(1, int(self.config.get("dailyMin", 1)))
        runner.C.PER_ACCOUNT_CONCURRENCY = max(1, int(self.config.get("perUploadConcurrency", 1)))
        runner.C.TARGET_DRAMAS_PER_ACCOUNT = max(1, int(self.config.get("targetDramasPerRun", 13)))
        runner.C.MIN_VIDEOS_PER_DRAMA = max(1, int(self.config.get("minVideosPerDrama", 1)))
        runner.C.MAX_VIDEOS_PER_DRAMA_PER_BATCH = max(1, int(self.config.get("maxVideosPerDrama", 3)))
        runner.C.MAX_VIDEOS_PER_DRAMA_PER_DAY = max(1, int(self.config.get("maxVideosPerDramaPerDay", 3)))
        runner.C.LIST_DIR = self.config["stateDir"] / "profiles" / stable_key(str(profile)) / "list"
        runner.C.LOG_DIR = self.config["stateDir"] / "profiles" / stable_key(str(profile)) / "logs"
        runner.C.LIST_DIR.mkdir(parents=True, exist_ok=True)
        runner.C.LOG_DIR.mkdir(parents=True, exist_ok=True)
        runner.C.NOT_LOGIN = runner.C.LIST_DIR / "not_logged_in.json"
        runner.C.PLAN_FILE = runner.C.LIST_DIR / "today_plan.json"
        runner.C.OFFLINE_XLSX = runner.C.LOG_DIR / "offline.xlsx"
        # Keep the legacy ledger compatible with the current runner and give
        # each profile its own quota/audit files.  SQLite remains the
        # authoritative cross-process media index.
        runner.C.LEDGER = runner.C.LOG_DIR / "legacy_ledger.json"
        runner.C.AUDIT_FILE = runner.C.LOG_DIR / "upload_audit.jsonl"

    @staticmethod
    def _iter_files(directory: Path):
        for path in directory.rglob("*"):
            if path.is_file() and path.suffix.casefold() == ".mp4":
                yield path.relative_to(directory).as_posix(), str(path)

    def discover(self) -> tuple[list[dict], list[dict]]:
        legacy = self.config.get("legacyLedgerPath")
        if legacy:
            self.state.import_legacy(Path(legacy), self.profile, self.directory)
        media, invalid = scan_directory(self.directory, self.config["filePatterns"])
        valid = []
        for item in media:
            if self.state.is_done(item):
                continue
            if self.state.is_rejected(item):
                continue
            valid.append(item)
        return valid, invalid

    def execute(self) -> dict:
        # Check the exclusive resources before scanning.  This makes a profile
        # or directory already used by another process fail immediately even
        # when its media list is temporarily empty.
        profile_lease = self.acquire_profile()
        try:
            directory_lease = self.acquire_directory()
        except BaseException:
            profile_lease.release()
            raise
        port_lock = FileLease(self.config["stateDir"] / "ports.lock", "上传端口分配繁忙")
        try:
            port_lock.acquire(timeout=30)
            try:
                port, port_lease = self.available_port()
                process = self.acquire_process(port, port_lease, profile_lease, directory_lease)
            finally:
                port_lock.release()
        except BaseException:
            directory_lease.release()
            profile_lease.release()
            raise
        try:
            media, invalid = self.discover()
            if invalid:
                print(json.dumps({"invalid": invalid}, ensure_ascii=False), flush=True)
            if not media:
                return {"ok": True, "profile": str(self.profile), "directory": str(self.directory),
                        "pending": 0, "invalid": len(invalid), "message": "没有待上传视频"}
            if not self.run_enabled and not self.verify:
                # A no-op dry run still proves the profile identity without
                # changing any ledger state or opening a publishing browser.
                return {"ok": True, "dryRun": True, "profile": str(self.profile),
                        "directory": str(self.directory), "pending": len(media),
                        "invalid": len(invalid), "titleReady": all(
                            item["drama"] in build_title(item["drama"], self.runner.C.PUBLISH_TITLES)
                            for item in media),
                        "sample": [{**item, "title": build_title(item["drama"], self.runner.C.PUBLISH_TITLES)}
                                   for item in media[:5]], "stats": self.state.stats()}
            # An interrupted process may have left a reservation before the
            # platform accepted the video.  No other process can still own it
            # now because the profile and media leases are process locks.
            stale = self.state.reset_interrupted(self.profile)
            if stale:
                print(json.dumps({"warning": f"已释放 {stale} 个未确认的中断领取，重新扫描"}, ensure_ascii=False), flush=True)
            configure_media_tools()
            self.runner.ensure_browser(port, str(self.profile))
            process.browser_owned = [True]
            self.user_id = identity(self.runner, port)
            self.install_runner(process)
            if self.verify:
                return {"ok": True, "dryRun": not self.run_enabled, "profile": str(self.profile),
                        "directory": str(self.directory), "port": port, "userId": self.user_id,
                        "pending": len(media), "invalid": len(invalid),
                        "sample": [{**item, "title": build_title(item["drama"], self.runner.C.PUBLISH_TITLES)} for item in media[:5]],
                        "stats": self.state.stats()}
            # Keep the legacy continuous batch/quota/quota-stop behavior.  It
            # rescans this process's fixed directory until its daily cap or
            # normal queue completion stops it.
            self.runner.main()
            return {"ok": True, "profile": str(self.profile), "directory": str(self.directory),
                    "port": port, "userId": self.user_id, "stats": self.state.stats()}
        finally:
            try:
                if process.browser_owned:
                    self.runner.close_browser(port)
            finally:
                process.close()

    def available_port(self) -> tuple[int, FileLease]:
        start = int(self.config.get("portStart", 21000))
        end = int(self.config.get("portEnd", 21999))
        if end < start:
            raise ConfigError("portEnd 必须不小于 portStart")
        used = self.config["stateDir"] / "ports"
        used.mkdir(parents=True, exist_ok=True)
        for port in range(start, end + 1):
            lease = FileLease(used / f"{port}.lock")
            try:
                lease.acquire()
            except RuntimeError:
                continue
            try:
                import socket
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", port))
                # Keep the port lease for the lifetime of this process.  It
                # is released when the run exits below.
                return port, lease
            except OSError:
                lease.release()
        raise RuntimeError(f"没有可用 CDP 端口（{start}-{end}）")


def main(argv=None):
    parser = argparse.ArgumentParser(description="指定 profile 与目录的并行上传统一入口（默认只读）")
    parser.add_argument("--profile", required=True, help="Edge 用户数据目录绝对路径")
    parser.add_argument("--upload-dir", required=True, help="待上传视频目录绝对路径")
    parser.add_argument("--config", default=str(CONFIG_PATH), help="共享配置路径")
    parser.add_argument("--run", action="store_true", help="真实接稿并发布；不加时只核对和预览")
    parser.add_argument("--verify-login", action="store_true", help="只验证 profile 登录身份")
    args = parser.parse_args(argv)
    try:
        config = load_config(Path(args.config))
        profile = normalize_profile(args.profile)
        directory = normalize_directory(args.upload_dir)
        uploader = DirectUploader(config, profile, directory, run=args.run, verify=args.verify_login)
        result = uploader.execute()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ConfigError, RuntimeError, ValueError) as error:
        print(f"[direct-upload] {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
