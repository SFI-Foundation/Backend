"""The focused local server must support the current public layout's guest check."""

import unittest
from sqlalchemy import inspect

from scripts.phase1_local import create_app
from __init__ import db
from model.sfi_spec import SfiSpec, SfiCatalogEntry


class BoardReviewSandboxTests(unittest.TestCase):
    def test_health_requires_an_initialized_readable_catalog_without_seeding(self):
        app = create_app('sqlite://')
        with app.app_context():
            client = app.test_client()
            response = client.get('/api/sfi/health')
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json['code'], 'catalog_unavailable')
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.assertEqual(inspect(db.engine).get_table_names(), [])

            db.create_all()
            self.assertEqual(client.get('/api/sfi/health').status_code, 503)
            self.assertEqual(SfiSpec.query.count(), 0)
            db.session.add(SfiSpec(spec_number='16.1', product_name='Synthetic restraint', category='Auto Racing'))
            db.session.commit()
            response = client.get('/api/sfi/health')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json['status'], 'ok')
            self.assertEqual(response.headers['Cache-Control'], 'no-store')

            entry = SfiCatalogEntry(spec_number='16.1', payload='{}')
            db.session.add(entry)
            for payload in ('private-invalid-metadata', '[]', 'null'):
                entry.payload = payload
                db.session.commit()
                response = client.get('/api/sfi/health')
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json['code'], 'catalog_unavailable')
                self.assertNotIn('private-invalid-metadata', response.get_data(as_text=True))
                self.assertEqual(SfiCatalogEntry.query.one().payload, payload)
            db.session.remove()
            db.drop_all()

    def test_real_account_routes_report_guest_without_reading_or_creating_users(self):
        app = create_app('sqlite://')
        client = app.test_client()
        for path in ('/api/sfi/profile', '/api/sfi/settings'):
            response = client.get(path)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(client.patch('/api/sfi/settings', json={}).status_code, 401)
        self.assertEqual(client.put('/api/sfi/profile', json={}).status_code, 401)
        self.assertEqual(client.get('/local-demo/').status_code, 404)
        self.assertEqual(client.get('/api/sfi/manufacturer-demo').status_code, 404)

    def test_retired_account_selector_cannot_be_enabled_and_factory_never_seeds_users(self):
        with self.assertRaises(TypeError):create_app('sqlite://',demo_accounts=True)
        app=create_app('sqlite://');client=app.test_client()
        for method in ['GET','POST']:
            self.assertEqual(client.open('/local-demo/?enabled=true',method=method).status_code,404)
        self.assertFalse(any('demo' in str(route) for route in app.url_map.iter_rules()))
