"""Verify the Phase 2B transaction and Phase 2D history together on synthetic files."""
import unittest
from unittest.mock import patch
from sqlalchemy import select, func
from sqlalchemy.exc import OperationalError
from __init__ import db
import test_document_review as review_fixtures
import test_record_management as management_fixtures
from scripts.manufacturer_local import create_app
from model.sfi_record_management import RecordAudit
from model.sfi_import import ImportStage
from model.sfi_manufacturer import SourceDocument


class ImportAuditTests(unittest.TestCase):
    login=review_fixtures.ReviewTests.login
    upload=review_fixtures.ReviewTests.upload
    process=review_fixtures.ReviewTests.process
    get=review_fixtures.ReviewTests.get
    acknowledge=review_fixtures.ReviewTests.acknowledge
    confirm=review_fixtures.ReviewTests.confirm
    snapshot=review_fixtures.ReviewTests.snapshot

    def setUp(self):
        review_fixtures.ReviewTests.setUp(self)
        self.configuration.update(accounts_enabled=True,record_management_enabled=True)
        self.app=create_app(self.uri,self.configuration);self.app.config['TESTING']=True
        self.client=self.app.test_client();self.login()

    def test_confirm_writes_both_histories_atomically_and_preserves_original_source(self):
        stage=self.acknowledge(self.process(self.upload()));result=self.confirm(stage)
        self.assertEqual(result.status_code,200)
        with self.app.app_context():
            events=db.session.scalars(select(RecordAudit)).all();self.assertTrue(events)
            self.assertTrue(all(e.action=='import_create' and e.actor_id and e.reason and e.import_id==stage['id'] for e in events))
            self.assertTrue(any(e.source_refs for e in events))
            source=db.session.scalar(select(SourceDocument));original=source.extraction
        duplicate=self.confirm(self.get(stage));self.assertEqual(duplicate.status_code,200);self.assertTrue(duplicate.json['idempotent'])
        with self.app.app_context():
            self.assertEqual(db.session.scalar(select(func.count()).select_from(RecordAudit)),len(events))
            self.assertEqual(db.session.scalar(select(SourceDocument)).extraction,original)

    def test_audit_failure_rolls_back_import_and_saved_review_remains_recoverable(self):
        stage=self.acknowledge(self.process(self.upload()));before=self.snapshot()
        with patch('record_management.audit',side_effect=OperationalError('synthetic',{},Exception())):
            self.assertEqual(self.confirm(stage).status_code,409)
        self.assertEqual(before,self.snapshot())
        self.assertEqual(self.get(stage)['status'],'review')
        with self.app.app_context():self.assertEqual(db.session.scalar(select(func.count()).select_from(RecordAudit)),0)
        self.assertEqual(self.confirm(self.get(stage)).status_code,200)

    def test_manual_correction_invalidates_pending_import_and_alias_conflict_requires_review(self):
        first=self.acknowledge(self.process(self.upload()));self.assertEqual(self.confirm(first).status_code,200)
        later=self.acknowledge(self.process(self.upload(review_fixtures.example_document()+b'\nQA revision')))
        base='/api/sfi/private/records'
        catalog=self.client.get(base).json;product=catalog['products'][0]
        row=self.client.get(base+'/products/'+product['key']).json
        values=management_fixtures.ManagementTests.fields(self,'products',row)
        values.update(name='Synthetic confirmed formal identifier',description='Synthetic manually corrected source interpretation',identity_status='confirmed')
        result=self.client.patch(base+'/products/'+row['key'],json=dict(values=values,revision=row['revision'],impact=row['impact'],affected_products=[],reason='Synthetic original source verified by staff'),headers=review_fixtures.HEAD)
        self.assertEqual(result.status_code,200)
        self.assertEqual(self.confirm(later).status_code,409)
        current=self.get(later)
        compared=self.client.post(review_fixtures.BASE+'/'+later['id']+'/compare',json={'revision':current['revision']},headers=review_fixtures.HEAD)
        self.assertEqual(compared.status_code,200)
        self.assertTrue(all(not a['confirmed'] for a in compared.json['plan']['associations']))
        self.assertTrue(compared.json['validation']['issues'])
        # Re-link and explicitly keep the newer reviewed values; no silent overwrite.
        reviewed=self.acknowledge(compared.json);self.assertEqual(self.confirm(reviewed).status_code,200)
        self.assertEqual(self.client.get(base+'/products/'+row['key']).json['description'],values['description'])
        # An explicit later correction may replace reviewed values, but its ledger
        # must retain material/variation distinctions as well as the original source.
        current=self.client.get(base+'/products/'+row['key']).json
        proposed=management_fixtures.ManagementTests.fields(self,'products',current)
        proposed['variations']=['Synthetic manually reviewed variation']
        updated=self.client.patch(base+'/products/'+row['key'],json=dict(values=proposed,revision=current['revision'],impact=current['impact'],affected_products=[],reason='Synthetic variation verification'),headers=review_fixtures.HEAD)
        self.assertEqual(updated.status_code,200)
        third=self.acknowledge(self.process(self.upload(review_fixtures.example_document()+b'\nQA explicit correction')))
        import copy
        plan=copy.deepcopy(third['plan'])
        target=next(p for p in plan['products'] if p['resolution']['target_id']==product['id'])
        target['resolution'].update(action='correct',note='Synthetic explicit source correction authorized by staff')
        saved=self.client.patch(review_fixtures.BASE+'/'+third['id'],json={'revision':third['revision'],'plan':plan},headers=review_fixtures.HEAD)
        self.assertEqual(saved.status_code,200);self.assertEqual(self.confirm(saved.json).status_code,200)
        with self.app.app_context():
            event=db.session.scalar(select(RecordAudit).where(RecordAudit.record_type=='products',RecordAudit.record_key==row['key'],RecordAudit.action=='import_update').order_by(RecordAudit.id.desc()))
            self.assertEqual(event.before['variations'],['Synthetic manually reviewed variation'])
            self.assertEqual(event.after['variations'],[])
