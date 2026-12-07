import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from profile_storage import (
    relocate_profile, delete_profile, atomic_json, compact_profile,
    operation_journal_path,
)
from run_datacenter_upload import scan_module
from upload_runtime import resource_key


class ProfileStorageTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.source=self.root/'default'/('edge-'+str(uuid.uuid4()));self.source.mkdir(parents=True)
        (self.source/'Default').mkdir();(self.source/'Default'/'Cookies').write_bytes(b'fake-login-state')
        self.registry=self.root/'accounts.json';atomic_json(self.registry,[{'user_id':'test','user_data_dir':str(self.source),'cdp_port':64001}])
        self.scan=SimpleNamespace(ProfileLease=scan_module().ProfileLease)
        self.targetroot=self.root/'group-b';self.journal=self.root/'operation.json'
    def tearDown(self):self.temp.cleanup()
    def test_cut_directory_registry_update_and_idempotent_recovery(self):
        target=Path(relocate_profile(self.source,self.targetroot,self.journal,self.registry,'test',self.scan))
        self.assertFalse(self.source.exists());self.assertEqual((target/'Default'/'Cookies').read_bytes(),b'fake-login-state')
        self.assertEqual(json.loads(self.registry.read_text(encoding='utf-8'))[0]['user_data_dir'],str(target))
        self.assertEqual(relocate_profile(self.source,self.targetroot,self.journal,self.registry,'test',self.scan),str(target))
        delete_profile(target,self.registry,'test',self.scan);self.assertFalse(target.exists())
        self.assertTrue(self.registry.exists())
    def test_occupied_profile_cannot_move_or_delete(self):
        lease=self.scan.ProfileLease(self.source).acquire()
        try:
            with self.assertRaises(Exception):relocate_profile(self.source,self.targetroot,self.journal,self.registry,'test',self.scan)
            with self.assertRaises(Exception):delete_profile(self.source,self.registry,'test',self.scan)
            self.assertTrue(self.source.exists())
        finally:lease.release()
    def test_existing_target_never_overwritten(self):
        target=self.targetroot/self.source.name;target.mkdir(parents=True);(target/'keep').write_text('unchanged')
        with self.assertRaises(ValueError):relocate_profile(self.source,self.targetroot,self.journal,self.registry,'test',self.scan)
        self.assertEqual((target/'keep').read_text(),'unchanged');self.assertTrue(self.source.exists())
    def test_empty_target_left_by_failed_scan_does_not_block_move(self):
        target=self.targetroot/self.source.name;target.mkdir(parents=True)
        result=Path(relocate_profile(self.source,self.targetroot,self.journal,self.registry,'test',self.scan))
        self.assertEqual(result,target.resolve())
        self.assertEqual((result/'Default'/'Cookies').read_bytes(),b'fake-login-state')
        self.assertFalse(self.source.exists())
        self.assertEqual(json.loads(self.registry.read_text(encoding='utf-8'))[0]['user_data_dir'],str(result))
    def test_busy_scan_does_not_create_stale_profile_directory(self):
        target=self.targetroot/self.source.name
        lease=self.scan.ProfileLease(self.source).acquire()
        try:
            with self.assertRaises(Exception) as error:self.scan.ProfileLease(target).acquire(create=True)
            self.assertEqual(error.exception.code,'profile_busy')
            self.assertFalse(target.exists())
        finally:lease.release()
    def test_empty_target_is_preserved_when_browser_is_busy(self):
        target=self.targetroot/self.source.name;target.mkdir(parents=True)
        with patch('profile_storage._browser_uses_profile',return_value=True):
            with self.assertRaises(RuntimeError):relocate_profile(self.source,self.targetroot,self.journal,self.registry,'test',self.scan)
        self.assertTrue(target.is_dir());self.assertTrue(self.source.exists())
    def test_failed_creation_releases_profile_lock(self):
        blocked=self.root/'blocked';blocked.write_text('file, not directory')
        with self.assertRaises(OSError):self.scan.ProfileLease(blocked/self.source.name).acquire(create=True)
        lease=self.scan.ProfileLease(self.source).acquire()
        lease.release()
    def test_recovery_after_move_before_registry_commit(self):
        self.targetroot.mkdir();target=self.targetroot/self.source.name
        atomic_json(self.journal,{'source':str(self.source.resolve()),'target':str(target.resolve()),'uid':'test','phase':'prepared'})
        self.source.rename(target)
        self.assertEqual(relocate_profile(self.source,self.targetroot,self.journal,self.registry,'test',self.scan),str(target.resolve()))
    def test_stale_legacy_journal_for_another_path_does_not_block_move(self):
        journal_dir=self.root/'profile-operations';journal_dir.mkdir()
        legacy=journal_dir/(resource_key('account')+'-2.json')
        old_source=self.root/'old-group'/'edge-previous'
        old_target=self.root/'top10'/'edge-previous'
        atomic_json(legacy,{'source':str(old_source),'target':str(old_target),'uid':'test','phase':'complete'})

        journal=operation_journal_path(journal_dir,'account',2,self.source,self.targetroot,'test')
        self.assertNotEqual(journal,legacy)
        self.assertEqual(json.loads(legacy.read_text(encoding='utf-8'))['target'],str(old_target))
        target=Path(relocate_profile(self.source,self.targetroot,journal,self.registry,'test',self.scan))
        self.assertFalse(self.source.exists())
        self.assertEqual((target/'Default'/'Cookies').read_bytes(),b'fake-login-state')
        self.assertEqual(json.loads(legacy.read_text(encoding='utf-8'))['target'],str(old_target))
    def test_matching_legacy_journal_is_reused_for_recovery(self):
        journal_dir=self.root/'profile-operations';journal_dir.mkdir()
        legacy=journal_dir/(resource_key('account')+'-2.json')
        target=self.targetroot/self.source.name
        atomic_json(legacy,{'source':str(self.source.resolve()),'target':str(target.resolve()),'uid':'test','phase':'prepared'})
        self.assertEqual(operation_journal_path(journal_dir,'account',2,self.source,self.targetroot,'test'),legacy)
    def test_new_profile_is_not_deleted_by_stale_request(self):
        newer=self.root/'default'/('edge-'+str(uuid.uuid4()));newer.mkdir()
        atomic_json(self.registry,[{'user_id':'test','user_data_dir':str(newer),'cdp_port':64001}])
        with self.assertRaises(ValueError):delete_profile(self.source,self.registry,'test',self.scan)
        self.assertTrue(newer.exists());self.assertTrue(self.source.exists())
    def test_parent_directory_is_rejected(self):
        with self.assertRaises(ValueError):delete_profile(self.root,self.registry,'test',self.scan)
        self.assertTrue(self.source.exists())

    def test_compaction_keeps_only_login_files(self):
        profile=self.root/'default'/('edge-'+str(uuid.uuid4()))
        network=profile/'Default'/'Network';network.mkdir(parents=True)
        (profile/'Local State').write_bytes(b'encryption-key')
        (network/'Cookies').write_bytes(b'cookie-db')
        (network/'Cookies-wal').write_bytes(b'pending-cookie')
        (network/'TransportSecurity').write_bytes(b'other-network-state')
        (profile/'Default'/'Local Storage').mkdir()
        (profile/'Default'/'Local Storage'/'state').write_bytes(b'web-state')
        (profile/'Default'/'Preferences').write_bytes(b'preferences')
        (profile/'component_crx_cache').mkdir()
        (profile/'component_crx_cache'/'data').write_bytes(b'component')
        with patch('profile_storage._browser_uses_profile',return_value=False):
            preview=compact_profile(profile)
            self.assertGreater(preview['reclaimable'],0)
            self.assertTrue((profile/'Default'/'Local Storage').exists())
            applied=compact_profile(profile,apply=True)
        self.assertEqual(applied['errors'],[])
        self.assertEqual((profile/'Local State').read_bytes(),b'encryption-key')
        self.assertEqual((network/'Cookies').read_bytes(),b'cookie-db')
        self.assertEqual((network/'Cookies-wal').read_bytes(),b'pending-cookie')
        self.assertFalse((network/'TransportSecurity').exists())
        self.assertFalse((profile/'Default'/'Local Storage').exists())
        self.assertFalse((profile/'Default'/'Preferences').exists())
        self.assertFalse((profile/'component_crx_cache').exists())


if __name__=='__main__':unittest.main()
