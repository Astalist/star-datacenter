"""只操作已登记的单账号 profile；迁移日志用于断电后恢复。"""
from __future__ import annotations
import errno
import json
import os
import shutil
from contextlib import contextmanager
from pathlib import Path
import psutil
from upload_runtime import FileLease, resource_key


@contextmanager
def registry_lock(path):
    lease=FileLease(str(path)+'.lock','账号登记文件正在更新').acquire(timeout=15)
    try:yield
    finally:lease.release()


def atomic_json(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix(path.suffix+'.tmp')
    with temporary.open('w',encoding='utf-8') as handle:
        json.dump(data,handle,ensure_ascii=False,indent=2);handle.flush();os.fsync(handle.fileno())
    os.replace(temporary,path)


def checked_profile(value):
    p=Path(value)
    if not p.is_absolute() or not p.name.startswith('edge-') or p.is_symlink() or (hasattr(p,'is_junction') and p.is_junction()):
        raise ValueError('拒绝操作非独立账号登录态目录')
    return p.resolve()


def operation_journal_path(directory, account_id, revision, source, root, uid):
    source = checked_profile(source)
    root = Path(root)
    if not root.is_absolute():
        raise ValueError('目标登录态目录必须是绝对路径')
    target = root.resolve() / source.name
    expected = {'source': str(source), 'target': str(target), 'uid': str(uid)}
    directory = Path(directory)

    legacy_paths = (
        directory / (resource_key(str(account_id)) + '-' + str(revision) + '.json'),
        directory / (resource_key(f'{account_id}/{revision}/{root}') + '.json'),
    )
    for legacy_path in legacy_paths:
        if not legacy_path.exists():
            continue
        try:
            journal = json.loads(legacy_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(journal, dict) and all(journal.get(key) == value for key, value in expected.items()):
            return legacy_path

    identity = '\0'.join((str(account_id), str(revision), str(source), str(target), str(uid)))
    return directory / (resource_key(identity) + '.json')


_PRESERVED_COOKIES = {'Cookies', 'Cookies-journal', 'Cookies-wal', 'Cookies-shm'}


def _path_size(path):
    if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for base, _, files in os.walk(path):
        for name in files:
            try:total += (Path(base) / name).stat().st_size
            except OSError:pass
    return total


def _browser_uses_profile(profile):
    wanted = os.path.normcase(str(profile))
    for process in psutil.process_iter(['name']):
        try:
            if 'msedge' in (process.info['name'] or '').lower():
                args = process.cmdline()
            else:
                continue
            for arg in args:
                if arg.startswith('--user-data-dir=') and os.path.normcase(str(Path(arg.split('=', 1)[1]).resolve())) == wanted:
                    return True
        except psutil.AccessDenied:
            return True
        except psutil.NoSuchProcess:
            continue
    return False


def compact_profile(value, *, apply=False):
    """Keep the verified minimum: Local State and the Cookies database."""
    profile = checked_profile(value)
    state = profile / 'Local State'
    default = profile / 'Default'
    network = default / 'Network'
    cookies = profile / 'Default' / 'Network' / 'Cookies'
    if not profile.is_dir() or not state.is_file() or not cookies.is_file():
        return {'skipped': 'missing_login_files', 'reclaimable': 0, 'removed': 0, 'errors': []}
    if any(path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())
           for path in (state, default, network, cookies)):
        return {'skipped': 'linked_login_files', 'reclaimable': 0, 'removed': 0, 'errors': []}
    if any((other / 'Network' / 'Cookies').is_file() for other in profile.glob('Profile *')):
        return {'skipped': 'multiple_browser_profiles', 'reclaimable': 0, 'removed': 0, 'errors': []}
    if _browser_uses_profile(profile):
        return {'skipped': 'browser_running', 'reclaimable': 0, 'removed': 0, 'errors': []}

    targets = []
    for item in profile.iterdir():
        if item.name == 'Local State':
            continue
        if item.name == 'Default' and item.is_dir():
            for child in item.iterdir():
                if child.name == 'Network' and child.is_dir():
                    targets.extend(entry for entry in child.iterdir() if entry.name not in _PRESERVED_COOKIES)
                else:
                    targets.append(child)
        else:
            targets.append(item)

    reclaimable = removed = 0
    errors = []
    for item in targets:
        if item.is_symlink() or (hasattr(item, 'is_junction') and item.is_junction()):
            errors.append(str(item) + ': link skipped')
            continue
        size = _path_size(item)
        reclaimable += size
        if not apply:
            continue
        try:
            if item.is_dir():shutil.rmtree(item)
            else:item.unlink()
            removed += size
        except OSError as error:
            removed += max(0, size - _path_size(item))
            errors.append(str(item) + ': ' + type(error).__name__)
    return {'skipped': '', 'reclaimable': reclaimable, 'removed': removed, 'errors': errors}


def signature(root):
    return {str(p.relative_to(root)):p.stat().st_size for p in root.rglob('*') if p.is_file()}


def relocate_profile(source,root,journal_path,registry_path,uid,scan):
    source=checked_profile(source);root=Path(root)
    if not root.is_absolute():raise ValueError('目标登录态目录必须是绝对路径')
    root=root.resolve();target=root/source.name
    if source==target:return str(target)
    if root.is_relative_to(source):raise ValueError('目标目录不能位于账号登录态内部')
    journal_path=Path(journal_path)
    journal=json.loads(journal_path.read_text(encoding='utf-8')) if journal_path.exists() else None
    expected={'source':str(source),'target':str(target),'uid':str(uid)}
    if journal and any(journal.get(k)!=v for k,v in expected.items()):raise ValueError('迁移记录与当前请求不一致')
    if not source.exists() and not (journal and target.exists()):raise FileNotFoundError('原登录态目录不存在，请重新扫码')
    lease=scan.ProfileLease(source if source.exists() else target).acquire()
    try:
        with registry_lock(registry_path):
            rows=json.loads(Path(registry_path).read_text(encoding='utf-8-sig'))
            row=next((r for r in rows if str(r['user_id'])==str(uid)),None)
            if not row or Path(row['user_data_dir']).resolve() not in (source,target):raise ValueError('登录态登记已变化，迁移已取消')
            if _browser_uses_profile(source):raise RuntimeError('浏览器仍在使用登录态，等待关闭后迁移')
            if target.is_symlink() or (hasattr(target,'is_junction') and target.is_junction()):
                raise ValueError('目标登录态不能是链接目录')
            if target.exists() and not journal:
                if any(str(other.get('user_id'))!=str(uid) and Path(other.get('user_data_dir','')).resolve()==target for other in rows):
                    raise ValueError('目标登录态已被其他账号登记，迁移已取消')
                # Older scan workers could create an empty folder before failing to acquire the profile lock.
                # rmdir only removes a truly empty directory, after ownership and lock checks above.
                try:target.rmdir()
                except OSError as error:
                    raise ValueError('目标登录态已存在，未覆盖任何文件') from error
            root.mkdir(parents=True,exist_ok=True)
            if not journal:
                journal={**expected,'phase':'prepared'};atomic_json(journal_path,journal)
            if not target.exists():
                try:source.rename(target)
                except OSError as error:
                    if error.errno!=errno.EXDEV and getattr(error,'winerror',None)!=17:raise
                    stage=root/('.moving-'+resource_key(str(journal_path)))
                    if not stage.exists():stage.mkdir()
                    shutil.copytree(source,stage,dirs_exist_ok=True)
                    if signature(source)!=signature(stage):raise RuntimeError('跨盘复制校验未通过，保留原目录')
                    stage.rename(target)
                journal['phase']='copied';atomic_json(journal_path,journal)
            if source.exists():
                if signature(source)!=signature(target):raise RuntimeError('迁移两侧文件不一致，保留原目录等待检查')
                shutil.rmtree(source)
            row['user_data_dir']=str(target)
            atomic_json(registry_path,rows)
            journal['phase']='complete';atomic_json(journal_path,journal)
            return str(target)
    finally:lease.release()


def delete_profile(source,registry_path,uid,scan):
    source=checked_profile(source)
    if not source.exists():return
    lease=scan.ProfileLease(source).acquire()
    try:
        with registry_lock(registry_path):
            rows=json.loads(Path(registry_path).read_text(encoding='utf-8-sig'))
            row=next((r for r in rows if str(r['user_id'])==str(uid)),None)
            if not row or Path(row['user_data_dir']).resolve()!=source:raise ValueError('账号已更换登录态，拒绝删除新目录')
            if _browser_uses_profile(source):raise RuntimeError('浏览器仍在使用登录态，等待关闭后清理')
            shutil.rmtree(source)
    finally:lease.release()
