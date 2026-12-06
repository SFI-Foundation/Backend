"""Existing identity transfer uses disposable SQLite and synthetic hashes only."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.local_administrator import copy_administrator
from scripts.manufacturer_local import create_app


class ExistingAdministratorTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.source = Path(self.directory.name, 'source.db')
        self.target = Path(self.directory.name, 'preview.db')
        for path in (self.source, self.target):
            with sqlite3.connect(path) as c:
                c.executescript('''CREATE TABLE users (id INTEGER PRIMARY KEY, _uid TEXT UNIQUE,
                    _role TEXT, _password TEXT); CREATE TABLE sfi_groups (id INTEGER PRIMARY KEY,
                    name TEXT UNIQUE, can_manage_users INTEGER);
                    CREATE TABLE sfi_user_groups (user_id INTEGER REFERENCES users(id),
                    group_id INTEGER REFERENCES sfi_groups(id), PRIMARY KEY(user_id,group_id));
                    CREATE TABLE history (user_id INTEGER REFERENCES users(id), event TEXT);''')
        with sqlite3.connect(self.source) as c:
            c.execute('INSERT INTO users VALUES (1,?,?,?)', ('existing-admin','Admin','synthetic-hash'))
            c.execute("INSERT INTO sfi_groups VALUES (1,'administrators',1)")
            c.execute('INSERT INTO sfi_user_groups VALUES (1,1)')
        with sqlite3.connect(self.target) as c:
            c.execute('INSERT INTO users VALUES (1,?,?,?)', ('previous-staff','Admin','other-synthetic-hash'))
            c.execute("INSERT INTO history VALUES (1,'existing audit event')")

    def copy(self):
        return copy_administrator(self.source, self.target, 'existing-admin')

    def test_preserves_existing_identity_hash_permissions_audit_and_source(self):
        before = self.source.read_bytes()
        identifier = self.copy()
        self.assertNotEqual(identifier, 1)
        with sqlite3.connect(self.target) as c:
            self.assertEqual(c.execute('SELECT _password FROM users WHERE id=?', (identifier,)).fetchone()[0], 'synthetic-hash')
            self.assertEqual(c.execute('SELECT user_id FROM history').fetchone()[0], 1)
            self.assertEqual(c.execute('SELECT user_id FROM sfi_user_groups').fetchone()[0], identifier)
            self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assertEqual(before, self.source.read_bytes())

    def test_duplicate_identity_is_rejected_without_updates(self):
        self.copy()
        before = self.target.read_bytes()
        with self.assertRaises(ValueError):
            self.copy()
        self.assertEqual(before, self.target.read_bytes())

    def test_conflicting_group_rolls_back_user_insert(self):
        with sqlite3.connect(self.target) as c:
            c.execute("INSERT INTO sfi_groups VALUES (1,'administrators',0)")
        with self.assertRaises(ValueError):
            self.copy()
        with sqlite3.connect(self.target) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM users').fetchone()[0], 1)

    def test_unprivileged_source_is_rejected(self):
        with sqlite3.connect(self.source) as c:
            c.execute("UPDATE users SET _role='User'")
            c.execute('DELETE FROM sfi_user_groups')
        with self.assertRaises(ValueError):
            self.copy()

    def test_identity_alias_collision_is_rejected(self):
        with sqlite3.connect(self.target) as c:
            c.execute("UPDATE users SET _uid='Existing-Admin '")
        with self.assertRaises(ValueError):
            self.copy()

    def test_disabled_staff_cannot_be_allowlisted(self):
        with self.assertRaises(ValueError):
            create_app('sqlite://', dict(enabled=True, secret_key='synthetic-test-key',
                staff_uids=['retired'], disabled_login_uids=['retired']))

    def test_factory_persists_policy_without_seeding_accounts(self):
        from __init__ import db
        from model.user import User
        configuration = dict(enabled=True, secret_key='synthetic-test-key', staff_uids=['existing'],
                             administrator_uid='existing', disabled_login_uids=['retired'])
        app = create_app('sqlite://', configuration)
        with app.app_context():
            db.create_all()
            self.assertEqual(User.query.count(), 0)
            self.assertEqual(app.config['ADMIN_UID'], 'existing')
            self.assertEqual(app.config['DISABLED_LOGIN_UIDS'], ('retired',))
            db.session.remove()
            db.engine.dispose()
        again = create_app('sqlite://', configuration)
        self.assertEqual(again.config['DISABLED_LOGIN_UIDS'], ('retired',))

    def test_credentialless_administrator_survives_preview_preparation_chain(self):
        import json
        from __init__ import db
        from model.user import User
        from model.group import SfiGroup
        from model.sfi_manufacturer_access import upgrade as access_upgrade
        from manufacturer_import import private_engine
        from scripts.prepare_manufacturer_local import prepare_private
        from scripts.prepare_document_review import prepare as document_review
        from scripts.prepare_record_management import prepare as record_management
        from scripts.prepare_expiration_reminders import prepare as expiration
        original = Path(self.directory.name, 'original-account.db')
        app = create_app('sqlite:///' + str(original), dict(enabled=True,
            secret_key='synthetic-test-key', staff_uids=['existing-admin']))
        with app.app_context():
            db.create_all()
            admin = User(name='Synthetic existing admin', uid='existing-admin',
                         password='Synthetic!Private-Fixture-Only', role='Admin')
            group = SfiGroup(name='administrators', can_manage_users=True,
                can_manage_groups=True, can_approve_gear=True, can_view_all_gear=True)
            group.members.append(admin)
            db.session.add(group)
            db.session.commit()
            db.session.remove()
            db.engine.dispose()
        folders = [Path(self.directory.name, stage) for stage in ['a','b','d','e']]
        prepare_private(folders[0], original, 'existing-admin')
        configuration = folders[0] / 'local-configuration.json'
        cfg = json.loads(configuration.read_text())
        cfg['disabled_login_uids'] = ['retired']
        configuration.write_text(json.dumps(cfg))
        # Legacy plaintext sidecars must never propagate into new previews.
        (folders[0] / 'staff-credentials.json').write_text(json.dumps(dict(uid='retired', password='synthetic-only')))
        document_review(folders[0], folders[1])
        engine = private_engine('sqlite:///' + str(folders[1] / 'manufacturer-preview.db'))
        access_upgrade(engine)
        engine.dispose()
        configuration = folders[1] / 'local-configuration.json'
        cfg = json.loads(configuration.read_text())
        cfg['accounts_enabled'] = True
        configuration.write_text(json.dumps(cfg))
        record_management(folders[1], folders[2])
        # Other suites register Phase 2E ORM metadata in this process. Model an
        # actual Phase 2D source, before the additive expiration migration.
        from model.sfi_expiration import TABLES
        engine = private_engine('sqlite:///' + str(folders[2] / 'manufacturer-preview.db'))
        db.metadata.drop_all(engine, tables=[model.__table__ for model in TABLES])
        engine.dispose()
        expiration(folders[2], folders[3])
        for folder in folders:
            if folder != folders[0]:
                self.assertFalse((folder / 'staff-credentials.json').exists())
            cfg = json.loads((folder / 'local-configuration.json').read_text())
            self.assertEqual(cfg['staff_uids'], ['existing-admin'])
            self.assertEqual(cfg['disabled_login_uids'], ['retired'])
            with sqlite3.connect(folder / 'manufacturer-preview.db') as c:
                self.assertEqual(c.execute('SELECT _uid FROM users').fetchall(), [('existing-admin',)])
