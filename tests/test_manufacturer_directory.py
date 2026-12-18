"""Fictional isolated directory workflow, confidentiality and migration regressions."""
import copy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine, select, func, text, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable, CreateColumn
from __init__ import db
from scripts.manufacturer_local import create_app
from scripts.migrate_manufacturer_directory import upgrade
from manufacturer_directory import (validate, apply, adapt_json, adapt_csv, stable_id,
    specification_map, STATUSES)
from manufacturer_import import digest
from model.sfi_manufacturer import Manufacturer, Enrollment, TestReport, SourceDocument
from model.sfi_record_management import RecordState, RecordAudit
from model.sfi_import import ImportStage, ImportReviewEvent
from model.sfi_spec import SfiSpec, SfiCatalogEntry
from model.user import User
from record_management import EditError

FIXTURES = Path(__file__).parent / 'fixtures'
ADMIN = '/api/sfi/private/directory'
PUBLIC = '/api/sfi/manufacturers'
HEADERS = {'Origin': 'http://localhost:4500', 'X-Requested-With': 'XMLHttpRequest'}


def dataset():
    return json.loads((FIXTURES / 'manufacturer-directory.json').read_text())


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app('sqlite://', dict(enabled=True, directory_enabled=True,
            secret_key='fictional-directory-test-signing-key-at-least-32-characters',
            staff_uids=['staff', 'manufacturer', 'ordinary']))
        from api.sfi_imports import imports_api
        self.app.register_blueprint(imports_api)
        self.app.config['TESTING'] = True
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()
            for uid, role in [('staff', 'Admin'), ('manufacturer', 'Manufacturer'), ('ordinary', 'User'), ('other-admin', 'Admin')]:
                db.session.add(User(name='FICTIONAL TEST ONLY ' + uid, uid=uid, password='Fictional-directory-test-password', role=role))
            for number in ('1.1', '16.1', '3.2A'):
                db.session.add(SfiSpec(product_name='FICTIONAL TEST catalog ' + number, category='Test', spec_number=number))
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()

    def login(self, uid='staff'):
        response = self.client.post('/api/authenticate', json={'uid': uid, 'password': 'Fictional-directory-test-password'})
        self.assertEqual(response.status_code, 200)

    def request(self, method, path, data=None, expected=200):
        result = getattr(self.client, method)(ADMIN + path, json=data, headers=HEADERS)
        self.assertEqual(result.status_code, expected, result.json)
        return result.json

    def stage(self, data=None):
        return self.request('post', '/imports', {'data': data or dataset()}, 201)

    def imported(self, data=None):
        self.login()
        stage = self.stage(data)
        result = self.request('post', '/imports/' + stage['id'] + '/confirm', {'revision': stage['revision'], 'reason': 'Fictional test reviewed'})
        return result

    def publish(self, key='fictional-directory-alpha', spec=None, visible=True, expected=200):
        row = self.request('get', '/manufacturers/' + key)
        revision = row['revision'] if spec is None else next(e['revision'] for e in row['specifications'] if e['specification'] == spec)
        payload = dict(visible=visible, revision=revision, reason='Fictional publication review')
        if spec is not None:
            payload['specification'] = spec
        return self.request('post', '/manufacturers/' + key + '/publication', payload, expected)

    def test_complete_workflow_many_to_many_and_empty(self):
        self.imported()
        self.assertEqual(self.client.get(PUBLIC).json['items'], [])
        for key in ('fictional-directory-alpha', 'fictional-directory-beta', 'fictional-directory-empty'):
            self.publish(key)
        for spec in ('1.1', '16.1'):
            self.publish(spec=spec)
        self.publish('fictional-directory-beta', '1.1')
        result = self.client.get('/api/sfi/specs/1/manufacturers').json
        self.assertEqual(result['total'], 2)
        self.assertEqual(self.client.get(PUBLIC + '/fictional-directory-alpha/specifications').json['total'], 2)
        self.assertEqual(self.client.get(PUBLIC + '/fictional-directory-empty/specifications').json['items'], [])
        self.assertEqual(self.client.get(PUBLIC).json['total'], 3)

    def test_dry_run_no_records_or_history(self):
        self.login()
        result = self.request('post', '/validate', {'data': dataset()})
        self.assertTrue(result['valid'])
        with self.app.app_context():
            for cls in (Manufacturer, Enrollment, RecordAudit, ImportStage, ImportReviewEvent):
                self.assertEqual(db.session.scalar(select(func.count()).select_from(cls)), 0)

    def test_json_csv_adapters_and_strict_schemas(self):
        self.login()
        self.assertEqual(len(adapt_csv((FIXTURES / 'manufacturer-directory.csv').read_text())), 3)
        self.request('post', '/validate', {'format': 'csv', 'data': (FIXTURES / 'manufacturer-directory.csv').read_text()})
        for bad in ({}, [], {'schema_version': True, 'manufacturers': []}, {'schema_version': 1, 'manufacturers': [], 'extra': 1}):
            with self.assertRaises(EditError):
                adapt_json(bad)
        for bad in ('manufacturer_id,name,name\naaa,A,A', 'manufacturer_id,name\naaa,A,extra', 'manufacturer_id,name\naaa',
                    'manufacturer_id,name,existing_manufacturer_id\naaa,A,nope'):
            with self.assertRaises(EditError):
                adapt_csv(bad)

    def test_invalid_rows_duplicates_and_unknown_specs(self):
        self.login()
        row = dataset()['manufacturers'][0]
        cases = []
        for mutate in (
            lambda r: r.update(manufacturer_id='bad/id'),
            lambda r: r.update(name=''), lambda r: r.update(status='certified'),
            lambda r: r.update(private_notes='should never be accepted'),
            lambda r: r.update(profile={'private_email': 'fictional@example.invalid'}),
            lambda r: r.update(profile={'website': 'javascript:alert(1)'}),
            lambda r: r.update(profile={'email': 'invalid'}),
            lambda r: r.update(specifications=[{'specification': '999.999', 'status': 'approved'}]),
            lambda r: r.update(specifications=[{'specification': '1.1', 'status': 'invalid'}]),
            lambda r: r.update(specifications=[{'specification': '1.1'}, {'specification': 'SFI 1.1'}]),
            lambda r: r.update(specifications='1.1')):
            bad = copy.deepcopy(row)
            mutate(bad)
            cases.append([bad])
        cases.append([row, copy.deepcopy(row)])
        for rows in cases:
            result = self.request('post', '/validate', {'data': {'schema_version': 1, 'manufacturers': rows}}, 422)
            self.assertFalse(result['valid'])
            self.assertIn('row', result['errors'][0])
        self.assertEqual(stable_id(' FICTIONAL-ＡLPHA '), 'fictional-alpha')

    def test_invalid_import_retains_review_errors_without_domain_writes(self):
        self.login()
        bad = dataset()
        bad['manufacturers'][0]['specifications'][0]['specification'] = '999.999'
        stage = self.stage(bad)
        self.assertEqual(stage['status'], 'directory_invalid')
        self.request('post', '/imports/' + stage['id'] + '/confirm', {'revision': 1, 'reason': 'Review'}, 409)
        self.assertEqual(self.request('get', '/imports/' + stage['id'])['report']['errors'][0]['row'], 1)
        with self.app.app_context():
            self.assertEqual(db.session.scalar(select(func.count()).select_from(Manufacturer)), 0)

    def test_transaction_failure_preserves_stage_and_rolls_back_all_graph_and_audit(self):
        self.login()
        stage = self.stage()
        from api import sfi_directory_admin as api
        real_apply = api.apply
        def broken(*args, **kwargs):
            real_apply(*args, **kwargs)
            raise RuntimeError('PRIVATE source contents must not leak')
        with patch.object(api, 'apply', side_effect=broken):
            response = self.client.post(ADMIN + '/imports/' + stage['id'] + '/confirm', headers=HEADERS,
                json={'revision': 1, 'reason': 'Test rollback'})
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('PRIVATE', response.text)
        with self.app.app_context():
            self.assertEqual(db.session.scalar(select(func.count()).select_from(Manufacturer)), 0)
            self.assertEqual(db.session.scalar(select(func.count()).select_from(RecordAudit)), 0)
        self.assertEqual(self.request('get', '/imports/' + stage['id'])['status'], 'directory_ready')
        self.request('post', '/imports/' + stage['id'] + '/confirm', {'revision': 1, 'reason': 'Retry'})

    def test_idempotent_repeat_preserves_approval_and_audit(self):
        result = self.imported()
        self.publish()
        self.publish(spec='1.1')
        before = self.request('get', '/manufacturers/fictional-directory-alpha/history')['total']
        second = self.imported()
        self.assertEqual(second['report']['inserted'], 0)
        self.assertEqual(second['report']['relationships_inserted'], 0)
        self.assertEqual(before, self.request('get', '/manufacturers/fictional-directory-alpha/history')['total'])
        again = self.request('post', '/imports/' + result['id'] + '/confirm', {'revision': 1, 'reason': 'Repeat'})
        self.assertTrue(again['idempotent'])
        self.assertEqual(self.client.get(PUBLIC + '?specification=1.1').json['total'], 1)

    def test_name_match_requires_explicit_id_and_preserves_private_identity(self):
        with self.app.app_context():
            m = Manufacturer(name=dataset()['manufacturers'][0]['name'], identity='fictional-preserve-private-identity')
            db.session.add(m)
            db.session.commit()
            mid = m.id
        self.login()
        data = dataset()
        self.assertEqual(self.request('post', '/validate', {'data': data}, 422)['errors'][0]['code'], 'ambiguous')
        data['manufacturers'][0]['existing_manufacturer_id'] = mid
        self.imported(data)
        with self.app.app_context():
            m = db.session.get(Manufacturer, mid)
            self.assertEqual(m.identity, 'fictional-preserve-private-identity')
            self.assertEqual(m.directory_id, 'fictional-directory-alpha')
        data['manufacturers'][1]['existing_manufacturer_id'] = mid
        self.request('post', '/validate', {'data': data}, 422)

    def test_ambiguous_legacy_relationships_require_review(self):
        self.imported()
        with self.app.app_context():
            m = db.session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'fictional-directory-alpha'))
            db.session.add(Enrollment(manufacturer_id=m.id, specification='SFI 1.1'))
            db.session.commit()
        self.assertEqual(self.request('post', '/validate', {'data': dataset()}, 422)['errors'][0]['code'], 'ambiguous')

    def test_missing_records_and_links_never_removed(self):
        self.imported()
        data = dataset()
        data['manufacturers'] = data['manufacturers'][:1]
        data['manufacturers'][0]['specifications'] = []
        self.imported(data)
        with self.app.app_context():
            self.assertEqual(db.session.scalar(select(func.count()).select_from(Manufacturer)), 6)
            self.assertEqual(db.session.scalar(select(func.count()).select_from(Enrollment)), 6)

    def test_manual_create_update_and_approval_withdrawal(self):
        self.login()
        row = dataset()['manufacturers'][0]
        created = self.request('put', '/manufacturers/fictional-directory-alpha', {'manufacturer': row, 'revision': 0, 'reason': 'Create'}, 201)
        self.assertEqual(created['status'], 'approved')
        self.assertFalse(created['visible'])
        self.publish()
        self.assertEqual(self.client.get(PUBLIC + '/fictional-directory-alpha').status_code, 200)
        self.publish(visible=False)
        self.assertEqual(self.client.get(PUBLIC + '/fictional-directory-alpha').status_code, 404)
        self.publish()
        current = self.request('get', '/manufacturers/fictional-directory-alpha')
        row['profile']['display_name'] = 'FICTIONAL TEST ONLY renamed public profile'
        updated = self.request('put', '/manufacturers/fictional-directory-alpha', {'manufacturer': row, 'revision': current['revision'], 'reason': 'Correct approved profile'})
        self.assertFalse(updated['visible'])
        self.request('put', '/manufacturers/fictional-directory-alpha', {'manufacturer': row, 'revision': current['revision'], 'reason': 'Stale'}, 409)

    def test_relationship_change_revokes_link_without_publishing_parent(self):
        self.imported()
        self.publish()
        self.publish(spec='1.1')
        data = dataset()
        data['manufacturers'][0]['specifications'][0]['status'] = 'on-hold'
        self.imported(data)
        self.assertEqual(self.client.get(PUBLIC + '?specification=1.1').json['items'], [])
        self.assertEqual(self.client.get(PUBLIC + '/fictional-directory-alpha').status_code, 200)
        self.publish(spec='1.1', expected=422)

    def test_all_status_and_visibility_combinations_fail_closed(self):
        self.imported()
        with self.app.app_context():
            m = db.session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'fictional-directory-alpha'))
            e = db.session.scalar(select(Enrollment).where(Enrollment.manufacturer_id == m.id, Enrollment.specification == '1.1'))
            for ms in (*STATUSES, 'future-unrecognized'):
                for es in (*STATUSES, 'future-unrecognized'):
                    for mv in (True, False):
                        for ev in (True, False):
                            m.directory_status, m.directory_visible = ms, mv
                            e.directory_status, e.directory_visible = es, ev
                            db.session.commit()
                            found = self.client.get(PUBLIC + '?specification=1.1').json['total']
                            self.assertEqual(found, int(ms == es == 'approved' and mv and ev), (ms, es, mv, ev))

    def test_public_field_allowlist_never_private_contacts_documents_tests_or_paths(self):
        self.imported()
        self.publish()
        self.publish(spec='1.1')
        with self.app.app_context():
            m = db.session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'fictional-directory-alpha'))
            m.directory_profile = {**m.directory_profile, 'private_notes': 'PRIVATE_SENTINEL_NOTES', 'expiration_date': 'PRIVATE_SENTINEL_DATE'}
            state = db.session.get(RecordState, ('manufacturers', str(m.id)))
            state.details = dict(email='PRIVATE_SENTINEL_EMAIL', contact_name='PRIVATE_SENTINEL_CONTACT', address='PRIVATE_SENTINEL_ADDRESS')
            db.session.add(TestReport(manufacturer_id=m.id, identity='fictional-report', number='PRIVATE_SENTINEL_REPORT', laboratory='PRIVATE_SENTINEL_LAB'))
            db.session.add(SourceDocument(manufacturer_id=m.id, sha256='f' * 64, filename='/instance/sfi/PRIVATE_SENTINEL.doc', extraction='PRIVATE_SENTINEL_EXTRACTION'))
            db.session.commit()
        for path in (PUBLIC, PUBLIC + '/fictional-directory-alpha', PUBLIC + '/fictional-directory-alpha/specifications', '/api/sfi/specs/1/manufacturers'):
            result = self.client.get(path)
            self.assertEqual(result.status_code, 200)
            self.assertNotIn('PRIVATE_SENTINEL', result.text)
            self.assertNotIn('instance/sfi', result.text)
            self.assertEqual(result.headers['Cache-Control'], 'no-store')
        row = self.client.get(PUBLIC + '/fictional-directory-alpha').json
        self.assertEqual(set(row), {'manufacturer_id', 'display_name', 'verification_status', 'website'})
        for path in ('/instance/sfi/config/local-preview.json', '/static/../instance/sfi/databases/private.db', '/api/sfi/manufacturers/../../instance/sfi'):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_search_normalization_pagination_and_identifiers(self):
        self.imported()
        for key in ('fictional-directory-alpha', 'fictional-directory-beta', 'fictional-directory-empty'):
            self.publish(key)
        self.publish(spec='1.1')
        self.assertEqual(self.client.get(PUBLIC + '?q=%20ＡＬＰＨＡ%20').json['total'], 1)
        self.assertEqual(self.client.get(PUBLIC + '?q=not-present').json['total'], 0)
        pages = [self.client.get(PUBLIC + f'?page={i}&limit=1').json['items'][0]['manufacturer_id'] for i in (1, 2, 3)]
        self.assertEqual(len(set(pages)), 3)
        self.assertEqual(self.client.get(PUBLIC + '?page=4&limit=1').json['items'], [])
        for query in ('page=0', 'page=100001', 'limit=201', 'limit=-1', 'page=nope', 'q=' + 'x' * 201, 'specification=bad'):
            self.assertEqual(self.client.get(PUBLIC + '?' + query).status_code, 400, query)
        self.assertEqual(self.client.get(PUBLIC + '?specification=SFI%20Spec%201.1').json['total'], 1)
        self.assertEqual(self.client.get(PUBLIC + '?specification=999.999').json['total'], 0)
        for key in ('missing', 'x', 'fictional-directory-pending'):
            self.assertEqual(self.client.get(PUBLIC + '/' + key).status_code, 404)
        self.assertEqual(self.client.get('/api/sfi/specs/999/manufacturers').status_code, 404)
        self.assertEqual(self.client.get('/api/sfi/specs/' + '9' * 40 + '/manufacturers').status_code, 404)
        self.assertEqual(self.client.post(PUBLIC, json={}).status_code, 405)

    def test_staff_only_every_administrative_route(self):
        endpoints = [('post', '/validate'), ('post', '/imports'), ('get', '/imports'),
            ('get', '/imports/missing'), ('post', '/imports/missing/confirm'), ('post', '/imports/missing/refresh'),
            ('put', '/manufacturers/fictional-test'), ('get', '/manufacturers/fictional-test'),
            ('post', '/manufacturers/fictional-test/publication'), ('get', '/manufacturers/fictional-test/history')]
        for method, path in endpoints:
            self.request(method, path, {}, 401)
        for uid in ('ordinary', 'manufacturer', 'other-admin'):
            self.login(uid)
            for method, path in endpoints:
                self.request(method, path, {}, 403)

    def test_origin_host_network_production_and_feature_gates(self):
        self.login()
        self.assertEqual(self.client.post(ADMIN + '/validate', json={'data': dataset()}).status_code, 403)
        self.assertEqual(self.client.get(ADMIN + '/imports', environ_base={'REMOTE_ADDR': '192.0.2.1'}).status_code, 404)
        self.assertEqual(self.client.get(ADMIN + '/imports', headers={'Host': 'untrusted.invalid'}).status_code, 404)
        self.assertEqual(self.client.get(ADMIN + '/imports', headers={'Origin': 'https://untrusted.invalid'}).status_code, 403)
        self.app.config['IS_PRODUCTION'] = True
        self.assertEqual(self.client.get(ADMIN + '/imports').status_code, 404)
        self.app.config['IS_PRODUCTION'] = False
        self.app.config['SFI_MANUFACTURER_DIRECTORY_ADMIN'] = False
        self.assertEqual(self.client.get(ADMIN + '/imports').status_code, 404)
        self.app.config['SFI_MANUFACTURER_DIRECTORY'] = False
        self.assertEqual(self.client.get(PUBLIC).status_code, 503)

    def test_database_errors_are_sanitized(self):
        from sqlalchemy.exc import OperationalError
        with patch('api.sfi_manufacturer_directory.public_manufacturers', side_effect=OperationalError('PRIVATE_SQL', {}, Exception('PRIVATE_VALUE'))):
            result = self.client.get(PUBLIC)
        self.assertEqual(result.status_code, 503)
        self.assertNotIn('PRIVATE', result.text)

    def test_stale_import_refresh_and_history(self):
        self.imported()
        stage = self.stage()
        self.publish()
        self.request('post', '/imports/' + stage['id'] + '/confirm', {'revision': 1, 'reason': 'Stale'}, 409)
        refreshed = self.request('post', '/imports/' + stage['id'] + '/refresh', {'revision': 1})
        self.assertEqual(refreshed['revision'], 2)
        self.request('post', '/imports/' + stage['id'] + '/confirm', {'revision': 2, 'reason': 'Reviewed again'})
        history = self.request('get', '/imports/' + stage['id'])
        self.assertEqual([e['action'] for e in history['events']], ['directory_validate', 'directory_refresh', 'directory_confirm'])
        self.assertEqual(self.request('get', '/imports')['total'], 2)

    def test_catalog_and_archived_record_revocation(self):
        self.imported()
        self.publish()
        self.publish(spec='1.1')
        with self.app.app_context():
            db.session.add(SfiCatalogEntry(spec_number='1.1', payload=json.dumps({'archived': True})))
            db.session.commit()
        self.assertEqual(self.client.get('/api/sfi/specs/1/manufacturers').status_code, 404)
        self.assertEqual(self.client.get(PUBLIC + '/fictional-directory-alpha/specifications').json['total'], 0)
        with self.app.app_context():
            m = db.session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'fictional-directory-alpha'))
            db.session.get(RecordState, ('manufacturers', str(m.id))).archived = True
            db.session.commit()
        self.assertEqual(self.client.get(PUBLIC + '/fictional-directory-alpha').status_code, 404)

    def test_existing_catalog_search_and_private_dashboard(self):
        self.imported()
        self.assertEqual(self.client.get('/api/sfi/specs/search?q=1.1').status_code, 200)
        response = self.client.get('/api/sfi/private/manufacturers')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json['manufacturers']), 6)
        self.assertNotIn('directory_profile', response.json['manufacturers'][0])

    def test_duplicate_constraints(self):
        self.imported()
        with self.app.app_context():
            m = db.session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'fictional-directory-alpha'))
            db.session.add(Manufacturer(name='FICTIONAL other', identity='fictional-new', directory_id=m.directory_id))
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()
            db.session.add(Enrollment(manufacturer_id=m.id, specification='1.1'))
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

    def test_custom_status_never_implicitly_public(self):
        self.app.config['SFI_DIRECTORY_STATUSES'] = (*STATUSES, 'customer-review')
        data = dataset()
        data['manufacturers'][0]['status'] = 'customer-review'
        self.imported(data)
        self.publish(expected=422)
        self.assertEqual(self.client.get(PUBLIC).json['total'], 0)

    def test_manufacturer_role_cannot_publish_even_with_administrator_group(self):
        from model.group import SfiGroup
        with self.app.app_context():
            user = db.session.scalar(select(User).where(User._uid == 'manufacturer'))
            group = SfiGroup(name='administrators')
            group.members.append(user)
            db.session.add(group)
            db.session.commit()
        self.login('manufacturer')
        self.request('post', '/manufacturers/fictional-directory-alpha/publication',
                     {'visible': True, 'revision': 0, 'reason': 'Must deny'}, 403)

    def test_legacy_spec_normalization_reuses_existing_enrollment(self):
        with self.app.app_context():
            m = Manufacturer(name='FICTIONAL TEST ONLY Alpha Workshop', identity='fictional-legacy-normalized')
            db.session.add(m)
            db.session.flush()
            mid = m.id
            db.session.add(Enrollment(manufacturer_id=mid, specification='SFI Spec 1.1'))
            db.session.commit()
        data = dataset()
        data['manufacturers'][0]['existing_manufacturer_id'] = mid
        self.imported(data)
        self.publish()
        current = self.request('get', '/manufacturers/fictional-directory-alpha')
        link = next(e for e in current['specifications'] if e['specification'] == 'SFI Spec 1.1')
        self.request('post', '/manufacturers/fictional-directory-alpha/publication',
            {'visible': True, 'specification': '1.1', 'revision': link['revision'], 'reason': 'Reviewed normalized legacy link'})
        self.assertEqual(self.client.get('/api/sfi/specs/1/manufacturers').json['total'], 1)
        specs = self.client.get(PUBLIC + '/fictional-directory-alpha/specifications').json
        self.assertEqual(specs['items'][0]['spec_number'], '1.1')
        with self.app.app_context():
            self.assertEqual(db.session.scalar(select(func.count()).select_from(Enrollment).where(Enrollment.manufacturer_id == mid)), 3)

    def test_explicit_public_contacts_are_allowlisted(self):
        data = dataset()
        data['manufacturers'][0]['profile'].update(contact_name='FICTIONAL Public Contact',
            email='fictional-public@example.invalid', phone='+1 000 000 0000', address='FICTIONAL example address')
        self.imported(data)
        self.publish()
        result = self.client.get(PUBLIC + '/fictional-directory-alpha').json
        self.assertEqual(result['email'], 'fictional-public@example.invalid')
        self.assertEqual(set(result), {'manufacturer_id', 'display_name', 'verification_status', 'website', 'contact_name', 'email', 'phone', 'address'})

    def test_document_routes_do_not_read_directory_reviews(self):
        self.login()
        stage = self.stage()
        self.app.config['SFI_DOCUMENT_IMPORTS'] = True
        self.assertEqual(self.client.get('/api/sfi/private/imports/' + stage['id']).status_code, 404)

    def test_request_limits_and_malformed_payloads(self):
        self.login()
        self.request('post', '/validate', {'format': 'xlsx', 'data': []}, 422)
        self.request('post', '/validate', {'data': dataset(), 'unexpected': True}, 400)
        result = self.client.post(ADMIN + '/validate', data='x' * (1024 * 1024 + 1), headers=HEADERS,
                                  content_type='application/json')
        self.assertEqual(result.status_code, 413)


class MigrationTests(unittest.TestCase):
    def engine(self):
        return create_engine('sqlite://')

    def test_legacy_rows_preserved_repeatable_migration_and_default_deny(self):
        engine = self.engine()
        with engine.begin() as c:
            c.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
            c.execute(text('CREATE TABLE sfi_import_stages (id VARCHAR(36) PRIMARY KEY)'))
            c.execute(text('CREATE TABLE sfi_manufacturers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, identity VARCHAR(64) NOT NULL UNIQUE, imported_at DATETIME NOT NULL, modified_at DATETIME NOT NULL)'))
            c.execute(text('CREATE TABLE sfi_manufacturer_enrollments (id INTEGER PRIMARY KEY, manufacturer_id INTEGER NOT NULL, specification VARCHAR(32) NOT NULL, catalog_spec_id INTEGER, status VARCHAR(32) NOT NULL, imported_at DATETIME NOT NULL, modified_at DATETIME NOT NULL, UNIQUE(manufacturer_id, specification))'))
            c.execute(text("INSERT INTO sfi_manufacturers VALUES (7, 'FICTIONAL legacy retained', 'fictional-legacy-identity', '2026-01-01', '2026-01-01')"))
            c.execute(text("INSERT INTO sfi_manufacturer_enrollments VALUES (9, 7, '1.1', NULL, 'unconfirmed', '2026-01-01', '2026-01-01')"))
        upgrade(engine)
        upgrade(engine)
        with engine.connect() as c:
            m = c.execute(text('SELECT id,name,identity,directory_id,directory_status,directory_visible FROM sfi_manufacturers')).one()
            self.assertEqual(tuple(m), (7, 'FICTIONAL legacy retained', 'fictional-legacy-identity', None, 'unknown', 0))
            self.assertEqual(tuple(c.execute(text('SELECT id,status,directory_status,directory_visible FROM sfi_manufacturer_enrollments')).one()), (9, 'unconfirmed', 'unknown', 0))
        engine.dispose()

    def test_mysql_ddl_compiles_without_sqlite_specific_operations(self):
        for cls in (Manufacturer, Enrollment, RecordState, RecordAudit):
            self.assertIn('CREATE TABLE', str(CreateTable(cls.__table__).compile(dialect=mysql.dialect())))
            for col in cls.__table__.columns:
                if col.name.startswith('directory_'):
                    self.assertNotIn('PRAGMA', str(CreateColumn(col).compile(dialect=mysql.dialect())))


@unittest.skipUnless(os.environ.get('SFI_DIRECTORY_QA_MYSQL_URI'), 'Set SFI_DIRECTORY_QA_MYSQL_URI to a disposable localhost sfi_directory_qa schema')
class MySQLMigrationTests(MigrationTests):
    def engine(self):
        engine = create_engine(os.environ['SFI_DIRECTORY_QA_MYSQL_URI'], hide_parameters=True)
        if engine.url.host not in ('localhost', '127.0.0.1') or not (engine.url.database or '').startswith('sfi_directory_qa'):
            raise ValueError('Only disposable localhost sfi_directory_qa schemas are allowed')
        # A previous workflow run can leave the complete graph in this same
        # disposable schema. Remove children first using registered FK order;
        # dropping only the minimal legacy tables fails on their dependents.
        from model.sfi_manufacturer import TABLES
        from model.sfi_import import ImportTestSource
        from model.user import Section, UserSection
        from model.persona import Persona, UserPersona
        from model.group import SfiGroup, sfi_user_groups
        classes = [User, Section, UserSection, Persona, UserPersona, SfiGroup,
                   SfiSpec, SfiCatalogEntry, *TABLES, ImportStage,
                   ImportReviewEvent, ImportTestSource, RecordState, RecordAudit]
        db.metadata.drop_all(engine, tables=[c.__table__ for c in classes] + [sfi_user_groups])
        return engine


@unittest.skipUnless(os.environ.get('SFI_DIRECTORY_QA_MYSQL_URI'), 'Set SFI_DIRECTORY_QA_MYSQL_URI to a disposable localhost sfi_directory_qa schema')
class MySQLWorkflowTests(unittest.TestCase):
    def test_atomic_import_repeat_rollback_public_api_and_staff_permissions(self):
        uri = os.environ['SFI_DIRECTORY_QA_MYSQL_URI']
        engine = create_engine(uri, hide_parameters=True)
        if engine.url.host not in ('localhost', '127.0.0.1') or not (engine.url.database or '').startswith('sfi_directory_qa'):
            raise ValueError('Only disposable localhost sfi_directory_qa schemas are allowed')
        from model.sfi_manufacturer import TABLES, Classification, Variation
        from model.sfi_import import ImportTestSource
        from model.user import Section, UserSection
        from model.persona import Persona, UserPersona
        from model.group import SfiGroup, sfi_user_groups
        # Include the complete manufacturer graph, including the repaired
        # full-value classification/variation uniqueness indexes.
        directory_tables = TABLES
        classes = [User, Section, UserSection, Persona, UserPersona, SfiGroup, SfiSpec, SfiCatalogEntry, *directory_tables, ImportStage, ImportReviewEvent,
                   ImportTestSource, RecordState, RecordAudit]
        tables = [c.__table__ for c in classes] + [sfi_user_groups]
        # Explicit disposable schema only; reverse FK order is handled by metadata.
        db.metadata.drop_all(engine, tables=tables)
        db.metadata.create_all(engine, tables=tables)
        upgrade(engine)
        app = create_app(uri, dict(enabled=True, directory_enabled=True,
            synthetic_directory=True, secret_key='fictional-mysql-test-signing-key-at-least-32-characters', staff_uids=['staff', 'maker']))
        with app.app_context():
            db.session.add(User(name='FICTIONAL MYSQL staff', uid='staff', password='Fictional-test-password', role='Admin'))
            db.session.add(User(name='FICTIONAL MYSQL maker', uid='maker', password='Fictional-test-password', role='Manufacturer'))
            for number in ('1.1', '16.1', '3.2A'):
                db.session.add(SfiSpec(spec_number=number, product_name='FICTIONAL MYSQL ' + number, category='Test'))
            db.session.commit()
            actor = db.session.scalar(select(User).where(User._uid == 'staff')).id
            rows = dataset()['manufacturers']
            with Session(db.engine) as session, session.begin():
                first = apply(session, validate(session, rows), actor, 'Fictional MySQL import')
                self.assertEqual(first['inserted'], 6)
            with Session(db.engine) as session, session.begin():
                second = apply(session, validate(session, rows), actor, 'Fictional repeat')
                self.assertEqual(second['inserted'], 0)
                self.assertEqual(second['updated'], 0)
            with self.assertRaises(RuntimeError):
                with Session(db.engine) as session, session.begin():
                    row = copy.deepcopy(rows[0])
                    row['profile']['display_name'] = 'FICTIONAL rollback'
                    apply(session, validate(session, [row]), actor, 'Fictional rollback')
                    raise RuntimeError('Force rollback')
            with Session(db.engine) as session:
                obj = session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'fictional-directory-alpha'))
                self.assertEqual(obj.directory_profile['display_name'], rows[0]['profile']['display_name'])
        client = app.test_client()
        self.assertEqual(client.get(ADMIN + '/imports').status_code, 401)
        self.assertEqual(client.post('/api/authenticate', json={'uid': 'maker', 'password': 'Fictional-test-password'}).status_code, 200)
        self.assertEqual(client.get(ADMIN + '/imports').status_code, 403)
        self.assertEqual(client.post('/api/authenticate', json={'uid': 'staff', 'password': 'Fictional-test-password'}).status_code, 200)
        current = client.get(ADMIN + '/manufacturers/fictional-directory-alpha').json
        response = client.post(ADMIN + '/manufacturers/fictional-directory-alpha/publication', headers=HEADERS,
            json={'revision': current['revision'], 'visible': True, 'reason': 'Fictional MySQL publication'})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(client.get(PUBLIC).json['total'], 1)
        self.assertEqual(client.get('/api/sfi/specs/1/manufacturers').json['items'], [])
        stage = client.post(ADMIN + '/imports', headers=HEADERS, json={'data': dataset()})
        self.assertEqual(stage.status_code, 201, stage.json)
        confirmed = client.post(ADMIN + '/imports/' + stage.json['id'] + '/confirm', headers=HEADERS,
            json={'revision': 1, 'reason': 'Fictional MySQL stage confirmation'})
        self.assertEqual(confirmed.status_code, 200, confirmed.json)
        self.assertEqual(confirmed.json['report']['inserted'], 0)
        with app.app_context():
            obj = db.session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'fictional-directory-alpha'))
            obj.directory_status = 'APPROVED'
            db.session.commit()
        self.assertEqual(client.get(PUBLIC).json['total'], 0)
        self.assertEqual(client.get(PUBLIC + '/fictional-directory-alpha').status_code, 404)
        with app.app_context():
            obj = db.session.scalar(select(Manufacturer).where(Manufacturer.directory_id == 'fictional-directory-alpha'))
            obj.directory_status = 'approved'
            link = db.session.scalar(select(Enrollment).where(Enrollment.manufacturer_id == obj.id, Enrollment.specification == '1.1'))
            link.directory_status, link.directory_visible = 'APPROVED', True
            db.session.commit()
        self.assertEqual(client.get('/api/sfi/specs/1/manufacturers').json['items'], [])
        with app.app_context():
            db.session.remove()
            db.engine.dispose()
        engine.dispose()
