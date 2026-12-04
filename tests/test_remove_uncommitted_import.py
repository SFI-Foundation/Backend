"""Maintenance safeguards use disposable databases and synthetic bytes only."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('remove_import', Path(__file__).parents[1] / 'scripts/remove_uncommitted_import.py')
maintenance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(maintenance)


class RemovalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='sfi-remove-import-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / 'private.db'
        self.uploads = self.root / 'uploads'
        self.uploads.mkdir()
        self.data = b'Synthetic maintenance-test document bytes'
        (self.uploads / 'spool').write_bytes(self.data)
        self.args = dict(stage_id='synthetic-target', filename='synthetic.doc', created_at='2026-01-02 03:04:05',
                         sha256=hashlib.sha256(self.data).hexdigest(), revision=4, reason='Synthetic accidental-upload cleanup')
        with sqlite3.connect(self.database) as c:
            c.executescript('''
                PRAGMA foreign_keys=ON;
                CREATE TABLE sfi_import_stages(id TEXT PRIMARY KEY,filename TEXT,created_at TEXT,sha256 TEXT,revision INTEGER,
                    status TEXT,storage_name TEXT,source_id INTEGER,confirmed_at TEXT,confirmed_by INTEGER,result TEXT,before_confirmation TEXT);
                CREATE TABLE sfi_import_review_events(id INTEGER PRIMARY KEY,stage_id TEXT REFERENCES sfi_import_stages(id),action TEXT);
                CREATE TABLE sfi_record_audit(id INTEGER PRIMARY KEY,import_id TEXT REFERENCES sfi_import_stages(id),reason TEXT);
                CREATE TABLE sfi_import_test_sources(stage_id TEXT REFERENCES sfi_import_stages(id),test_id INTEGER);
                CREATE TABLE manufacturer_records(id INTEGER PRIMARY KEY,value TEXT);
                INSERT INTO manufacturer_records VALUES(1,'Synthetic existing shared-report record');
                INSERT INTO sfi_import_stages(id,filename,status) VALUES('unrelated','unrelated.doc','committed');
                INSERT INTO sfi_import_review_events VALUES(9,'unrelated','confirmed');
            ''')
            c.execute('INSERT INTO sfi_import_stages VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                      (self.args['stage_id'],self.args['filename'],self.args['created_at'],self.args['sha256'],4,'review','spool',None,None,None,None,None))
            c.executemany('INSERT INTO sfi_import_review_events VALUES(?,?,?)', [(i,'synthetic-target',a) for i,a in enumerate(['uploaded','processing','extracted','comparisons_refreshed'],1)])

    def run_remove(self, **changes):
        return maintenance.remove(self.database, self.uploads, **(self.args | changes))

    def snapshot(self):
        with sqlite3.connect(self.database) as c:
            return {t: c.execute('SELECT * FROM '+t+' ORDER BY 1').fetchall() for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def test_exact_removal_preserves_original_backup_committed_records_and_unrelated_history(self):
        before = self.snapshot()
        result = self.run_remove(apply=True)
        backup = Path(result['backup'])
        self.assertEqual((backup/'original.doc').read_bytes(),self.data)
        self.assertEqual((backup/'original.doc').stat().st_mode & 0o777,0o600)
        self.assertFalse((self.uploads/'spool').exists())
        with sqlite3.connect(backup/'database.db') as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM sfi_import_stages').fetchone()[0],2)
        after = self.snapshot()
        self.assertEqual(after['manufacturer_records'],before['manufacturer_records'])
        self.assertEqual(after['sfi_record_audit'],before['sfi_record_audit'])
        self.assertEqual(after['sfi_import_stages'],[r for r in before['sfi_import_stages'] if r[0]=='unrelated'])
        self.assertEqual(after['sfi_import_review_events'],[r for r in before['sfi_import_review_events'] if r[1]=='unrelated'])
        self.assertTrue(json.loads((backup/'receipt.json').read_text())['applied'])

    def test_dry_run_does_not_change_database_files_or_history(self):
        before=self.snapshot()
        self.assertFalse(self.run_remove()['applied'])
        self.assertEqual(self.snapshot(),before)
        self.assertTrue((self.uploads/'spool').exists())
        self.assertFalse(list(self.root.glob('removed-import-*')))

    def test_wrong_identity_revision_and_file_fingerprint_are_rejected(self):
        before=self.snapshot()
        for changes in [dict(filename='other.doc'),dict(created_at='wrong'),dict(revision=3),dict(sha256='0'*64)]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.run_remove(apply=True,**changes)
        (self.uploads/'spool').write_bytes(b'Synthetic changed file')
        with self.assertRaises(ValueError):self.run_remove(apply=True)
        self.assertEqual(self.snapshot(),before)

    def test_committed_or_partially_committed_provenance_is_never_removed(self):
        for field,value in [('status','committed'),('source_id',1),('confirmed_at','2026-01-02'),('confirmed_by',7),('result','{}'),('before_confirmation','{}')]:
            with self.subTest(field=field):
                with sqlite3.connect(self.database) as c:c.execute('UPDATE sfi_import_stages SET '+field+'=? WHERE id=?',(value,'synthetic-target'))
                before=self.snapshot()
                with self.assertRaises(ValueError):self.run_remove(apply=True)
                self.assertEqual(self.snapshot(),before)
                with sqlite3.connect(self.database) as c:c.execute('UPDATE sfi_import_stages SET '+field+'=? WHERE id=?',('review' if field=='status' else None,'synthetic-target'))

    def test_audit_source_links_and_confirmed_events_block_removal(self):
        for table,sql in [('sfi_record_audit',"INSERT INTO sfi_record_audit VALUES(1,'synthetic-target','Synthetic audit')"),
                          ('sfi_import_test_sources',"INSERT INTO sfi_import_test_sources VALUES('synthetic-target',1)"),
                          ('sfi_import_review_events',"INSERT INTO sfi_import_review_events VALUES(20,'synthetic-target','confirmed')")]:
            with self.subTest(table=table):
                with sqlite3.connect(self.database) as c:c.execute(sql)
                before=self.snapshot()
                with self.assertRaises(ValueError):self.run_remove(apply=True)
                self.assertEqual(self.snapshot(),before)
                with sqlite3.connect(self.database) as c:c.execute('DELETE FROM '+table+' WHERE '+('id=20' if table=='sfi_import_review_events' else '1=1'))

    def test_failed_stage_delete_rolls_back_event_deletion_and_keeps_active_original(self):
        with sqlite3.connect(self.database) as c:c.execute("CREATE TRIGGER deny_remove BEFORE DELETE ON sfi_import_stages BEGIN SELECT RAISE(ABORT,'Synthetic failure'); END")
        before=self.snapshot()
        with self.assertRaises(sqlite3.IntegrityError):self.run_remove(apply=True)
        self.assertEqual(self.snapshot(),before)
        self.assertEqual((self.uploads/'spool').read_bytes(),self.data)

    def test_git_storage_is_rejected(self):
        (self.root/'.git').mkdir()
        (self.root/'.git/HEAD').write_text('ref: refs/heads/synthetic-test\n')
        with self.assertRaises(ValueError):self.run_remove(apply=True)


if __name__=='__main__':unittest.main()
