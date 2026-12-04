"""Catalog repair safeguards; all data and validation responses are synthetic."""
import copy
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('revalidate_documents',Path(__file__).parents[1]/'scripts/revalidate_catalog_documents.py')
tool=importlib.util.module_from_spec(spec);spec.loader.exec_module(tool)
URL='https://sfifoundation.com/wp-content/pdfs/specs/Spec_16.1.pdf'


class RevalidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='sfi-pdf-revalidation-');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.database=self.root/'private.db';self.report=self.root/'result.json'
        self.payload=dict(spec_number='16.1',revision_date='March 1, 2026',product_name='Synthetic belts',aliases=['Synthetic alias'],document={'status':'rejected','reason':'Synthetic prior rejection'},document_history=[],local_documents=[{'source':'Synthetic private archive'}])
        with sqlite3.connect(self.database) as c:
            c.execute('CREATE TABLE sfi_catalog_entries(spec_number TEXT PRIMARY KEY,payload TEXT)')
            c.execute('CREATE TABLE manufacturer_records(id INTEGER PRIMARY KEY,value TEXT)')
            c.execute("INSERT INTO manufacturer_records VALUES(1,'Synthetic record remains unchanged')")
            c.execute('INSERT INTO sfi_catalog_entries VALUES(?,?)',('16.1',json.dumps(self.payload)))
        self.previous=self.root/'previous.json';self.previous.write_text(json.dumps({'entries':[dict(canonical_id='16.1',status='verified_current',url=URL,checked_at='2026-01-01T00:00:00Z')]}))

    def validate(self,entries):
        self.assertEqual(entries[0]['document'],{'status':'not_checked','url':URL})
        entries[0]['document']=dict(status='verified_current',url=URL,sha256='a'*64,document_identity_status='identified',spec_number='16.1',effective_date='2026-03-01',latest_change='2026-03-01')
        return dict(checked=1,entries=[dict(canonical_id='16.1',**entries[0]['document'])],results=[])

    def read(self):
        with sqlite3.connect(self.database) as c:return json.loads(c.execute('SELECT payload FROM sfi_catalog_entries').fetchone()[0])

    def run_tool(self,apply=True):return tool.revalidate(self.database,self.previous,self.report,apply)

    def test_fresh_validation_only_repairs_document_state_and_preserves_history(self):
        with patch.object(tool,'validate_links',side_effect=self.validate) as validate:result=self.run_tool()
        validate.assert_called_once();current=self.read()
        self.assertEqual(current['document']['status'],'verified_current')
        self.assertIn(self.payload['document'],current['document_history'])
        self.assertTrue(any(d.get('checked_at')=='2026-01-01T00:00:00Z' for d in current['document_history']))
        for key in ['product_name','aliases','revision_date','local_documents']:self.assertEqual(current[key],self.payload[key])
        with sqlite3.connect(self.database) as c:self.assertEqual(c.execute('SELECT value FROM manufacturer_records').fetchone()[0],'Synthetic record remains unchanged')
        self.assertTrue(Path(result['backup']).is_file());self.assertEqual(Path(result['backup']).stat().st_mode&0o777,0o600)

    def test_historical_positive_cannot_override_fresh_rejection(self):
        def rejected(entries):
            entries[0]['document']={'status':'rejected','url':URL,'reason':'Synthetic wrong revision'}
            return dict(checked=1,entries=[],results=[])
        with patch.object(tool,'validate_links',side_effect=rejected):self.run_tool()
        self.assertEqual(self.read()['document']['status'],'rejected')

    def test_dry_run_and_failed_network_validation_leave_database_unchanged(self):
        with patch.object(tool,'validate_links',side_effect=self.validate):self.run_tool(False)
        self.assertEqual(self.read(),self.payload)
        with patch.object(tool,'validate_links',side_effect=RuntimeError('Synthetic transport failure')):
            with self.assertRaises(RuntimeError):self.run_tool()
        self.assertEqual(self.read(),self.payload)

    def test_concurrent_revocation_is_not_overwritten(self):
        def changed(entries):
            result=self.validate(entries)
            payload=copy.deepcopy(self.payload);payload['document']['reason']='Synthetic newer revocation'
            with sqlite3.connect(self.database) as c:c.execute('UPDATE sfi_catalog_entries SET payload=?',(json.dumps(payload),))
            return result
        with patch.object(tool,'validate_links',side_effect=changed),self.assertRaises(ValueError):self.run_tool()
        self.assertEqual(self.read()['document']['reason'],'Synthetic newer revocation')

    def test_incomplete_or_wrong_revision_evidence_cannot_approve(self):
        for field,value in [('sha256',''),('effective_date','2025-03-01'),('document_identity_status','number_mismatch'),('url','https://example.invalid/private.pdf')]:
            def incomplete(entries):
                result=self.validate(entries);entries[0]['document'][field]=value;return result
            with self.subTest(field=field),patch.object(tool,'validate_links',side_effect=incomplete),self.assertRaises(ValueError):self.run_tool()
            self.assertEqual(self.read(),self.payload)


if __name__=='__main__':unittest.main()
