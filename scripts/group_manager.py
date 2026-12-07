"""中台分组控制器：处理目录迁移/清理，按数据库启动或平滑暂停每组上传。"""
from __future__ import annotations
import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
import pymysql
import requests
from profile_storage import (
    _browser_uses_profile, atomic_json, checked_profile, delete_profile,
    operation_journal_path, registry_lock, relocate_profile,
)
from upload_runtime import FileLease, resource_key
from run_datacenter_upload import scan_module

ROOT=Path(__file__).resolve().parent.parent
STATE=ROOT/'.tools/group-control'
RETIRED_PROFILES = STATE / 'retired-profiles'


def environment():
    for line in (ROOT/'.env.local').read_text(encoding='utf-8-sig').splitlines():
        key,sep,value=line.partition('=')
        if sep and key.strip() in {'MYSQL_HOST','MYSQL_PORT','MYSQL_USER','MYSQL_PASSWORD','MYSQL_DATABASE','UPLOAD_STATUS_TOKEN','SCAN_SERVICE_TOKEN','DATACENTER_URL'}:
            os.environ.setdefault(key.strip(),value.strip().strip('"').strip("'"))


def database():
    return pymysql.connect(host=os.environ['MYSQL_HOST'],port=int(os.environ['MYSQL_PORT']),user=os.environ['MYSQL_USER'],password=os.environ['MYSQL_PASSWORD'],database=os.environ['MYSQL_DATABASE'],charset='utf8mb4',cursorclass=pymysql.cursors.DictCursor,autocommit=True,connect_timeout=10,read_timeout=30,write_timeout=30)


def group_state(group_id):
    return ROOT/'.tools/upload-runtime/groups'/resource_key(group_id)


def pause_file(group_id):return group_state(group_id)/'pause.requested'


class Manager:
    def __init__(self,connection,launcher=None):
        self.db=connection
        self.children={}
        self.launcher=launcher or subprocess.Popen
        self.scan=scan_module()
        self.config=json.loads((ROOT/'services/scan/config.json').read_text(encoding='utf-8-sig'))
        self.registry=Path(self.config['accounts_file'])
        self.last_capability_check=0
        self.capable=False
        self.next_profile_audit = 0

    def scan_ready(self):
        if time.monotonic()-self.last_capability_check<5:return self.capable
        self.last_capability_check=time.monotonic()
        try:
            with self.db.cursor() as c:
                c.execute("SELECT value_json FROM app_settings WHERE namespace='runtime'")
                settings=c.fetchone();settings=json.loads(settings['value_json']) if settings else {}
            url=settings.get('scanServiceUrl','http://127.0.0.1:18765')
            response=requests.get(url.rstrip('/')+'/api/login/scan',headers={'Authorization':'Bearer '+self.config['api_token']},timeout=5)
            self.capable=response.ok and response.json().get('profile_storage_version',0)>=2
        except Exception:self.capable=False
        return self.capable

    def profiles(self):
        with self.db.cursor() as c:
            c.execute("SELECT account_id FROM account_login_binding WHERE profile_action<>'none' ORDER BY account_id LIMIT 30")
            ids=[r['account_id'] for r in c.fetchall()]
        for account_id in ids:
            if not self.scan_ready():
                with self.db.cursor() as c:c.execute("UPDATE account_login_binding SET profile_error='扫码服务需要重启，目录操作尚未执行' WHERE account_id=%s",(account_id,))
                continue
            self.reconcile_profile(account_id)
        if time.monotonic() >= self.next_profile_audit and self.scan_ready():
            self.next_profile_audit = time.monotonic() + 30
            self.audit_profile_roots()

    def profile_roots(self, cursor):
        cursor.execute("SELECT id,profile_root FROM account_upload_group WHERE deleted=0 AND profile_root<>'' "
                       "AND (system_type IS NULL OR system_type<>'offline')")
        roots = {}
        for group in cursor.fetchall():
            root = Path(group['profile_root'])
            if root.is_absolute() and not root.is_symlink() and not root.is_junction():
                root = root.resolve()
                if root != Path(root.anchor):
                    roots[group['id']] = root
        return roots

    @staticmethod
    def profile_destination(binding, account, roots):
        if not binding['profile_path'] or binding['profile_action'] != 'none':
            return None
        source = checked_profile(binding['profile_path'])
        retired = RETIRED_PROFILES.resolve()
        if any(retired.is_relative_to(root) or root.is_relative_to(retired) for root in roots.values()):
            return None
        if source.parent not in roots.values() and not source.is_relative_to(retired):
            return None
        root = roots.get(account['account_group'])
        if account['account_status'] == 'online' and binding['enabled'] and root:
            return root if root != source.parent else None
        if source.parent in roots.values():
            return retired / resource_key(str(source.parent))
        return None

    def audit_profile_roots(self):
        with self.db.cursor() as c:
            roots = self.profile_roots(c)
            c.execute("SELECT b.account_id,b.profile_path,b.enabled,b.profile_action,a.account_status,a.account_group "
                      "FROM account_login_binding b JOIN account_info a ON a.account_id=b.account_id WHERE b.profile_path<>''")
            bindings = c.fetchall()
            c.execute("SELECT id,login_profile_root FROM account_scan_job WHERE state NOT IN ('succeeded','failed','cancelled')")
            pending_scans = {(Path(row['login_profile_root']) / ('edge-' + row['id'])).resolve() for row in c.fetchall()}
        bound_paths = {Path(row['profile_path']).resolve() for row in bindings}
        protected_paths = bound_paths | pending_scans
        for binding in bindings:
            try:
                if self.profile_destination(binding, binding, roots):
                    self.reconcile_profile(binding['account_id'], check_membership=True)
            except ValueError:
                continue

        for root in roots.values():
            if not root.is_dir():
                continue
            for entry in root.glob('edge-*'):
                try:
                    if not entry.is_dir():
                        continue
                    uuid.UUID(entry.name.removeprefix('edge-'))
                    source = checked_profile(entry)
                    if source.parent == root and source not in protected_paths:
                        self.retire_unregistered_profile(root, source)
                except (OSError, ValueError, RuntimeError, self.scan.ApiError) as error:
                    print(f'登录态目录核对跳过 {entry.name} {type(error).__name__}', flush=True)

    def retire_unregistered_profile(self, root, source):
        lease = self.scan.ProfileLease(source).acquire()
        try:
            with registry_lock(self.registry), self.db.cursor() as c:
                roots = self.profile_roots(c)
                retired = RETIRED_PROFILES.resolve()
                if root not in roots.values() or any(retired.is_relative_to(r) or r.is_relative_to(retired) for r in roots.values()):
                    return
                c.execute("SELECT profile_path FROM account_login_binding WHERE profile_path<>''")
                if any(Path(row['profile_path']).resolve() == source for row in c.fetchall()):
                    return
                c.execute("SELECT 1 FROM account_scan_job WHERE id=%s AND state NOT IN ('succeeded','failed','cancelled')",
                          (source.name.removeprefix('edge-'),))
                if c.fetchone() or _browser_uses_profile(source):
                    return
                rows = json.loads(self.registry.read_text(encoding='utf-8-sig'))
                if any(row.get('user_data_dir') and Path(row['user_data_dir']).resolve() == source for row in rows):
                    return
                destination = retired / resource_key(str(root)) / source.name
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.parent.resolve() != destination.parent or destination.exists():
                    raise ValueError('隔离目录已存在或指向其他位置')
                source.rename(destination)
        finally:
            lease.release()

    def reconcile_profile(self,account_id, *, check_membership=False):
        revision=None
        try:
            self.db.begin()
            with self.db.cursor() as c:
                c.execute('SELECT account_status,account_group FROM account_info WHERE account_id=%s FOR UPDATE',(account_id,));account=c.fetchone()
                c.execute('SELECT * FROM account_login_binding WHERE account_id=%s FOR UPDATE',(account_id,));b=c.fetchone()
                if not account or not b:self.db.commit();return
                revision=b['profile_revision']
                destination = self.profile_destination(b, account, self.profile_roots(c)) if check_membership else None
                if b['profile_action']=='none' and not destination:self.db.commit();return
                c.execute("SELECT id FROM account_scan_job WHERE account_id=%s AND state NOT IN ('succeeded','failed','cancelled') LIMIT 1",(account_id,))
                if c.fetchone():raise RuntimeError('账号正在扫码，等待扫码结束')
                if destination:
                    source = checked_profile(b['profile_path'])
                    if source.exists() and _browser_uses_profile(source):
                        raise RuntimeError('浏览器仍在使用登录态，等待关闭后迁移')
                    journal = operation_journal_path(
                        STATE / 'profile-operations', account_id, revision,
                        source, destination, b['expected_user_id'],
                    )
                    target = relocate_profile(source,destination,journal,self.registry,b['expected_user_id'],self.scan)
                elif b['profile_action']=='delete':
                    if account['account_status']!='offline':raise RuntimeError('账号已恢复，拒绝清理登录态')
                    delete_profile(b['profile_path'],self.registry,b['expected_user_id'],self.scan)
                    target=''
                else:
                    if account['account_status']=='offline':raise RuntimeError('掉线账号不能迁移登录态')
                    source = checked_profile(b['profile_path'])
                    journal = operation_journal_path(
                        STATE / 'profile-operations', account_id, revision,
                        source, b['desired_profile_root'], b['expected_user_id'],
                    )
                    target=relocate_profile(source,b['desired_profile_root'],journal,self.registry,b['expected_user_id'],self.scan)
                c.execute("UPDATE account_login_binding SET profile_path=%s,profile_action='none',profile_error='',desired_profile_root='',profile_revision=profile_revision+%s WHERE account_id=%s AND profile_revision=%s",(target,int(destination is not None),account_id,revision))
            self.db.commit()
        except Exception as error:
            self.db.rollback()
            message=str(error)[:500] if isinstance(error,(RuntimeError,ValueError,self.scan.ApiError)) else '目录操作未完成，请检查目录权限、磁盘空间或浏览器占用'
            if check_membership:
                print(f'账号 {account_id} 登录态目录核对待重试：{message}', flush=True)
            with self.db.cursor() as c:
                c.execute('UPDATE account_login_binding SET profile_error=%s WHERE account_id=%s AND profile_revision=%s',(message,account_id,revision))

    def finish(self,g,state,message):
        with self.db.cursor() as c:
            c.execute('UPDATE account_upload_group SET desired_running=0,run_state=%s,run_message=%s,run_pid=NULL,run_heartbeat=NOW(3) WHERE id=%s AND run_id=%s',(state,message,g['id'],g['run_id']))

    def processes(self):
        with self.db.cursor() as c:
            c.execute("SELECT * FROM account_upload_group WHERE deleted=0 AND (system_type IS NULL OR system_type<>'offline')")
            groups=c.fetchall()
        for g in groups:
            key=g['group_key'];directory=group_state(key);directory.mkdir(parents=True,exist_ok=True)
            marker=pause_file(key)
            child=self.children.get(key)
            if not g['desired_running']:
                marker.touch(exist_ok=True)
                if child and child.poll() is None and g['run_state'] != 'error':
                    with self.db.cursor() as c:c.execute("UPDATE account_upload_group SET run_state='pausing',run_message='已停止领取新视频，等待当前上传结束' WHERE id=%s",(g['id'],))
                elif child and child.poll() is not None:
                    self.children.pop(key,None)
                    if g['run_state'] != 'error':
                        self.finish(g,'stopped','上传已暂停，浏览器已释放')
                elif g['run_state']=='pausing':
                    try:FileLease(directory/'running.lock').acquire().release()
                    except RuntimeError:continue
                    self.finish(g,'stopped','上传已暂停')
                continue
            if child:
                code=child.poll()
                if code is not None:
                    self.children.pop(key,None)
                    if g['run_state'] != 'starting' or g['run_pid'] == child.pid:
                        self.finish(g,'stopped' if code==0 else 'error','本组本轮上传已结束' if code==0 else '上传程序退出，请查看该组本地日志后重新启动')
                continue
            if g['run_state']=='running':
                # 管理器重启时不重开已有组；组锁在进程退出后自动释放。
                try:FileLease(directory/'running.lock').acquire().release()
                except RuntimeError:continue
                self.finish(g,'error','原上传进程已结束，请重新启动');continue
            if not self.scan_ready():self.finish(g,'error','请先重启扫码服务，再启动上传');continue
            with self.db.cursor() as c:
                c.execute("SELECT COUNT(*) n FROM account_login_binding b JOIN account_info a ON a.account_id=b.account_id WHERE a.account_group=%s AND b.profile_action<>'none'",(g['id'],))
                if c.fetchone()['n']:self.finish(g,'error','登录态尚在迁移或清理，请完成后重新启动');continue
            try:
                marker.unlink(missing_ok=True)
                logfile=directory/'launcher.log'
                command=[sys.executable,'-u',str(ROOT/'services/group-uploader/group_upload.py'),'--group',key,'--control-id',g['run_id']]
                with logfile.open('ab') as log:
                    child=self.launcher(command,cwd=str(ROOT),stdin=subprocess.DEVNULL,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                self.children[key]=child
                with self.db.cursor() as c:c.execute("UPDATE account_upload_group SET run_pid=%s,run_message='上传程序已启动，正在检查账号与目录',run_heartbeat=NOW(3) WHERE id=%s AND run_id=%s",(child.pid,g['id'],g['run_id']))
            except Exception:
                self.finish(g,'error','无法启动 Python 上传程序，请检查本地运行环境')

    def tick(self):
        atomic_json(STATE/'manager.json',{'pid':os.getpid(),'at':int(time.time()*1000)})
        self.processes()
        self.profiles()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--once',action='store_true');args=parser.parse_args()
    environment();STATE.mkdir(parents=True,exist_ok=True)
    try:lease=FileLease(STATE/'manager.lock','分组控制器已运行').acquire()
    except RuntimeError:return
    db=database();manager=Manager(db)
    try:
        while True:
            try:db.ping(reconnect=True);manager.tick()
            except Exception as error:print('分组控制器暂未完成本轮操作：'+type(error).__name__,flush=True)
            if args.once:break
            time.sleep(1)
    finally:db.close();lease.release()


if __name__=='__main__':main()
