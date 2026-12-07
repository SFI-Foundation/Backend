"""Storage, migration and confidentiality tests use only new synthetic files."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from flask import Flask
from sqlalchemy.engine import make_url
from storage_paths import BACKEND_ROOT, StoragePaths, backup_sqlite, configure_storage, database_uri, private_path, sqlite_file
from scripts.migrate_sfi_storage import migrate, sha256, sqlite_fingerprint, verified_copy


class InstanceStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='sfi-storage-qa-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_defaults_and_relative_override_are_independent_of_working_directory(self):
        original = Path.cwd()
        try:
            os.chdir(self.root)
            self.assertEqual(StoragePaths.resolve(env={}).root, BACKEND_ROOT/'instance/sfi')
            self.assertEqual(StoragePaths.resolve(env={'SFI_PRIVATE_DATA_DIR':'instance/sfi/qa'}).root, BACKEND_ROOT/'instance/sfi/qa')
            self.assertFalse((self.root.parent/'sfi-private-data').exists())
        finally:
            os.chdir(original)

    def test_flask_instance_and_external_override_create_private_directories(self):
        instance = self.root/'instance'
        app = Flask('storage-qa', instance_path=str(instance))
        with patch.dict(os.environ, {'SFI_PRIVATE_DATA_DIR':''}):
            paths = configure_storage(app)
        self.assertEqual(paths.root, instance/'sfi')
        for name in ('sources','imports','reports','pdf_cache','backups','config','databases'):
            self.assertEqual(stat.S_IMODE(getattr(paths,name).stat().st_mode),0o700)
        external = StoragePaths.resolve(env={'SFI_PRIVATE_DATA_DIR':str(self.root/'durable')}).ensure()
        self.assertEqual(external.root,self.root/'durable')
        with self.assertRaises(ValueError):
            StoragePaths.resolve(env={'SFI_PRIVATE_DATA_DIR':'static/private'})

    def test_worktree_private_storage_requires_ignore_and_rejects_tracked_or_public_paths(self):
        repo = self.root/'repo';repo.mkdir()
        subprocess.run(['git','init','-q',str(repo)],check=True)
        target=repo/'instance/sfi/tracked.txt';target.parent.mkdir(parents=True)
        target.write_text('Synthetic tracked marker')
        subprocess.run(['git','-C',str(repo),'add','instance/sfi/tracked.txt'],check=True)
        (repo/'.gitignore').write_text('/instance/sfi/\n*.db\n')
        self.assertEqual(private_path(repo/'instance/sfi/safe.db'),repo/'instance/sfi/safe.db')
        with self.assertRaises(ValueError):private_path(target)
        with self.assertRaises(ValueError):private_path(repo/'static/unsafe.db')
        (repo/'static').mkdir(exist_ok=True)
        (repo/'instance/sfi/escape').symlink_to(repo/'static',target_is_directory=True)
        with self.assertRaises(ValueError):private_path(repo/'instance/sfi/escape/private.db')

    def test_maintenance_and_review_cache_share_the_same_worktree_boundary(self):
        from catalog_review import ReviewFetcher
        from scripts.revalidate_catalog_documents import private as review_private
        from scripts.remove_uncommitted_import import private as maintenance_private
        repo=self.root/'maintenance-repo';repo.mkdir()
        subprocess.run(['git','init','-q',str(repo)],check=True)
        (repo/'.gitignore').write_text('/instance/sfi/\n')
        target=repo/'instance/sfi/reports/report.json'
        self.assertEqual(review_private(target),target)
        self.assertEqual(maintenance_private(target),target)
        self.assertEqual(ReviewFetcher(repo/'instance/sfi/pdf_cache').directory,repo/'instance/sfi/pdf_cache')
        for consumer in [review_private,maintenance_private]:
            with self.assertRaises(ValueError):consumer(repo/'static/private.json')

    def test_sqlite_relative_absolute_and_memory_uris_and_mysql_are_preserved(self):
        uri=database_uri('sqlite:///volumes/qa.db',self.root/'instance')
        self.assertEqual(Path(uri.database),self.root/'instance/volumes/qa.db')
        absolute='sqlite:///'+str(self.root/'absolute.db')
        self.assertEqual(str(database_uri(absolute)),absolute)
        self.assertIsNone(sqlite_file('sqlite://'))
        self.assertIsNone(sqlite_file('sqlite:///:memory:'))
        mysql=make_url('mysql+pymysql://synthetic:synthetic%21@127.0.0.1:13376/sfi_storage_qa')
        self.assertEqual(database_uri(mysql),mysql)

    def test_legacy_configuration_accessor_uses_central_storage(self):
        from sfi_config import DEFAULT_PRIVATE_DATA_DIR, private_data_dir
        self.assertEqual(DEFAULT_PRIVATE_DATA_DIR, BACKEND_ROOT/'instance/sfi')
        with patch.dict(os.environ, {'SFI_PRIVATE_DATA_DIR':''}):
            self.assertEqual(private_data_dir(), StoragePaths.resolve().root)
        with patch.dict(os.environ, {'SFI_PRIVATE_DATA_DIR':str(self.root/'durable')}):
            self.assertEqual(private_data_dir(), self.root/'durable')

    def test_file_snapshot_verifies_bytes_links_and_committed_sqlite_wal(self):
        from scripts.backup_sfi_storage import snapshot_files
        paths=StoragePaths(self.root/'private').ensure()
        (paths.sources/'document.docx').write_bytes(b'Synthetic source bytes')
        (paths.tools/'converter').write_bytes(b'Synthetic executable')
        (paths.tools/'converter').chmod(0o700)
        (paths.tools/'alias').symlink_to('converter')
        (paths.root/'tool-alias').symlink_to('tools',target_is_directory=True)
        (paths.run/'transient.log').write_text('Synthetic runtime log')
        with sqlite3.connect(paths.databases/'live.db') as c:
            c.execute('PRAGMA journal_mode=WAL')
            c.execute('CREATE TABLE qa (note TEXT)')
            c.execute("INSERT INTO qa VALUES ('Synthetic WAL record')");c.commit()
            destination=paths.backups/'snapshot'
            manifest=snapshot_files(paths,destination)
            self.assertEqual(sqlite_fingerprint(paths.databases/'live.db'),sqlite_fingerprint(destination/'databases/live.db'))
            self.assertNotIn('databases/live.db-wal',manifest)
        self.assertNotIn('run/transient.log',manifest)
        self.assertEqual((destination/'sources/document.docx').read_bytes(),b'Synthetic source bytes')
        self.assertEqual((destination/'tool-alias/alias').read_bytes(),b'Synthetic executable')
        self.assertEqual(stat.S_IMODE((destination/'tools/converter').stat().st_mode),0o700)
        self.assertEqual(manifest['sources/document.docx'],sha256(destination/'sources/document.docx'))
        outside=self.root/'outside';outside.write_text('Synthetic outside file')
        (paths.sources/'escape').symlink_to(outside)
        with self.assertRaises(ValueError):snapshot_files(paths,paths.backups/'denied')

    def test_online_sqlite_backup_includes_wal_and_keeps_source_unchanged(self):
        path=self.root/'source.db'
        with sqlite3.connect(path) as c:
            c.execute('PRAGMA journal_mode=WAL');c.execute('CREATE TABLE qa (id INTEGER, note TEXT)')
            c.execute("INSERT INTO qa VALUES (1,'Synthetic committed WAL value')");c.commit()
            self.assertTrue(backup_sqlite('sqlite:///'+str(path),self.root/'backups/copy.db'))
            with sqlite3.connect(self.root/'backups/copy.db') as saved:
                self.assertEqual(saved.execute('SELECT count(*) FROM qa').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT count(*) FROM qa').fetchone()[0],1)
        self.assertEqual(stat.S_IMODE((self.root/'backups/copy.db').stat().st_mode),0o600)
        with self.assertRaises(ValueError):backup_sqlite('sqlite:///'+str(path),path)

    def fixture(self):
        source=self.root/'legacy';active=source/'phase2f';(active/'imports').mkdir(parents=True)
        (active/'imports/upload.doc').write_bytes(b'Synthetic uploaded document')
        (source/'customer.docx').write_bytes(b'Synthetic private source')
        (source/'tools/bin').mkdir(parents=True);(source/'tools/bin/converter').write_bytes(b'Synthetic executable');(source/'tools/bin/converter').chmod(0o700)
        with sqlite3.connect(active/'manufacturer-preview.db') as c:
            c.execute('CREATE TABLE qa (id INTEGER PRIMARY KEY, note TEXT, evidence BLOB)')
            c.execute('INSERT INTO qa VALUES (1,?,?)',('Synthetic provenance',b'\x00\xff'))
        (active/'local-configuration.json').write_text(json.dumps({'enabled':True,'secret_key':'synthetic-only-storage-key','import_directory':str(active/'imports'),'word_converter':str(source/'tools/bin/converter')}))
        return source

    def test_migration_verifies_every_byte_rows_schema_and_paths_without_reimporting(self):
        source=self.fixture();destination=self.root/'instance/sfi'
        before={str(p.relative_to(source)):sha256(p) for p in source.rglob('*') if p.is_file()}
        self.assertEqual(migrate(source,destination)['status'],'dry-run')
        self.assertFalse(destination.exists())
        result=migrate(source,destination,apply=True)
        self.assertEqual(result['database_differences'],0);self.assertEqual(result['schema_changes'],0)
        self.assertEqual(before,{str(p.relative_to(source)):sha256(p) for p in source.rglob('*') if p.is_file()})
        self.assertEqual(sqlite_fingerprint(source/'phase2f/manufacturer-preview.db'),sqlite_fingerprint(destination/'databases/manufacturer-preview.db'))
        config=json.loads((destination/'config/local-preview.json').read_text())
        self.assertEqual(config['import_directory'],str(destination/'imports'))
        self.assertEqual(config['word_converter'],str(destination/'tools/bin/converter'))
        self.assertEqual(config['secret_key'],'synthetic-only-storage-key')
        self.assertEqual(stat.S_IMODE((destination/'tools/bin/converter').stat().st_mode),0o700)
        with sqlite3.connect(destination/'databases/manufacturer-preview.db') as c:
            c.execute("INSERT INTO qa VALUES (2,'Synthetic newer live record',NULL)")
        self.assertEqual(migrate(source,destination,apply=True)['status'],'already-migrated')
        with sqlite3.connect(destination/'databases/manufacturer-preview.db') as c:
            self.assertEqual(c.execute('SELECT count(*) FROM qa').fetchone()[0],2)

    def test_conflicts_or_corrupt_copies_never_overwrite_original_data(self):
        source=self.fixture();target=self.root/'copy.doc';target.write_bytes(b'Existing destination')
        original=sha256(source/'customer.docx')
        with self.assertRaises(ValueError):verified_copy(source/'customer.docx',target)
        self.assertEqual(target.read_bytes(),b'Existing destination')
        def corrupt(src,dst):Path(dst).write_bytes(b'Corrupt synthetic copy')
        with patch('scripts.migrate_sfi_storage.shutil.copy2',side_effect=corrupt):
            with self.assertRaises(ValueError):verified_copy(source/'customer.docx',self.root/'corrupt.doc')
        self.assertEqual(sha256(source/'customer.docx'),original)

    def test_contained_converter_links_are_migrated_without_legacy_dependencies(self):
        source=self.fixture()
        (source/'tools/bin/alias').symlink_to('converter')
        (source/'tools/alias-dir').symlink_to('bin',target_is_directory=True)
        destination=self.root/'destination'
        self.assertEqual(migrate(source,destination,apply=True)['status'],'complete')
        self.assertEqual((destination/'tools/bin/alias').read_bytes(),b'Synthetic executable')
        self.assertTrue((destination/'tools/alias-dir').resolve().is_relative_to(destination))
        self.assertEqual((destination/'tools/alias-dir/converter').read_bytes(),b'Synthetic executable')
        other=self.root/'other';other.mkdir();(other/'secret').write_text('Synthetic outside marker')
        (source/'escape').symlink_to(other/'secret')
        with self.assertRaises(ValueError):migrate(source,self.root/'denied',apply=True)

    def test_private_files_have_no_static_or_upload_routes(self):
        from scripts.manufacturer_local import create_app
        from __init__ import db
        from model.group import SfiGroup
        from model.persona import Persona,UserPersona
        from model.user import User
        folder=self.root/'sandbox';folder.mkdir();(folder/'imports').mkdir()
        secret=folder/'imports/secret.txt';secret.write_text('Synthetic private marker')
        app=create_app('sqlite:///'+str(folder/'qa.db'),{'enabled':True,'staff_uids':[], 'secret_key':'synthetic-private-path-marker','imports_enabled':True,'import_directory':str(folder/'imports')})
        with app.app_context():db.create_all()
        client=app.test_client()
        for path in ['/instance/sfi/config/local-preview.json','/static/../instance/sfi/config/local-preview.json','/uploads/../sfi/config/local-preview.json','/instance/sfi/imports/secret.txt']:
            response=client.get(path)
            self.assertIn(response.status_code,(404,403))
            self.assertNotIn(b'Synthetic private marker',response.data)
        self.assertEqual(client.get('/api/sfi/private/imports').status_code,401)


if __name__=='__main__':unittest.main()
