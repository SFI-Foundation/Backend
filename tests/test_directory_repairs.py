"""Regression coverage for the acceptance blockers; only disposable databases."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import secrets
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine, inspect, select, text, MetaData
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.engine import make_url
import test_manufacturer_directory as fixtures
from __init__ import db
from scripts.migrate_manufacturer_directory import upgrade
from model.sfi_manufacturer import Manufacturer, Enrollment, Classification, Variation, ProductModel
from model.sfi_spec import SfiSpec
from model.sfi_record_management import RecordAudit
from manufacturer_directory import validate, apply, publish, directory_image
from manufacturer_import import get_or_add
from storage_paths import BACKEND_ROOT, StoragePaths


def operator_workflow(test, uri, folder, production=False, ddl_engine=None):
    """Real subprocess commands, shared ledger, publication and forced rollback."""
    from scripts.phase1_local import create_app
    from model.user import User, Section, UserSection
    from model.persona import Persona, UserPersona
    from model.group import SfiGroup, sfi_user_groups
    from model.sfi_manufacturer import TABLES
    from model.sfi_import import ImportStage, ImportReviewEvent, ImportTestSource
    from model.sfi_spec import SfiCatalogEntry
    from model.sfi_record_management import RecordState
    engine = create_engine(uri, hide_parameters=True)
    classes = [User, Section, UserSection, Persona, UserPersona, SfiGroup, SfiSpec, SfiCatalogEntry,
               *TABLES, ImportStage, ImportReviewEvent, ImportTestSource, RecordState, RecordAudit]
    db.metadata.create_all(engine, tables=[c.__table__ for c in classes] + [sfi_user_groups])
    app = create_app(uri, directory_enabled=True)
    app.config['IS_PRODUCTION'] = production
    with app.app_context():
        db.session.add(User(name='FICTIONAL Operator', uid='staff', password='Fictional-test-password', role='Admin'))
        db.session.add(User(name='FICTIONAL Maker', uid='maker', password='Fictional-test-password', role='Manufacturer'))
        for number in ('1.1', '16.1', '3.2A'):
            db.session.add(SfiSpec(spec_number=number, product_name='FICTIONAL Catalog', category='Test'))
        db.session.commit()
    config = folder / 'operator.json'
    config.write_text(json.dumps(dict(enabled=True, staff_uids=['staff', 'maker'], production=production)))
    source = folder / 'source.json'
    row = fixtures.dataset()['manufacturers'][0]
    row['provenance'] = 'customer'  # Simulated customer in this disposable QA database.
    source.write_text(json.dumps(dict(schema_version=1, manufacturers=[row])))
    base = [sys.executable, 'scripts/import_manufacturer_directory.py', '--configured-database',
            '--configuration', str(config), '--actor-uid', 'staff']
    env = {**os.environ, 'PYTHON_DOTENV_DISABLED': '1', 'SFI_DATABASE_URI': make_url(uri).render_as_string(hide_password=False)}
    def run(*args, ok=True, command=None):
        completed = subprocess.run((command or base) + list(args), cwd=BACKEND_ROOT, env=env, capture_output=True, text=True)
        secret = make_url(uri).password
        if secret:
            test.assertNotIn(secret, completed.stdout + completed.stderr)
        test.assertEqual(completed.returncode == 0, ok, completed.stdout + completed.stderr)
        return json.loads(completed.stdout) if completed.stdout.strip() else None
    report = run('--source', str(source))
    test.assertTrue(report['valid'])
    with engine.connect() as c:
        test.assertEqual(c.execute(select(Manufacturer.id)).all(), [])
    stage = run('--source', str(source), '--stage')
    confirmed = run('--confirm', stage['id'], '--revision', str(stage['revision']), '--reason', 'Fictional QA review')
    test.assertEqual(confirmed['report']['inserted'], 1)
    test.assertTrue(run('--confirm', stage['id'], '--revision', '1', '--reason', 'Repeated QA')['idempotent'])
    repeated = run('--source', str(source), '--stage')
    test.assertEqual(run('--confirm', repeated['id'], '--revision', '1', '--reason', 'Repeat source')['report']['inserted'], 0)
    key = row['manufacturer_id']
    current = run('--inspect', key)
    run('--publish', key, '--revision', str(current['revision']), '--reason', 'Fictional customer simulation')
    link = next(e for e in current['specifications'] if e['specification'] == '1.1')
    run('--publish', key, '--specification', '1.1', '--revision', str(link['revision']), '--reason', 'Fictional link simulation')
    client = app.test_client()
    test.assertEqual(client.get('/api/sfi/specs/1/manufacturers').json['total'], 1)
    current = run('--inspect', key)
    link = next(e for e in current['specifications'] if e['specification'] == '1.1')
    run('--withdraw', key, '--specification', '1.1', '--revision', str(link['revision']), '--reason', 'Withdraw QA link')
    test.assertEqual(client.get('/api/sfi/specs/1/manufacturers').json['total'], 0)
    run('--withdraw', key, '--revision', str(current['revision']), '--reason', 'Withdraw QA maker')
    test.assertEqual(client.get('/api/sfi/manufacturers/' + key).status_code, 404)
    denied = list(base); denied[denied.index('staff')] = 'maker'
    run('--inspect', key, ok=False, command=denied)
    row.update(manufacturer_id='acceptance-failed-import', name='FICTIONAL Failed Import')
    source.write_text(json.dumps(dict(schema_version=1, manufacturers=[row])))
    pending = run('--source', str(source), '--stage')
    with (ddl_engine or engine).begin() as c:
        if engine.dialect.name == 'sqlite':
            c.exec_driver_sql("CREATE TRIGGER force_audit_failure BEFORE INSERT ON sfi_record_audit BEGIN SELECT RAISE(ABORT, 'fixture failure'); END")
        else:
            c.exec_driver_sql("CREATE TRIGGER force_audit_failure BEFORE INSERT ON sfi_record_audit FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='fixture failure'")
    run('--confirm', pending['id'], '--revision', '1', '--reason', 'Force rollback', ok=False)
    with engine.begin() as c:
        test.assertEqual(c.execute(select(Manufacturer.id).where(Manufacturer.directory_id == row['manufacturer_id'])).all(), [])
        test.assertEqual(c.execute(select(ImportStage.status).where(ImportStage.id == pending['id'])).scalar(), 'directory_ready')
    with (ddl_engine or engine).begin() as c:
        c.exec_driver_sql('DROP TRIGGER force_audit_failure')
    test.assertEqual(run('--confirm', pending['id'], '--revision', '1', '--reason', 'Retry after rollback')['report']['inserted'], 1)
    if production:
        # Deliberately contaminate an authenticated QA MySQL production-mode app.
        # Provenance, not names/IDs or TESTING flags, must enforce exclusion.
        with app.app_context():
            copied = Manufacturer(name='Ordinary Copied Name', identity='copied-qa-row',
                directory_id='ordinary-copied-id', directory_status='approved', directory_visible=True,
                directory_provenance='synthetic', directory_profile={'display_name': 'Ordinary Copied Name'})
            control = Manufacturer(name='Customer Simulation', identity='customer-qa-control',
                directory_id='fictional-customer-control', directory_status='approved', directory_visible=True,
                directory_provenance='customer', directory_profile={'display_name': 'Customer Simulation'})
            db.session.add_all([copied, control]);db.session.flush()
            for m in (copied, control):
                db.session.add(Enrollment(manufacturer_id=m.id, specification='1.1', catalog_spec_id=1,
                    directory_status='approved', directory_visible=True))
            db.session.commit()
        app.config.update(TESTING=True, SFI_SYNTHETIC_DIRECTORY_PREVIEW=True)
        for path in ('/api/sfi/manufacturers', '/api/sfi/manufacturers?q=Ordinary',
                     '/api/sfi/manufacturers?specification=1.1', '/api/sfi/specs/1/manufacturers'):
            response = client.get(path)
            test.assertEqual(response.status_code, 200)
            test.assertNotIn('ordinary-copied-id', response.text)
            test.assertNotIn('Ordinary Copied Name', response.text)
        for suffix in ('', '/specifications'):
            test.assertEqual(client.get('/api/sfi/manufacturers/ordinary-copied-id' + suffix).status_code, 404)
            test.assertEqual(client.get('/api/sfi/manufacturers/fictional-customer-control' + suffix).status_code, 200)
        run('--publish', 'ordinary-copied-id', '--revision', '0', '--reason', 'Must reject copied fixture', ok=False)
        run('--publish', 'ordinary-copied-id', '--specification', '1.1', '--revision', '0', '--reason', 'Must reject copied fixture link', ok=False)
        row['provenance'] = 'synthetic'
        source.write_text(json.dumps(dict(schema_version=1, manufacturers=[row])))
        test.assertFalse(run('--source', str(source), ok=False)['valid'])
        config.write_text(json.dumps(dict(enabled=True, staff_uids=['staff'], production=True, synthetic_directory=True)))
        run('--inspect', key, ok=False)
    with app.app_context():
        db.session.remove(); db.engine.dispose()
    engine.dispose()


def legacy(engine):
    with engine.begin() as c:
        for sql in (
            'CREATE TABLE users(id INTEGER PRIMARY KEY)',
            'CREATE TABLE sfi_import_stages(id VARCHAR(36) PRIMARY KEY)',
            'CREATE TABLE sfi_manufacturers(id INTEGER PRIMARY KEY, name TEXT, identity VARCHAR(64))',
            'CREATE TABLE sfi_manufacturer_enrollments(id INTEGER PRIMARY KEY, manufacturer_id INTEGER, specification VARCHAR(32))',
            "INSERT INTO sfi_manufacturers VALUES(7, 'FICTIONAL legacy preserved', 'fixture-identity')"):
            c.execute(text(sql))


def metadata_signature():
    return {(id(i), i.name) for i in Manufacturer.__table__.indexes}


class MigrationRepairTests(unittest.TestCase):
    def test_sqlite_complete_operator_workflow(self):
        folder = StoragePaths.resolve().qa
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder, prefix='sqlite-operator-') as tmp:
            operator_workflow(self, 'sqlite:///' + str(Path(tmp) / 'operator.db'), Path(tmp))

    def test_multiple_databases_repeat_and_fresh_provision_do_not_mutate_metadata(self):
        before = metadata_signature()
        engines = [create_engine('sqlite://') for _ in range(3)]
        try:
            for engine in engines[:2]:
                legacy(engine)
                upgrade(engine); upgrade(engine)
                with engine.connect() as c:
                    self.assertEqual(c.execute(text('SELECT name FROM sfi_manufacturers WHERE id=7')).scalar(), 'FICTIONAL legacy preserved')
                self.assertEqual(metadata_signature(), before)
                self.assertTrue(any(i['unique'] and i['column_names'] == ['directory_id'] for i in inspect(engine).get_indexes('sfi_manufacturers')))
            db.metadata.create_all(engines[2])
            self.assertEqual(metadata_signature(), before)
            with engines[2].connect() as c:
                self.assertEqual(c.exec_driver_sql('PRAGMA foreign_key_check').all(), [])
        finally:
            for engine in engines: engine.dispose()

    def test_standalone_cli_missing_audit_tables_repeat_preserves_rows(self):
        folder = StoragePaths.resolve().qa
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder, prefix='migration-repair-') as tmp:
            path = Path(tmp) / 'legacy.db'
            engine = create_engine('sqlite:///' + str(path))
            legacy(engine); engine.dispose()
            command = [sys.executable, 'scripts/migrate_manufacturer_directory.py', '--database', 'sqlite:///' + str(path)]
            for _ in range(2):
                run = subprocess.run(command, cwd=BACKEND_ROOT, capture_output=True, text=True,
                    env={**os.environ, 'PYTHON_DOTENV_DISABLED': '1', 'SFI_DATABASE_URI': 'sqlite://'})
                self.assertEqual(run.returncode, 0, run.stderr)
            with sqlite3.connect(path) as c:
                self.assertEqual(c.execute('SELECT id,name,identity FROM sfi_manufacturers').fetchall(), [(7, 'FICTIONAL legacy preserved', 'fixture-identity')])
                self.assertTrue(c.execute("SELECT count(*) FROM sqlite_master WHERE name='sfi_record_audit'").fetchone()[0])
                self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(len(list(Path(tmp).glob('*.bak'))), 2)


class ProvenanceRepairTests(unittest.TestCase):
    setUp = fixtures.DirectoryTests.setUp
    tearDown = fixtures.DirectoryTests.tearDown
    login = fixtures.DirectoryTests.login
    request = fixtures.DirectoryTests.request
    stage = fixtures.DirectoryTests.stage
    imported = fixtures.DirectoryTests.imported
    publish = fixtures.DirectoryTests.publish

    def test_production_contamination_is_excluded_from_every_public_endpoint(self):
        self.imported()
        for key in ('fictional-directory-alpha', 'fictional-directory-beta'):
            self.publish(key)
            self.publish(key, '1.1')
        # A legitimate customer with a fixture-looking ID remains eligible;
        # a synthetic row with an ordinary ID remains excluded.
        with self.app.app_context():
            m = db.session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'fictional-directory-beta'))
            m.directory_provenance = 'customer'
            a = db.session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'fictional-directory-alpha'))
            a.directory_id = 'ordinary-identifier'
            db.session.add(Manufacturer(name='FICTIONAL Missing Provenance', identity='fixture-unknown',
                directory_id='ordinary-unclassified', directory_status='approved', directory_visible=True,
                directory_profile={'display_name': 'FICTIONAL Missing Provenance'}))
            db.session.commit()
        self.app.config.update(IS_PRODUCTION=True, TESTING=True, SFI_SYNTHETIC_DIRECTORY_PREVIEW=True)
        paths = ('/api/sfi/manufacturers', '/api/sfi/manufacturers?q=Alpha', '/api/sfi/manufacturers?specification=1.1', '/api/sfi/specs/1/manufacturers')
        for path in paths:
            result = self.client.get(path)
            self.assertEqual(result.status_code, 200, result.json)
            self.assertNotIn('ordinary-identifier', result.text)
        for suffix in ('', '/specifications'):
            self.assertEqual(self.client.get('/api/sfi/manufacturers/ordinary-identifier' + suffix).status_code, 404)
            self.assertEqual(self.client.get('/api/sfi/manufacturers/fictional-directory-beta' + suffix).status_code, 200)
            self.assertEqual(self.client.get('/api/sfi/manufacturers/ordinary-unclassified' + suffix).status_code, 404)
        self.assertEqual(self.client.post('/api/sfi/private/directory/manufacturers/ordinary-identifier/publication', headers=fixtures.HEADERS,
            json={'visible': True, 'revision': 1, 'reason': 'Must reject production writes'}).status_code, 404)
        with self.app.app_context():
            actor = db.session.scalar(select(fixtures.User).where(fixtures.User._uid == 'staff')).id
            m = db.session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'ordinary-identifier'))
            with self.assertRaises(fixtures.EditError):
                publish(db.session, m.directory_id, True, directory_image(db.session, m)['revision'], actor, 'Must reject')
            with self.assertRaises(fixtures.EditError):
                publish(db.session, m.directory_id, True, 1, actor, 'Must reject', '1.1')
            rows = fixtures.dataset()['manufacturers']
            self.assertFalse(validate(db.session, rows)['valid'])

    def test_synthetic_import_requires_opt_in_and_cannot_be_laundered(self):
        self.imported()
        data = fixtures.dataset()
        data['manufacturers'][0]['provenance'] = 'customer'
        self.assertFalse(self.request('post', '/validate', {'data': data}, 422)['valid'])
        self.app.config.update(TESTING=False, SFI_SYNTHETIC_DIRECTORY_PREVIEW=False)
        self.assertFalse(self.request('post', '/validate', {'data': fixtures.dataset()}, 422)['valid'])
        self.assertEqual(self.client.get('/api/sfi/manufacturers').json['total'], 0)
        with patch.dict(os.environ, {'IS_PRODUCTION': 'true'}):
            with self.assertRaises(ValueError):
                fixtures.create_app('sqlite://', {'enabled': True, 'directory_enabled': True, 'synthetic_directory': True})


MYSQL = os.environ.get('SFI_DIRECTORY_REPAIR_MYSQL_URI')


@unittest.skipUnless(MYSQL, 'Set a disposable localhost SFI_DIRECTORY_REPAIR_MYSQL_URI')
class MySQLRepairTests(unittest.TestCase):
    def engine(self, suffix=''):
        uri = make_url(MYSQL)
        if uri.host not in ('localhost', '127.0.0.1') or not uri.database.startswith('sfi_directory_repair_qa'):
            raise ValueError('Only explicitly named disposable MySQL repair databases are allowed')
        if suffix:
            uri = uri.set(database=uri.database + suffix)
        engine = create_engine(uri, hide_parameters=True)
        # Each test owns this explicitly disposable schema. Repeated suite runs
        # must start clean, with normal FK enforcement and dependency ordering.
        previous = MetaData()
        previous.reflect(engine)
        previous.drop_all(engine)
        return engine

    def test_multi_database_and_standalone_cli_then_fresh_schema(self):
        before = metadata_signature()
        for suffix in ('_one', '_two'):
            engine = self.engine(suffix)
            legacy(engine)
            command = [sys.executable, 'scripts/migrate_manufacturer_directory.py', '--configured-database', '--mysql-backup-confirmed']
            # Fresh process, real missing-table path already exercised on _one;
            # also verifies repeats without credentials on argv.
            run = subprocess.run(command, cwd=BACKEND_ROOT, capture_output=True, text=True,
                env={**os.environ, 'PYTHON_DOTENV_DISABLED': '1', 'SFI_DATABASE_URI': engine.url.render_as_string(hide_password=False)})
            self.assertEqual(run.returncode, 0, run.stderr)
            upgrade(engine); upgrade(engine)
            self.assertEqual(metadata_signature(), before)
            engine.dispose()
        engine = self.engine('_fresh')
        from model.sfi_manufacturer import upgrade as provision
        SfiSpec.__table__.create(engine)
        provision(engine)
        self.assertEqual(metadata_signature(), before)
        engine.dispose()

    def test_complete_text_values_uniqueness_and_repair_idempotency(self):
        engine = self.engine('_values')
        from model.sfi_manufacturer import upgrade as provision
        from scripts.migrate_manufacturer_value_indexes import upgrade as repair
        SfiSpec.__table__.create(engine); provision(engine)
        with Session(engine) as s, s.begin():
            m = Manufacturer(name='FICTIONAL Text Values', identity='fixture-text-values');s.add(m);s.flush()
            e = Enrollment(manufacturer_id=m.id, specification='1.1');s.add(e);s.flush()
            p = ProductModel(enrollment_id=e.id, identity='fixture-product', name='FICTIONAL Product', description='Fixture');s.add(p);s.flush()
            product = p.id
            values = ['長い値' * 1800 + 'A', '長い値' * 1800 + 'B', 'Case', 'case', 'case ']
            for value in values:
                one = get_or_add(s, Classification, {'product_id': product, 'source_value': value})
                self.assertEqual(one.id, get_or_add(s, Classification, {'product_id': product, 'source_value': value}).id)
                get_or_add(s, Variation, {'product_id': product, 'kind': 'variation', 'source_value': value})
        for _ in range(2): repair(engine)
        with Session(engine) as s:
            self.assertEqual(s.scalars(select(Classification.source_value).order_by(Classification.id)).all(), values)
            s.add(Classification(product_id=product, source_value=values[0]))
            with self.assertRaises(IntegrityError): s.commit()
            s.rollback()
            self.assertEqual(len(s.scalars(select(Variation)).all()), len(values))
        engine.dispose()

    def test_mysql_production_complete_operator_workflow(self):
        admin = self.engine('_operator')
        password = secrets.token_urlsafe(32)
        username = 'directory_qa_' + secrets.token_hex(4)
        with admin.begin() as c:
            c.execute(text(f"CREATE USER '{username}'@'%' IDENTIFIED BY :password"), {'password': password})
            c.execute(text(f"GRANT ALL ON `{admin.url.database}`.* TO '{username}'@'%'"))
        uri = admin.url.set(username=username, password=password)
        folder = StoragePaths.resolve().qa
        folder.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(dir=folder, prefix='mysql-operator-') as tmp:
                operator_workflow(self, uri, Path(tmp), production=True, ddl_engine=admin)
        finally:
            with admin.begin() as c: c.execute(text(f"DROP USER '{username}'@'%'"))
            admin.dispose()
