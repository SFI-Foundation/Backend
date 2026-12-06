"""The rehearsal must never depend on the retired real-account credential sidecar."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from testing.manufacturer_access_browser import prepare


class ReadinessFixtureTests(unittest.TestCase):
    def test_synthetic_fixture_has_isolated_identity_and_preserves_reuse_guard(self):
        with tempfile.TemporaryDirectory(prefix='sfi-readiness-fixture-') as folder:
            directory = Path(folder) / 'isolated'
            application = prepare(None, directory)
            cfg = json.loads((directory / 'browser-config.json').read_text())
            runtime = json.loads((directory / 'local-configuration.json').read_text())
            self.assertTrue(cfg['isolated_access_test'])
            self.assertEqual(cfg['api'], 'http://localhost:8615')
            self.assertTrue(cfg['staff']['uid'].startswith('access-qa-staff-'))
            self.assertEqual(runtime['staff_uids'], [cfg['staff']['uid']])
            self.assertFalse((directory / 'staff-credentials.json').exists())
            with sqlite3.connect(directory / 'manufacturer-preview.db') as c:
                self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(), [])
                self.assertTrue(all(name.startswith('Synthetic') for (name,) in c.execute('SELECT name FROM sfi_manufacturers')))
                self.assertEqual(c.execute('SELECT count(*) FROM sfi_import_stages').fetchone()[0], 0)
            with self.assertRaises(ValueError):
                prepare(None, directory)
            client = application.test_client()
            self.assertEqual(client.post('/api/authenticate', json=cfg['staff']).status_code, 200)
            self.assertEqual(client.get('/api/sfi/private/expirations/policy').status_code, 200)
            from __init__ import db
            with application.app_context():
                db.session.remove()
                db.engine.dispose()
