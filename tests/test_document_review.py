"""Fictional Word documents only. All mutation tests use isolated private databases."""
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from sqlalchemy import select,func
from __init__ import db
from fixtures.documents import example_document
from manufacturer_documents import validate,extract_docx,DocumentError
from manufacturer_review import project,catalog_snapshot,json_text
from model.sfi_manufacturer import Manufacturer,TestReport,TestEvidence,ProductModel,ProductTest,SourceDocument
from model.sfi_import import ImportStage,ImportReviewEvent
from model.user import User
from scripts.manufacturer_local import create_app
from scripts.phase1_local import create_app as public_app

BASE='/api/sfi/private/imports'
HEAD={'X-Requested-With':'XMLHttpRequest','Origin':'http://localhost:4500'}
PASSWORD='Fictional-test-password-2026'


def changed_document(data,replacements):
    output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source,zipfile.ZipFile(output,'w') as target:
        for name in source.namelist():
            value=source.read(name)
            for old,new in replacements.items():value=value.replace(old.encode(),new.encode())
            target.writestr(zipfile.ZipInfo(name,(2026,1,1,0,0,0)),value)
    return output.getvalue()


class FormatTests(unittest.TestCase):
    def test_docx_reuses_phase2a_graph_shared_reports_multiline_and_missing_dates(self):
        data=example_document();validate(data,'Fictional.docx');extracted=extract_docx(data)
        plan,rows=project(extracted,'Fictional.docx','1'*64)
        self.assertEqual(len(plan['products']),2);self.assertEqual(len(plan['reports']),2);self.assertEqual(len(plan['tests']),3)
        self.assertIn('\n',plan['products'][0]['description']);self.assertFalse(plan['tests'][2]['accept_unknown'])
        self.assertEqual(len(plan['associations']),3);self.assertTrue(any(r['review'] for r in rows))
        self.assertEqual(data,example_document())
    def test_genuine_fictional_legacy_word_and_encrypted_fib_validation(self):
        import olefile
        fixture=Path(__file__).parent/'fixtures/fictional-manufacturer.doc'
        data=fixture.read_bytes();self.assertEqual(validate(data,fixture.name),'.doc')
        with tempfile.TemporaryDirectory() as folder:
            encrypted=Path(folder)/'fictional.doc';encrypted.write_bytes(data)
            with olefile.OleFileIO(encrypted,write_mode=True) as ole:
                stream=bytearray(ole.openstream('WordDocument').read());stream[11]|=1;ole.write_stream('WordDocument',bytes(stream))
            with self.assertRaises(DocumentError):validate(encrypted.read_bytes(),encrypted.name)

    def test_single_product_document_uses_the_existing_importer(self):
        from docx import Document
        document=Document();document.add_paragraph('Manufacturer: Fictional Single Workshop');document.add_paragraph('SFI Specification: 1.1')
        table=document.add_table(rows=2,cols=5)
        for cell,value in zip(table.rows[0].cells,['Product','Report','Current','Expiration','Spec']):cell.text=value
        for cell,value in zip(table.rows[1].cells,['Spin Test:\nFictional single product','FICT-SINGLE','01/31/2026','03/31/2027','Fictional class']):cell.text=value
        output=io.BytesIO();document.save(output);plan,rows=project(extract_docx(output.getvalue()),'Fictional single.docx','4'*64)
        self.assertEqual(len(plan['products']),1);self.assertEqual(len(plan['tests']),1);self.assertEqual(plan['tests'][0]['source_refs'],['1:2'])

    def test_docx_vertical_horizontal_merges_and_ordinary_blanks(self):
        from docx import Document
        document=Document();document.add_paragraph('Manufacturer: Fictional Merge');document.add_paragraph('SFI Specification: 1.1')
        table=document.add_table(rows=4,cols=5)
        for i,text in enumerate(['Product','Report','Current','Expiration','Spec']):table.cell(0,i).text=text
        table.cell(1,0).text='Spin Test:\nFictional product A';table.cell(2,0).text='Spin Test:\nFictional product B'
        table.cell(1,1).text='FICT-MERGED';table.cell(1,1).merge(table.cell(2,1))
        for r in [1,2]:table.cell(r,2).text='01/31/2026';table.cell(r,3).text='03/31/2027';table.cell(r,4).text='Class'
        table.cell(3,0).merge(table.cell(3,4)).text='Fictional section heading'
        output=io.BytesIO();document.save(output);extracted=extract_docx(output.getvalue())
        plan,rows=project(extracted,'Fictional.docx','2'*64)
        self.assertEqual(len(plan['reports']),1);self.assertEqual(len(plan['products']),2)
        self.assertTrue(any(any('inherited_from' in c for c in r['cells']) for r in rows))
    def test_malformed_disguised_encrypted_external_and_bomb_archives_rejected(self):
        for data,name in [(b'not Word','bad.doc'),(b'PKcorrupt','bad.docx'),(example_document(),'bad.pdf'),(b'', 'empty.docx'),(b'x'*(8*1024*1024+1),'large.docx')]:
            with self.subTest(name=name),self.assertRaises(DocumentError):validate(data,name)
        for path,value in [('../escape.xml','<x/>'),('word/embeddings/object.bin','bad'),('word/unsafe.xml','<!DOCTYPE x [<!ENTITY secret SYSTEM "file:///etc/passwd">]><x>&secret;</x>'),('word/bomb.xml','x'*1000000)]:
            out=io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(example_document())) as source,zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as target:
                for name in source.namelist():target.writestr(name,source.read(name))
                target.writestr(path,value)
            with self.subTest(path=path),self.assertRaises(DocumentError):validate(out.getvalue(),'unsafe.docx')
        external=changed_document(example_document(),{'Target="word/document.xml"':'Target="https://invalid.example/file" TargetMode="External"'})
        with self.assertRaises(DocumentError):validate(external,'external.docx')


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='sfi-fictional-import-');self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)
        self.configuration={'enabled':True,'secret_key':'fictional-review-signing-key-at-least-32-characters','staff_uids':['staff','second'],
            'imports_enabled':True,'import_directory':str(self.folder/'uploads')}
        self.uri='sqlite:///'+str(self.folder/'review.db');self.app=create_app(self.uri,self.configuration);self.app.config['TESTING']=True
        with self.app.app_context():
            db.create_all()
            for uid,role in [('staff','Admin'),('second','Admin'),('ordinary','User'),('unlisted','Admin')]:db.session.add(User(name='Fictional '+uid,uid=uid,password=PASSWORD,role=role))
            db.session.commit()
        self.client=self.app.test_client();self.login()
    def login(self,uid='staff',client=None):
        client=client or self.client
        self.assertEqual(client.post('/api/authenticate',json={'uid':uid,'password':PASSWORD}).status_code,200)
    def upload(self,data=None,name='Fictional.docx',client=None):
        response=(client or self.client).post(BASE,data={'file':(io.BytesIO(data or example_document()),name)},headers=HEAD)
        self.assertIn(response.status_code,(200,201),response.json);return response.json
    def process(self,stage):
        r=self.client.post(BASE+'/'+stage['id']+'/process',headers=HEAD);self.assertEqual(r.status_code,200,r.json)
        return r.json
    def get(self,stage):
        return self.client.get(BASE+'/'+stage['id'],headers=HEAD).json
    def acknowledge(self,stage):
        plan=copy.deepcopy(stage['plan']);plan['accept_source_flags']=True
        for row in plan['tests']:row['accept_unknown']=True
        for row in plan['reports']:row['unknown']=True
        for row in plan['associations']:row['confirmed']=True
        for group in ['manufacturers','enrollments','products','reports','tests']:
            for row in plan[group]:
                options=stage['validation']['candidates'][group][row['key']]
                if options:row['resolution'].update(action='link',target_id=options[0]['id'],keep_existing=True)
                elif row['resolution']['action']=='unresolved' and row['resolution']['target_id']:
                    row['resolution'].update(action='link',keep_existing=True)
        if stage['duplicate_source_id']:plan['document_resolution']='link'
        r=self.client.patch(BASE+'/'+stage['id'],json={'revision':stage['revision'],'plan':plan},headers=HEAD)
        self.assertEqual(r.status_code,200,r.json);return r.json
    def confirm(self,stage,client=None):
        return (client or self.client).post(BASE+'/'+stage['id']+'/confirm',json={'revision':stage['revision']},headers=HEAD)
    def snapshot(self):
        with self.app.app_context():return json_text(catalog_snapshot(db.session))
    def test_upload_review_edit_refresh_commit_dashboard_and_idempotency(self):
        before=self.snapshot();stage=self.process(self.upload());self.assertEqual(before,self.snapshot())
        self.assertTrue(stage['validation']['issues']);self.assertEqual(self.confirm(stage).status_code,422)
        plan=copy.deepcopy(stage['plan']);plan['products'][0]['name']='Fictional corrected product'
        response=self.client.patch(BASE+'/'+stage['id'],json={'revision':stage['revision'],'plan':plan},headers=HEAD)
        self.assertEqual(response.status_code,200,response.json);stage=self.get(stage)
        self.assertEqual(stage['plan']['products'][0]['name'],'Fictional corrected product')
        self.assertNotEqual(stage['original']['products'][0]['name'],stage['plan']['products'][0]['name']);self.assertEqual(before,self.snapshot())
        self.assertTrue(any(e['action']=='review_saved' for e in stage['events']))
        stage=self.acknowledge(stage);result=self.confirm(stage);self.assertEqual(result.status_code,200,result.json)
        after=self.snapshot();self.assertEqual(self.confirm(stage).status_code,200);self.assertEqual(after,self.snapshot())
        dashboard=self.client.get('/api/sfi/private/manufacturers').json
        self.assertEqual(dashboard['overview']['models'],2);self.assertEqual(dashboard['overview']['reports'],2)
        self.assertTrue(any(p['name']=='Fictional corrected product' for p in dashboard['products']))
        history=self.client.post(BASE+'/history',json={'query':'Fictional','status':'committed'},headers=HEAD)
        self.assertEqual(history.json['total'],1);self.assertGreater(history.json['items'][0]['result']['created'],0)
        restored=create_app(self.uri,self.configuration).test_client();self.login(client=restored)
        self.assertEqual(restored.get(BASE+'/'+stage['id']).json['status'],'committed')
    def test_duplicate_uploads_and_concurrent_confirmation_do_not_duplicate(self):
        upload=self.upload();self.assertEqual(self.upload()['id'],upload['id'])
        stage=self.acknowledge(self.process(upload))
        clients=[self.app.test_client(),self.app.test_client()]
        for client in clients:self.login(client=client)
        with ThreadPoolExecutor(max_workers=2) as pool:responses=list(pool.map(lambda c:self.confirm(stage,c),clients))
        self.assertEqual([r.status_code for r in responses],[200,200])
        self.assertEqual(sum(bool(r.json.get('idempotent')) for r in responses),1)
        self.assertEqual(self.upload()['id'],stage['id'])
        with self.app.app_context():self.assertEqual(db.session.scalar(select(func.count()).select_from(SourceDocument)),1)
    def test_conflicts_stale_snapshot_and_explicit_correction(self):
        first=self.acknowledge(self.process(self.upload()));self.assertEqual(self.confirm(first).status_code,200)
        different=changed_document(example_document(),{'03/31/2027':'04/30/2027'})
        second=self.process(self.upload(different,'Fictional revised.docx'))
        self.assertGreater(second['validation']['summary']['duplicate_candidates'],0)
        self.assertEqual(self.confirm(second).status_code,422)
        second=self.acknowledge(second)
        # Authorize a specific date correction, rather than silently replacing it.
        plan=copy.deepcopy(second['plan']);plan['tests'][0]['resolution'].update(action='correct',note='Fictional authorized source correction')
        saved=self.client.patch(BASE+'/'+second['id'],json={'revision':second['revision'],'plan':plan},headers=HEAD);self.assertEqual(saved.status_code,200,saved.json);second=saved.json
        with self.app.app_context():
            maker=db.session.scalar(select(Manufacturer));maker.name='Fictional changed concurrently';db.session.commit()
        self.assertEqual(self.confirm(second).status_code,409)
        refreshed=self.client.post(BASE+'/'+second['id']+'/compare',json={'revision':second['revision']},headers=HEAD);self.assertEqual(refreshed.status_code,200,refreshed.json)
        self.assertEqual(self.confirm(refreshed.json).status_code,422)
        refreshed=self.acknowledge(refreshed.json)
        plan=copy.deepcopy(refreshed['plan']);plan['tests'][0]['resolution'].update(action='correct',note='Fictional reauthorized correction after comparison')
        saved=self.client.patch(BASE+'/'+second['id'],json={'revision':refreshed['revision'],'plan':plan},headers=HEAD)
        confirmed=self.confirm(saved.json);self.assertEqual(confirmed.status_code,200,confirmed.json)
        with self.app.app_context():
            test=db.session.scalar(select(TestEvidence).filter(TestEvidence.expiration_raw=='04/30/2027'))
            self.assertIsNotNone(test);self.assertEqual(test.result,'unconfirmed')
            stage=db.session.get(ImportStage,second['id']);self.assertIsNotNone(stage.before_confirmation)
    def test_failed_apply_rolls_back_every_domain_write_and_review_survives(self):
        from api import sfi_imports
        real=sfi_imports.apply_review;stage=self.acknowledge(self.process(self.upload()));before=self.snapshot()
        def failure(*args):real(*args);raise RuntimeError('Fictional injected failure')
        with patch.object(sfi_imports,'apply_review',side_effect=failure):response=self.confirm(stage)
        self.assertEqual(response.status_code,500);self.assertNotIn('injected',response.get_data(as_text=True))
        self.assertEqual(before,self.snapshot());self.assertEqual(self.get(stage)['status'],'review')
        self.assertEqual(self.confirm(stage).status_code,200)
    def test_cancel_discard_and_interrupted_processing_recovery(self):
        stage=self.upload()
        with self.app.app_context():
            row=db.session.get(ImportStage,stage['id']);row.status='processing';row.processing_token='expired';row.processing_started=__import__('model.sfi_manufacturer',fromlist=['now']).now()-timedelta(minutes=5);db.session.commit()
        recovered=self.process(stage);self.assertEqual(recovered['status'],'review')
        cancelled=self.client.post(BASE+'/'+stage['id']+'/cancel',json={'revision':recovered['revision']},headers=HEAD)
        self.assertEqual(cancelled.status_code,200);self.assertEqual(self.confirm(cancelled.json).status_code,409)
        discarded=self.client.delete(BASE+'/'+stage['id'],json={'revision':cancelled.json['revision']},headers=HEAD)
        self.assertEqual(discarded.status_code,200);self.assertFalse(self.get(stage).get('plan'))
        self.assertEqual(list((self.folder/'uploads').glob('*.docx')),[])
        self.assertEqual(self.client.get(BASE+'/'+stage['id']+'/original').status_code,404)
    def test_every_endpoint_requires_staff_and_owner_and_no_store(self):
        stage=self.upload();other=self.app.test_client();self.login('second',other)
        paths=[('', 'GET'),('/history','POST'),('/capabilities','GET'),('/'+stage['id'],'GET'),('/'+stage['id']+'/original','GET'),('/'+stage['id']+'/process','POST'),('/'+stage['id']+'/confirm','POST'),('/'+stage['id']+'/compare','POST'),('/'+stage['id']+'/cancel','POST'),('/'+stage['id'],'PATCH'),('/'+stage['id'],'DELETE')]
        guest=self.app.test_client()
        for path,method in paths:
            r=guest.open(BASE+path,method=method,headers=HEAD,json={} if method not in ('GET','HEAD') else None)
            self.assertEqual(r.status_code,401,(path,r.json));self.assertIn('no-store',r.headers['Cache-Control'])
        for suffix,method in [('/'+stage['id'],'GET'),('/'+stage['id']+'/process','POST'),('/'+stage['id']+'/confirm','POST'),('/'+stage['id']+'/cancel','POST'),('/'+stage['id']+'/original','GET'),('/'+stage['id'],'DELETE')]:
            self.assertEqual(other.open(BASE+suffix,method=method,headers=HEAD,json={} if method!='GET' else None).status_code,404)
        for user in ['ordinary','unlisted']:
            self.login(user,other)
            for path,method in paths:self.assertEqual(other.open(BASE+path,method=method,headers=HEAD,json={} if method!='GET' else None).status_code,403)
        self.assertEqual(self.client.post(BASE+'/history',json={}).status_code,403)
        self.assertEqual(self.client.get(BASE,headers={'Origin':'https://untrusted.example'}).status_code,403)
        self.assertEqual(self.client.get(BASE,environ_base={'REMOTE_ADDR':'192.0.2.1'}).status_code,404)
        self.app.config['IS_PRODUCTION']=True;self.assertEqual(self.client.get(BASE).status_code,404)
        self.assertEqual(public_app('sqlite://').test_client().get(BASE).status_code,404)
    def test_example_download_is_absent_for_every_account_and_configuration(self):
        for uid in ['staff','second','ordinary','unlisted']:
            client=self.app.test_client();self.login(uid,client)
            self.assertEqual(client.get(BASE+'/example.docx').status_code,404)
        self.assertEqual(self.app.test_client().get(BASE+'/example.docx?demo=true').status_code,404)
        self.assertEqual(public_app('sqlite://').test_client().get(BASE+'/example.docx').status_code,404)

    def test_invalid_review_fields_and_cross_manufacturer_coverage_do_not_write(self):
        stage=self.process(self.upload());before=self.snapshot();plan=copy.deepcopy(stage['plan']);plan['manufacturers'][0]['role']='Admin'
        self.assertEqual(self.client.patch(BASE+'/'+stage['id'],json={'revision':stage['revision'],'plan':plan},headers=HEAD).status_code,422)
        self.assertEqual(before,self.snapshot())
        first=copy.deepcopy(stage['plan']);first['manufacturers'][0]['name']='<img src=x onerror=alert(1)>'
        response=self.client.patch(BASE+'/'+stage['id'],json={'revision':stage['revision'],'plan':first},headers=HEAD)
        self.assertEqual(response.status_code,200);self.assertEqual(response.json['plan']['manufacturers'][0]['name'],first['manufacturers'][0]['name'])

    def test_stale_edits_invalid_dates_and_source_references_are_not_committed(self):
        stage=self.process(self.upload());old_revision=stage['revision'];stage=self.acknowledge(stage)
        self.assertEqual(self.client.patch(BASE+'/'+stage['id'],json={'revision':old_revision,'plan':stage['plan']},headers=HEAD).status_code,409)
        before=self.snapshot();plan=copy.deepcopy(stage['plan']);plan['tests'][0].update(current_raw='02/31/2026',accept_unknown=False,source_refs=['999:999'])
        response=self.client.patch(BASE+'/'+stage['id'],json={'revision':stage['revision'],'plan':plan},headers=HEAD)
        self.assertEqual(response.status_code,200);self.assertEqual(self.confirm(response.json).status_code,422)
        self.assertTrue(any('source reference' in item['message'] for item in response.json['validation']['issues']))
        self.assertEqual(before,self.snapshot())

    def test_cross_manufacturer_links_and_canonical_duplicates_are_rejected(self):
        first=self.acknowledge(self.process(self.upload()));self.assertEqual(self.confirm(first).status_code,200)
        different=changed_document(example_document(),{'Fictional Import Workshop':'Fictional Other Workshop','FICT-2026':'OTHER-2026'})
        second=self.acknowledge(self.process(self.upload(different,'Fictional other.docx')))
        plan=copy.deepcopy(second['plan']);existing=second['validation']['catalog']['reports'][0]
        plan['reports'][0]['resolution'].update(action='link',target_id=existing['id'],keep_existing=True)
        saved=self.client.patch(BASE+'/'+second['id'],json={'revision':second['revision'],'plan':plan},headers=HEAD)
        before=self.snapshot();self.assertEqual(self.confirm(saved.json).status_code,422)
        self.assertTrue(any('different or unresolved manufacturer' in item['message'] for item in saved.json['validation']['issues']))
        self.assertEqual(before,self.snapshot())

    def test_unsafe_uploads_do_not_create_stages_or_files(self):
        before=self.snapshot()
        for name,data in [('bad.doc',b'not Word'),('bad.docx',b'PKbroken'),('../bad.docx',example_document()),('bad.pdf',example_document())]:
            response=self.client.post(BASE,data={'file':(io.BytesIO(data),name)},headers=HEAD)
            self.assertIn(response.status_code,(400,422));self.assertIn('no-store',response.headers['Cache-Control'])
        self.assertEqual(self.client.get(BASE).json['items'],[]);self.assertEqual(before,self.snapshot())
        self.assertEqual(list((self.folder/'uploads').iterdir()),[])

    def test_cancellation_fences_an_inflight_parser_and_recovers_saved_upload(self):
        from api import sfi_imports
        stage=self.upload();original=sfi_imports.prepare_document
        def cancelled(*args):
            worker=self.app.test_client();self.login(client=worker)
            current=worker.get(BASE+'/'+stage['id']).json
            self.assertEqual(worker.post(BASE+'/'+stage['id']+'/cancel',json={'revision':current['revision']},headers=HEAD).status_code,200)
            return original(*args)
        before=self.snapshot()
        with patch.object(sfi_imports,'prepare_document',side_effect=cancelled):
            response=self.client.post(BASE+'/'+stage['id']+'/process',headers=HEAD)
        self.assertEqual(response.status_code,409);self.assertEqual(self.get(stage)['status'],'cancelled');self.assertEqual(before,self.snapshot())

if __name__=='__main__':unittest.main()
