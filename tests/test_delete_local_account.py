"""Permanent deletion safety using synthetic, disposable SQLite fixtures only."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.delete_local_account import delete_account, snapshot


class LocalDeletionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        folder = Path(self.directory.name)
        self.database, self.backup = folder/'preview.db', folder/'before.db'
        self.configuration = folder/'configuration.json'
        self.credentials = folder/'staff-credentials.json'
        self.configuration.write_text(json.dumps(dict(enabled=True, administrator_uid='remaining-admin',
            staff_uids=['remaining-admin'], disabled_login_uids=['retired-fixture'])))
        self.credentials.write_text(json.dumps(dict(uid='retired-fixture', password='synthetic-only')))
        with sqlite3.connect(self.database) as c:
            c.executescript('''CREATE TABLE users (id INTEGER PRIMARY KEY, _uid TEXT UNIQUE, _role TEXT, _password TEXT);
                INSERT INTO users VALUES (1,'retired-fixture','Admin','synthetic-old-hash');
                INSERT INTO users VALUES (2,'remaining-admin','Admin','synthetic-admin-hash');
                CREATE TABLE sfi_account_settings (user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, value TEXT);
                INSERT INTO sfi_account_settings VALUES (1,'old preference'),(2,'keep preference');
                CREATE TABLE sfi_user_groups (user_id INTEGER REFERENCES users(id), group_id INTEGER);
                INSERT INTO sfi_user_groups VALUES (1,1),(2,1);
                CREATE TABLE history (id INTEGER PRIMARY KEY, actor_id INTEGER REFERENCES users(id) ON DELETE CASCADE, event TEXT);
                INSERT INTO history VALUES (1,2,'original administrator attribution');
                CREATE TABLE business (id INTEGER PRIMARY KEY, content TEXT);
                INSERT INTO business VALUES (1,'synthetic protected business record');''')
        self.save_backup()

    def save_backup(self):
        with sqlite3.connect(self.database) as c, sqlite3.connect(self.backup) as b:
            c.backup(b)

    def rows(self):
        with sqlite3.connect(self.database) as c:
            return snapshot(c)

    def delete(self, uid='retired-fixture'):
        return delete_account(self.database, self.configuration, self.backup, uid)

    def test_deletes_only_target_login_preferences_and_memberships(self):
        before = self.rows()
        result = self.delete()
        after = self.rows()
        self.assertTrue(result['deleted'])
        self.assertEqual(after['users'], [before['users'][1]])
        self.assertEqual(after['sfi_account_settings'], [(2,'keep preference')])
        self.assertEqual(after['sfi_user_groups'], [(2,1)])
        self.assertEqual(after['history'], before['history'])
        self.assertEqual(after['business'], before['business'])
        self.assertFalse(self.credentials.exists())
        self.assertNotIn(b'synthetic-old-hash', self.database.read_bytes())
        with sqlite3.connect(self.backup) as c:
            self.assertEqual(snapshot(c), before)

    def test_historical_reference_blocks_deletion_without_reassignment_or_cascade(self):
        with sqlite3.connect(self.database) as c:
            c.execute("INSERT INTO history VALUES (2,1,'original retired attribution')")
        self.save_backup()
        before = self.rows()
        with self.assertRaises(ValueError):
            self.delete()
        self.assertEqual(self.rows(), before)
        self.assertTrue(self.credentials.exists())

    def test_unknown_business_cascade_reference_blocks_deletion(self):
        with sqlite3.connect(self.database) as c:
            c.executescript('CREATE TABLE protected (owner INTEGER REFERENCES users(id) ON DELETE CASCADE); INSERT INTO protected VALUES (1);')
        self.save_backup()
        before = self.rows()
        with self.assertRaises(ValueError):
            self.delete()
        self.assertEqual(self.rows(), before)

    def test_unexpected_trigger_side_effect_rolls_back(self):
        with sqlite3.connect(self.database) as c:
            c.execute('CREATE TRIGGER unexpected AFTER DELETE ON users BEGIN DELETE FROM business; END')
        self.save_backup()
        before = self.rows()
        with self.assertRaises(ValueError):
            self.delete()
        self.assertEqual(self.rows(), before)
        self.assertTrue(self.credentials.exists())

    def test_changed_database_requires_fresh_backup(self):
        with sqlite3.connect(self.database) as c:
            c.execute("INSERT INTO users VALUES (3,'other-account','User','synthetic-hash')")
        before = self.rows()
        with self.assertRaises(ValueError):
            self.delete()
        self.assertEqual(self.rows(), before)

    def test_administrator_and_missing_backup_are_protected(self):
        with self.assertRaises(ValueError):
            self.delete('remaining-admin')
        self.backup.unlink()
        with self.assertRaises(ValueError):
            self.delete()
        self.assertEqual(len(self.rows()['users']), 2)

    def test_retry_is_safe_and_does_not_remove_other_credentials(self):
        self.delete()
        self.credentials.write_text(json.dumps(dict(uid='other-account', password='synthetic-only')))
        before = self.rows()
        self.assertFalse(self.delete()['deleted'])
        self.assertEqual(self.rows(), before)
        self.assertTrue(self.credentials.exists())

    def test_session_id_reuse_requires_explicit_migration(self):
        with sqlite3.connect(self.database) as c:
            c.execute('UPDATE users SET id=3 WHERE id=1')
            c.execute('UPDATE sfi_account_settings SET user_id=3 WHERE user_id=1')
            c.execute('UPDATE sfi_user_groups SET user_id=3 WHERE user_id=1')
        self.save_backup()
        with self.assertRaisesRegex(ValueError, 'session identifier migration'):
            self.delete()
