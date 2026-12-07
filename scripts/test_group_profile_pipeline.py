"""真实 MySQL + 临时账号/目录，验证迁移和清理，不登录或发布。"""
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from group_manager import Manager,environment,database
from profile_storage import atomic_json


class PipelineTest(unittest.TestCase):
    def test_queued_move_and_offline_cleanup_preserve_account(self):
        environment();db=database();token=uuid.uuid4().hex;aid='test-profile-'+token;uid='test-uid-'+token
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'default'/('edge-'+token);source.mkdir(parents=True)
            (source/'Cookies').write_text('dummy');targetroot=root/'group';registry=root/'accounts.json'
            atomic_json(registry,[{'user_id':uid,'cdp_port':64888,'user_data_dir':str(source)}])
            manager=Manager(db);manager.registry=registry
            try:
                with db.cursor() as c:
                    c.execute("INSERT INTO account_info(account_id,account_status,account_group,total_revenue) VALUES(%s,'online',1,12.34)",(aid,))
                    c.execute("INSERT INTO account_login_binding(account_id,scan_account_id,expected_user_id,enabled,profile_path,desired_profile_root,profile_action,profile_revision) VALUES(%s,%s,%s,1,%s,%s,'move',1)",(aid,uid,uid,str(source),str(targetroot)))
                manager.reconcile_profile(aid)
                with db.cursor() as c:
                    c.execute('SELECT * FROM account_login_binding WHERE account_id=%s',(aid,));binding=c.fetchone()
                    self.assertEqual(binding['profile_action'],'none',binding['profile_error'])
                    self.assertEqual(Path(binding['profile_path']),targetroot/source.name)
                    self.assertFalse(source.exists());self.assertEqual((Path(binding['profile_path'])/'Cookies').read_text(),'dummy')
                    c.execute("UPDATE account_info SET account_status='offline',account_group=2 WHERE account_id=%s",(aid,))
                    c.execute("UPDATE account_login_binding SET profile_action='delete',profile_revision=2 WHERE account_id=%s",(aid,))
                manager.reconcile_profile(aid)
                with db.cursor() as c:
                    c.execute('SELECT profile_action,profile_path FROM account_login_binding WHERE account_id=%s',(aid,));binding=c.fetchone()
                    self.assertEqual(binding,{'profile_action':'none','profile_path':''})
                    c.execute('SELECT total_revenue FROM account_info WHERE account_id=%s',(aid,));self.assertEqual(float(c.fetchone()['total_revenue']),12.34)
                self.assertFalse((targetroot/source.name).exists())
            finally:
                with db.cursor() as c:
                    c.execute('DELETE FROM account_login_binding WHERE account_id=%s',(aid,))
                    c.execute('DELETE FROM account_info WHERE account_id=%s',(aid,))
                db.close()


if __name__=='__main__':unittest.main()
