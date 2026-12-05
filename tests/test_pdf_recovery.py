"""Recovery evidence, alias and cache safeguards. Synthetic documents/databases only."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import requests

from catalog import document_number
from catalog_import import current_document, inspect_pdf
from catalog_links import discover, validate_links
from catalog_review import ReviewFetcher
from test_phase1_catalog import pdf_bytes

ROOT = Path(__file__).parents[1]
URL = 'https://sfifoundation.com/wp-content/pdfs/specs/Spec_6.1.pdf'


class RecoveryEvidenceTests(unittest.TestCase):
    def test_reviewed_section_alias_requires_exact_revision_and_does_not_strip_suffixes(self):
        doc = inspect_pdf(pdf_bytes(['SFI SPECIFICATION 6.1', 'EFFECTIVE: APRIL 9, 2026',
                                     '3.10 ADJUSTABLE CLUTCH WINDOW (6.1W)']), 'Spec_6.1.pdf')
        self.assertEqual(document_number('6.1W'), '6.1')
        self.assertEqual(document_number('6.1X'), '6.1X')
        self.assertTrue(current_document(doc, dict(spec_number='6.1W', revision_date='April 9, 2026')))
        self.assertFalse(current_document(doc, dict(spec_number='6.1W', revision_date='May 5, 2024')))
        self.assertFalse(current_document(doc, dict(spec_number='6.1X', revision_date='April 9, 2026')))

    def test_discontinued_document_never_becomes_approved_even_when_dates_match(self):
        url = 'https://sfifoundation.com/wp-content/pdfs/specs/Spec_36.2.pdf'
        data = pdf_bytes(['SFI SPECIFICATION 36.2 DISCONTINUED: JUNE 5, 2019',
                          'EFFECTIVE: FEBRUARY 12, 2002'])
        doc = inspect_pdf(data, url)
        self.assertEqual(doc['status'], 'discontinued')
        self.assertEqual(doc['discontinued_date'], '2019-06-05')
        entries = [dict(spec_number='36.2', revision_date='February 12, 2002')]
        with patch('catalog_links.discover', return_value=({url: 'official'}, [])), patch('catalog_links.fetch', return_value=(url, data)):
            validate_links(entries)
        self.assertEqual(entries[0]['document']['status'], 'rejected')
        self.assertEqual(entries[0]['document']['reason'], 'official_discontinued_specification')

    def test_missing_canonical_revision_is_reviewed_without_inventing_a_date(self):
        entries = [dict(spec_number='6.1')]
        with patch('catalog_links.discover', return_value=({URL: 'official'}, [])), patch('catalog_links.fetch', return_value=(URL, pdf_bytes(['SFI SPECIFICATION 6.1 EFFECTIVE: APRIL 9, 2026']))):
            validate_links(entries)
        self.assertEqual(entries[0]['document']['status'], 'needs_review')
        self.assertEqual(entries[0]['document']['reason'], 'missing_canonical_revision')

    def test_discovery_includes_bulletins_and_repairs_only_known_relative_spec_links(self):
        def download(url, _):
            if url.endswith('/guidelinesbulletins/'):
                return url, b'<a href="/wp-content/pdfs/specs/TechBulletin_3.2_022614.pdf">Bulletin</a>'
            if url.endswith('/specifications-list/'):
                return url, b'<a href="Spec_8.1_111202.pdf">8.1</a><a href="other.pdf">Other</a>'
            return url, b'<a href="https://evil.example/specs/Spec_8.1.pdf">Untrusted</a>'
        links, failures = discover(download)
        self.assertFalse(failures)
        self.assertIn('https://www.sfifoundation.com/wp-content/pdfs/specs/Spec_8.1_111202.pdf', links)
        self.assertIn('https://sfifoundation.com/wp-content/pdfs/specs/TechBulletin_3.2_022614.pdf', links)
        self.assertEqual(len(links), 2)


class CachePolicyTests(unittest.TestCase):
    def test_verified_cache_deduplicates_fetches_and_tampering_requires_fresh_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            fetcher = ReviewFetcher(directory, delay=.1)
            with patch('catalog_review.fetch', return_value=(URL, b'%PDF-synthetic')) as download:
                self.assertEqual(fetcher(URL)[1], b'%PDF-synthetic')
                self.assertEqual(fetcher(URL)[1], b'%PDF-synthetic')
                self.assertEqual(download.call_count, 1)
                next(Path(directory).glob('*.bin')).write_bytes(b'%PDF-changed')
                fetcher(URL)
                self.assertEqual(download.call_count, 2)
            self.assertEqual(next(Path(directory).glob('*.bin')).stat().st_mode & 0o777, 0o600)

    def test_retries_are_bounded_and_definitive_missing_documents_are_not_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            fetcher = ReviewFetcher(directory, delay=.1)
            with patch('catalog_review.fetch', side_effect=requests.Timeout()) as download:
                with self.assertRaises(requests.Timeout):
                    fetcher(URL)
                self.assertEqual(download.call_count, 2)
            response = requests.Response()
            response.status_code = 404
            with patch('catalog_review.fetch', side_effect=requests.HTTPError(response=response)) as download:
                with self.assertRaises(requests.HTTPError):
                    fetcher(URL)
                self.assertEqual(download.call_count, 1)


class SelectiveRepairTests(unittest.TestCase):
    def test_unavailable_only_review_includes_legacy_and_preserves_existing_approval(self):
        spec = importlib.util.spec_from_file_location('recovery_tool', ROOT / 'scripts/revalidate_catalog_documents.py')
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database, previous, report = root / 'db.sqlite', root / 'previous.json', root / 'report.json'
            approved = json.dumps({'product_name': 'Synthetic unchanged', 'document': {'status': 'verified_current', 'url': URL}})
            with sqlite3.connect(database) as connection:
                connection.execute('CREATE TABLE sfi_catalog_entries(spec_number TEXT PRIMARY KEY,payload TEXT)')
                connection.execute('CREATE TABLE sfi_specs(spec_number TEXT,spec_pdf TEXT)')
                connection.execute('INSERT INTO sfi_catalog_entries VALUES(?,?)', ('6.1', approved))
                connection.executemany('INSERT INTO sfi_specs VALUES(?,?)', [('6.1', 'specs/Spec_6.1.pdf'), ('36.2', 'specs/Spec_36.2.pdf')])
            previous.write_text('{"entries":[]}')
            def validate(entries):
                self.assertEqual([e['spec_number'] for e in entries], ['36.2'])
                entries[0]['document'] = {'status': 'needs_review', 'reason': 'missing_canonical_revision'}
                return dict(checked=1, entries=[], results=[])
            with patch.object(tool, 'validate_links', side_effect=validate):
                result = tool.revalidate(database, previous, report, True, only_unavailable=True, include_legacy=True)
            with sqlite3.connect(database) as connection:
                self.assertEqual(connection.execute('SELECT payload FROM sfi_catalog_entries WHERE spec_number="6.1"').fetchone()[0], approved)
                legacy = json.loads(connection.execute('SELECT payload FROM sfi_catalog_entries WHERE spec_number="36.2"').fetchone()[0])
                self.assertNotIn('revision_date', legacy)
                self.assertNotIn('_candidate_urls', legacy)
                self.assertEqual(connection.execute('SELECT count(*) FROM sfi_specs').fetchone()[0], 2)
            self.assertEqual(result['after'], {'verified_current': 1, 'needs_review': 1})


if __name__ == '__main__':
    unittest.main()
