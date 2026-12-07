"""上传子进程的状态回报；暂停仅停止新工作，不强杀正在发布的视频。"""
import json
import os
import threading
from pathlib import Path
import pymysql
from upload_runtime import resource_key

ROOT=Path(__file__).resolve().parent.parent


class UploadPaused(RuntimeError):
    code='upload_paused'


def pause_requested(group):
    return (ROOT/'.tools/upload-runtime/groups'/resource_key(group)/'pause.requested').exists()


class ManagedRun:
    def __init__(self,group,run_id):
        self.group=group;self.run_id=run_id;self.stop=threading.Event();self.thread=None
        for line in (ROOT/'.env.local').read_text(encoding='utf-8-sig').splitlines():
            key,sep,value=line.partition('=')
            if sep and key.strip().startswith('MYSQL_'):os.environ.setdefault(key.strip(),value.strip().strip('"').strip("'"))

    def connection(self):
        return pymysql.connect(host=os.environ['MYSQL_HOST'],port=int(os.environ['MYSQL_PORT']),user=os.environ['MYSQL_USER'],password=os.environ['MYSQL_PASSWORD'],database=os.environ['MYSQL_DATABASE'],charset='utf8mb4',autocommit=True,connect_timeout=5,read_timeout=5,write_timeout=5,cursorclass=pymysql.cursors.DictCursor)

    def pulse(self):
        with self.connection() as db,db.cursor() as c:
            c.execute('SELECT desired_running,run_id FROM account_upload_group WHERE group_key=%s AND deleted=0',(self.group,));row=c.fetchone()
            if not row or row['run_id']!=self.run_id or not row['desired_running']:
                marker=ROOT/'.tools/upload-runtime/groups'/resource_key(self.group)/'pause.requested'
                marker.parent.mkdir(parents=True,exist_ok=True);marker.touch(exist_ok=True)
                return False
            c.execute("UPDATE account_upload_group SET run_state='running',run_pid=%s,run_message='按本组账号与目录上传中',run_heartbeat=NOW(3) WHERE group_key=%s AND run_id=%s AND desired_running=1",(os.getpid(),self.group,self.run_id))
            return True

    def start(self):
        if not self.pulse():raise UploadPaused('上传已暂停或启动请求已失效')
        def work():
            failures=0
            while not self.stop.wait(2):
                try:self.pulse();failures=0
                except Exception:
                    failures+=1
                    if failures>=3:
                        marker=ROOT/'.tools/upload-runtime/groups'/resource_key(self.group)/'pause.requested'
                        marker.touch(exist_ok=True)
        self.thread=threading.Thread(target=work,daemon=True);self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(6)

    def fail(self, message):
        self.close()
        with self.connection() as db, db.cursor() as c:
            c.execute(
                "UPDATE account_upload_group SET desired_running=0,run_state='error',run_message=%s,"
                "run_pid=NULL,run_heartbeat=NOW(3) WHERE group_key=%s AND run_id=%s AND desired_running=1",
                (message, self.group, self.run_id),
            )
