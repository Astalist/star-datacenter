"""本机分组上传进程锁和共享台账事务；不调用任何发布接口。"""
from __future__ import annotations
import hashlib
import os
import threading
import time
import uuid
from pathlib import Path


class FileLease:
    def __init__(self, path, message='资源已被其他上传程序使用'):
        self.path = Path(path)
        self.message = message
        self.handle = None

    def acquire(self, timeout=0):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open('a+b')
        deadline = time.monotonic() + timeout
        while True:
            try:
                handle.seek(0)
                if os.name == 'nt':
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
        if self.handle:
            self.handle.close()
            self.handle = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.release()


def resource_key(value):
    return hashlib.sha256(str(value).encode('utf-8')).hexdigest()[:24]


class AtomicJsonPath:
    """保留原台账格式，替换写入方式，防止中途退出留下半个 JSON。"""
    def __init__(self, path):
        self.path = Path(path)

    def __getattr__(self, name):
        return getattr(self.path, name)

    def __fspath__(self):
        return str(self.path)

    def write_text(self, data, encoding='utf-8', **kwargs):
        temporary = self.path.with_name(self.path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            with temporary.open('w', encoding=encoding, **kwargs) as handle:
                handle.write(data); handle.flush(); os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
        return len(data)

    def exists(self):
        return self.path.exists()


class SharedLedger:
    """Serialize all groups against one atomic ledger and resource namespace."""
    def __init__(self, planner, directory):
        self.planner = planner
        self.directory = Path(directory)
        self.thread_lock = threading.RLock()

    def install(self):
        p = self.planner
        original_load = p.load_ledger
        p.C.LEDGER = AtomicJsonPath(p.C.LEDGER)
        p._ledger_lock = threading.RLock()

        def transaction(fn, ledger=None, *args, read=False, **kwargs):
            with self.thread_lock:
                if read:
                    # Reads are atomic replacements and do not need a lock file.
                    # Avoid nesting the non-reentrant file lock in one process.
                    with p._ledger_lock:
                        return fn(*args, **kwargs)
                lease = FileLease(self.directory / 'ledger.lock', '共享上传台账繁忙，请稍后重试').acquire(timeout=30)
                try:
                    with p._ledger_lock:
                        latest = original_load()
                        ledger.clear(); ledger.update(latest)
                        return fn(ledger, *args, **kwargs)
                finally:
                    lease.release()

        p.load_ledger = lambda: transaction(original_load, read=True)
        p._shared_ledger = self
        p._ledger_add_prepare = None
        for name in ('ledger_add', 'ledger_mark_bad_file', 'ledger_mark_daily_cap'):
            original = getattr(p, name)
            def writer(ledger, *args, _original=original, **kwargs):
                def prepared(current, *writer_args, **writer_kwargs):
                    prepare = getattr(p, '_ledger_add_prepare', None)
                    if _original.__name__ == 'ledger_add' and prepare:
                        prepare(current, *writer_args, **writer_kwargs)
                    return _original(current, *writer_args, **writer_kwargs)
                return transaction(prepared, ledger, *args, **kwargs)
            setattr(p, name, writer)

        # 审计也使用同一进程锁，避免首次初始化覆盖另一组的追加记录。
        for name in ('ensure_audit_file', 'audit_add_success'):
            original = getattr(p, name)
            def audit(*args, _original=original, **kwargs):
                return transaction(lambda: _original(*args, **kwargs), read=True)
            setattr(p, name, audit)


def select_group(rows, selector):
    if not selector:
        raise ValueError('一个上传程序必须指定一个分组：--group 分组ID或名称')
    exact = [r for r in rows if r.get('group', {}).get('id') == selector]
    selected = exact or [r for r in rows if r.get('group', {}).get('name') == selector]
    ids = {r['group']['id'] for r in selected}
    if len(ids) > 1:
        raise ValueError('分组名称重复，请使用分组ID')
    if not selected:
        raise ValueError('该分组不存在或尚无已绑定账号')
    if any(r['group'].get('systemType') == 'offline' for r in selected):
        raise ValueError('掉线账号分组禁止启动上传程序')
    return selected
