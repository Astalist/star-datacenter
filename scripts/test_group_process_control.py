"""模拟两个子进程，验证启动/暂停控制；不启动真实上传器。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from group_manager import Manager


class Cursor:
    def __init__(self,db):self.db=db;self.result=[]
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def execute(self,sql,args=()):
        if sql.startswith('SELECT * FROM account_upload_group'):self.result=list(self.db.groups)
        elif sql.startswith('SELECT COUNT'):self.result=[{'n':0}]
        elif sql.startswith('UPDATE account_upload_group'):
            self.db.writes.append((sql,args))
            if 'run_pid=%s,run_message' in sql:
                g=next(g for g in self.db.groups if g['id']==args[1]);g['run_pid']=args[0];g['run_state']='running'
            elif 'run_state=\'pausing\'' in sql:
                next(g for g in self.db.groups if g['id']==args[0])['run_state']='pausing'
            elif 'desired_running=0,run_state=%s' in sql:
                g=next(g for g in self.db.groups if g['id']==args[2]);g.update(desired_running=0,run_state=args[0])
    def fetchall(self):return self.result
    def fetchone(self):return self.result[0] if self.result else None


class DB:
    def __init__(self):
        self.groups=[{'id':i,'group_key':'group-test-'+str(i),'run_id':'run-'+str(i),'desired_running':1,'run_state':'starting'} for i in (1,2)]
        self.writes=[]
    def cursor(self):return Cursor(self)


class Child:
    pid=999
    def __init__(self):self.code=None
    def poll(self):return self.code


class ProcessTest(unittest.TestCase):
    def test_worker_error_message_survives_child_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            db = DB()
            group = db.groups[0]
            group.update(desired_running=0, run_state='error', run_message='发布页面暂时无法打开')
            db.groups = [group]
            manager = Manager(db)
            child = Child()
            manager.children[group['group_key']] = child
            state = lambda key: Path(directory) / key
            with patch('group_manager.group_state', state):
                manager.processes()
                child.code = 0
                manager.processes()
            self.assertEqual(group['run_state'], 'error')
            self.assertEqual(group['run_message'], '发布页面暂时无法打开')
            self.assertNotIn(group['group_key'], manager.children)
            self.assertEqual(db.writes, [])

    def test_two_groups_start_once_pause_one_and_wait_for_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            db=DB();calls=[]
            def launch(args,**kwargs):
                calls.append(args);return Child()
            manager=Manager(db,launcher=launch);manager.scan_ready=lambda:True
            state=lambda group:Path(directory)/group
            with patch('group_manager.group_state',state),patch('group_manager.pause_file',lambda group:state(group)/'pause.requested'):
                manager.processes();self.assertEqual(len(calls),2)
                self.assertEqual([args[args.index('--group')+1] for args in calls],['group-test-1','group-test-2'])
                self.assertTrue(all('--control-id' in args for args in calls))
                self.assertTrue(all(Path(args[2]).name=='group_upload.py' and Path(args[2]).parent.name=='group-uploader' for args in calls))
                self.assertTrue(all(not any(arg.startswith('--headless') for arg in args) for args in calls))
                manager.processes();self.assertEqual(len(calls),2)
                db.groups[0]['desired_running']=0;manager.processes()
                self.assertEqual(db.groups[0]['run_state'],'pausing')
                self.assertTrue((state('group-test-1')/'pause.requested').exists())
                self.assertFalse((state('group-test-2')/'pause.requested').exists())
                self.assertIsNone(manager.children['group-test-1'].poll())
                manager.children['group-test-1'].code=0;manager.processes()
                self.assertEqual(db.groups[0]['run_state'],'stopped')
                self.assertIn('group-test-2',manager.children)


if __name__=='__main__':unittest.main()
