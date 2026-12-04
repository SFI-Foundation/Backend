"""All mutations use synthetic data and disposable databases; no live private files."""
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from sqlalchemy import select, func, create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError, IntegrityError
from __init__ import db
import test_manufacturer_access as access_fixtures
BASE=access_fixtures.BASE
HEAD=access_fixtures.HEAD
from scripts.manufacturer_local import create_app
from model.sfi_manufacturer import Manufacturer, ProductModel, TestReport, TestEvidence, ProductTest, SourceRow, SourceDocument, TABLES
from model.sfi_record_management import RecordState, RecordAudit, upgrade
from manufacturer_review import catalog_snapshot, candidates, initial_decisions, validate_review, project
from manufacturer_import import parse_html, digest


class ManagementTests(unittest.TestCase):
    client=access_fixtures.AccessTests.client
    submit=access_fixtures.AccessTests.submit
    listing=access_fixtures.AccessTests.listing
    decision=access_fixtures.AccessTests.decision
    grant=access_fixtures.AccessTests.grant

    def setUp(self):
        access_fixtures.AccessTests.setUp(self)
        self.config['record_management_enabled']=True
        self.app=create_app(self.uri,self.config);self.app.config['TESTING']=True
        self.staff=self.client('staff')
        self.path=BASE+'/records'

    def catalog(self):
        r=self.staff.get(self.path);self.assertEqual(r.status_code,200);return r.json

    def detail(self,kind,key):
        r=self.staff.get(self.path+f'/{kind}/{key}');self.assertEqual(r.status_code,200);return r.json

    def fields(self,kind,row):
        from record_management import FIELDS
        result={k:row.get(k) for k in FIELDS[kind]}
        for k in ('contact_name','email','phone','address','website','outcome_basis'):
            if k in result:result[k]=row.get('details',{}).get(k,'')
        if kind=='reports':result['supersedes_id']=row.get('details',{}).get('supersedes_id')
        if kind=='tests':
            result['review_status']=row.get('details',{}).get('review_status','needs_review')
            for k in ('current_date','expiration_date'):result[k]=row.get(k) or ''
        return result

    def create(self,kind,values):
        return self.staff.post(self.path+'/'+kind,json=dict(values=values,reason='Synthetic staff verification'),headers=HEAD)

    def edit(self,kind,row,changes=None,action=None,client=None):
        values={} if action else {**self.fields(kind,row),**(changes or {})}
        body=dict(values=values,revision=row['revision'],impact=row['impact'],affected_products=[p['id'] for p in row['affected_products']],reason='Synthetic correction with explicit evidence')
        return (client or self.staff).open(self.path+f"/{kind}/{row['key']}"+('/'+action if action else ''),method='POST' if action else 'PATCH',json=body,headers=HEAD)

    def manufacturer(self,name='Synthetic New Manufacturer'):
        return dict(name=name,contact_name='',email='',phone='',address='',website='')

    def test_create_edit_contacts_duplicate_and_forged_fields(self):
        r=self.create('manufacturers',self.manufacturer());self.assertEqual(r.status_code,201)
        row=r.json;self.assertEqual(row['revision'],1)
        r=self.edit('manufacturers',row,{'email':'qa@maker.example','phone':'+1 555 0100','name':'Synthetic Renamed Manufacturer'})
        self.assertEqual(r.status_code,200);self.assertEqual(r.json['details']['email'],'qa@maker.example')
        self.assertEqual(self.create('manufacturers',self.manufacturer('synthetic renamed manufacturer')).status_code,409)
        self.assertEqual(self.edit('manufacturers',r.json,{'email':'bad'}).status_code,422)
        self.assertEqual(self.create('manufacturers',{**self.manufacturer(),'actor_id':9999}).status_code,422)
        history=self.staff.post(self.path+'/history',json={'manufacturer_id':row['id']},headers=HEAD).json
        self.assertEqual([x['action'] for x in history['items']],['update','create'])
        self.assertEqual(history['items'][0]['actor_id'],self.ids['staff']);self.assertIn('T',history['items'][0]['at'])
        self.assertEqual(history['items'][0]['before']['name'],row['name'])

    def test_program_product_materials_classification_and_spec_validation(self):
        catalog=self.catalog();mid=self.makers[0]
        from model.sfi_spec import SfiSpec
        with self.app.app_context():
            db.session.add(SfiSpec(spec_number='99.1',product_name='Synthetic QA program',category='QA'));db.session.commit()
        r=self.create('enrollments',dict(manufacturer_id=mid,specification='invalid',status='unconfirmed'));self.assertEqual(r.status_code,422)
        e=self.create('enrollments',dict(manufacturer_id=mid,specification='99.1',status='unconfirmed'));self.assertEqual(e.status_code,201)
        fields=dict(enrollment_id=e.json['id'],name='Synthetic Added Model',description='Synthetic description',identity_status='confirmed',materials=['Steel'],variations=['Variant A'],classifications=['QA'])
        p=self.create('products',fields);self.assertEqual(p.status_code,201);self.assertEqual(p.json['variations'],['Variant A'])
        self.assertEqual(self.create('products',fields).status_code,409)
        edited=self.edit('products',p.json,dict(description='Synthetic corrected description',materials=['Alloy']));self.assertEqual(edited.status_code,200)
        self.assertEqual(edited.json['materials'],['Alloy'])
        self.assertEqual(self.edit('products',edited.json,dict(enrollment_id=catalog['products'][-1]['enrollment_id'])).status_code,422)

    def test_test_report_dates_outcomes_and_shared_confirmation(self):
        cat=self.catalog();report=self.detail('reports',cat['reports'][0]['id'])
        self.assertEqual(len(report['affected_products']),2)
        response=self.edit('reports',report,dict(laboratory='Synthetic Lab'));self.assertEqual(response.status_code,200)
        body=dict(values=self.fields('reports',response.json),revision=response.json['revision'],impact=response.json['impact'],affected_products=[],reason='Synthetic')
        self.assertEqual(self.staff.patch(self.path+'/reports/'+report['key'],json=body,headers=HEAD).status_code,422)
        evidence=self.detail('tests',cat['tests'][0]['id'])
        self.assertEqual(self.edit('tests',evidence,dict(current_date='2026-02-30')).status_code,422)
        self.assertEqual(self.edit('tests',evidence,dict(current_date='2027-01-01',expiration_date='2026-01-01')).status_code,422)
        self.assertEqual(self.edit('tests',evidence,dict(result='passed')).status_code,422)
        result=self.edit('tests',evidence,dict(current_date='2026-01-01',expiration_date='2027-01-31',review_status='resolved',result='passed',outcome_basis='Synthetic signed report confirmation'))
        self.assertEqual(result.status_code,200);self.assertEqual(result.json['current_date_raw'],evidence['current_date_raw']);self.assertEqual(result.json['result'],'passed')
        viewer,_=self.grant('alice')
        projected=next(t for t in viewer.get(BASE+'/manufacturer-portal').json['tests'] if t['id']==evidence['id'])
        self.assertEqual(projected['current_date_display'],'2026-01-01');self.assertEqual(projected['expiration_display'],'2027-01-31')
        self.assertEqual(projected['result'],'passed');self.assertNotIn('outcome_basis',projected)
        # Tentative parsed years must not be silently promoted by the editing form.
        current=self.detail('tests',evidence['id'])
        unknown=self.edit('tests',current,dict(test_type='',current_date='',expiration_date='',review_status='needs_review',result='unconfirmed',outcome_basis=''))
        self.assertEqual(unknown.status_code,200)
        projected=next(t for t in viewer.get(BASE+'/manufacturer-portal').json['tests'] if t['id']==evidence['id'])
        self.assertEqual(projected['current_date_display'],'');self.assertEqual(projected['current_date_raw'],evidence['current_date_raw'])

    def test_association_correction_removal_history_and_cross_manufacturer_denial(self):
        cat=self.catalog();link=cat['associations'][0];row=self.detail('associations',link['key'])
        removed=self.edit('associations',row,action='archive');self.assertEqual(removed.status_code,200)
        self.assertTrue(removed.json['archived']);self.assertEqual(self.create('associations',self.fields('associations',row)).status_code,409)
        restored=self.edit('associations',removed.json,action='restore');self.assertEqual(restored.status_code,200)
        changed=self.edit('associations',restored.json,dict(state='needs_review',basis='Synthetic corrected uncertain coverage'));self.assertEqual(changed.status_code,200)
        beta=next(p for p in cat['products'] if p['manufacturer_id']==self.makers[1])
        self.assertEqual(self.create('associations',dict(product_id=beta['id'],test_id=link['test_id'],state='source_stated',basis='Synthetic mismatch')).status_code,422)
        history=self.staff.post(self.path+'/history',json={'record_type':'associations','record_key':row['key']},headers=HEAD).json
        self.assertEqual([r['action'] for r in history['items']],['update','restore','disassociate'])
        # A malformed legacy mapping may be removed, but cannot be restored into coverage.
        with self.app.app_context():
            db.session.add(ProductTest(product_id=beta['id'],test_id=link['test_id'],state='needs_review',basis='Synthetic corrupt legacy mapping'));db.session.commit()
        corrupt=self.detail('associations',str(beta['id'])+':'+str(link['test_id']))
        removed=self.edit('associations',corrupt,action='archive');self.assertEqual(removed.status_code,200)
        self.assertEqual(self.edit('associations',removed.json,action='restore').status_code,422)

    def test_archive_restore_parent_restrictions_and_portal(self):
        c,_=self.grant('alice');cat=self.catalog();product=cat['products'][0]
        with self.app.app_context():source_count=db.session.scalar(select(func.count()).select_from(SourceRow))
        p=self.detail('products',product['id']);a=self.edit('products',p,action='archive');self.assertEqual(a.status_code,200)
        portal=c.get(BASE+'/manufacturer-portal');self.assertEqual(portal.status_code,200);self.assertNotIn(product['id'],[r['id'] for r in portal.json['products']])
        self.assertEqual(self.edit('products',a.json,dict(name='Synthetic invalid archived edit')).status_code,409)
        m=self.detail('manufacturers',self.makers[0]);m=self.edit('manufacturers',m,action='archive').json
        self.assertEqual(c.get(BASE+'/manufacturer-portal').status_code,403)
        p=self.detail('products',product['id']);self.assertEqual(self.edit('products',p,action='restore').status_code,409)
        self.assertEqual(self.edit('manufacturers',m,action='restore').status_code,200)
        self.assertEqual(self.edit('products',self.detail('products',product['id']),action='restore').status_code,200)
        with self.app.app_context():self.assertEqual(db.session.scalar(select(func.count()).select_from(SourceRow)),source_count)

    def test_optimistic_conflict_including_import_and_shared_graph_changes(self):
        row=self.detail('products',self.catalog()['products'][0]['id'])
        self.assertEqual(self.edit('products',row,dict(name='Synthetic changed name')).status_code,200)
        self.assertEqual(self.edit('products',row,dict(name='Synthetic stale edit')).status_code,409)
        report=self.detail('reports',self.catalog()['reports'][0]['id'])
        with self.app.app_context():
            test=db.session.scalar(select(TestEvidence));test.description='Synthetic concurrent import';db.session.commit()
        self.assertEqual(self.edit('reports',report,dict(laboratory='Synthetic stale shared report')).status_code,409)

    def test_concurrent_staff_edits_one_audited_winner(self):
        row=self.detail('manufacturers',self.makers[0])
        def run(n):return self.edit('manufacturers',row,dict(phone='Synthetic '+str(n)),client=self.client('reviewer')).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:self.assertEqual(sorted(pool.map(run,[1,2])),[200,409])
        with self.app.app_context():self.assertEqual(db.session.scalar(select(func.count()).select_from(RecordAudit)),1)

    def test_failed_audit_rolls_back_records_metadata_and_materials(self):
        product=self.detail('products',self.catalog()['products'][0]['id'])
        with patch('api.sfi_record_management.audit',side_effect=OperationalError('synthetic',{},Exception())):
            self.assertEqual(self.edit('products',product,dict(name='Synthetic rollback',materials=['Replacement'])).status_code,409)
        self.assertEqual(self.detail('products',product['id']),product)
        with self.app.app_context():self.assertEqual(db.session.scalar(select(func.count()).select_from(RecordAudit)),0)

    def test_staff_guards_every_operation_and_audit_is_not_mutable(self):
        self.grant('alice');cat=self.catalog();p=cat['products'][0]
        for uid in [None,'bob','alice','applicant','unlisted']:
            client=self.client(uid);expected=401 if uid is None else 403
            for method,path,body in [('GET','',None),('GET','/products/'+str(p['id']),None),('POST','/manufacturers',{}),('PATCH','/products/'+str(p['id']),{}),('POST','/products/'+str(p['id'])+'/archive',{}),('POST','/products/'+str(p['id'])+'/restore',{}),('POST','/associations',{}),('POST','/history',{})]:
                self.assertEqual(client.open(self.path+path,method=method,json=body,headers=HEAD).status_code,expected,(uid,path))
        for method in ('PATCH','DELETE','PUT'):
            self.assertEqual(self.staff.open(self.path+'/history',method=method,json={},headers=HEAD).status_code,405)
        self.assertEqual(self.staff.post(self.path+'/history',json={}).status_code,403)
        self.assertEqual(self.staff.post(self.path+'/history',json={},headers={**HEAD,'Origin':'https://attacker.example'}).status_code,403)

    def test_history_filters_search_pagination_and_record_comparisons(self):
        for i in range(27):self.assertEqual(self.create('manufacturers',self.manufacturer('Synthetic QA '+str(i))).status_code,201)
        def history(**b):return self.staff.post(self.path+'/history',json=b,headers=HEAD)
        first=history(record_type='manufacturers',action='create',actor_id=self.ids['staff']);self.assertEqual(first.json['total'],27);self.assertEqual(len(first.json['items']),25)
        self.assertEqual(len(history(offset=25).json['items']),2)
        item=first.json['items'][0];self.assertEqual(item['before'],{});self.assertIn('Synthetic',item['after']['name'])
        self.assertEqual(history(manufacturer_id=item['manufacturer_id'],query=item['after']['name'],start=item['at'][:10],end=item['at'][:10]).json['total'],1)
        self.assertEqual(history(actor_id=self.ids['reviewer']).json['total'],0)
        self.assertEqual(history(start='bad').status_code,400)

    def test_import_alias_conflict_and_original_provenance_preserved(self):
        cat=self.catalog();product=self.detail('products',cat['products'][0]['id'])
        with self.app.app_context():before=[tuple(r) for r in db.session.execute(select(SourceRow.__table__))]
        edited=self.edit('products',product,dict(name='Synthetic confirmed identifier',description='Synthetic corrected description',identity_status='confirmed'));self.assertEqual(edited.status_code,200)
        with self.app.app_context():
            self.assertEqual(before,[tuple(r) for r in db.session.execute(select(SourceRow.__table__))])
            snapshot=catalog_snapshot(db.session)
            raw='<table><tr><td>Product</td><td>Report</td><td>Current</td><td>Expiration</td><td>Spec</td></tr><tr><td>Spin Test:<br>Synthetic Alpha model 1</td><td>QA-Alpha-001</td><td>01/01/2026</td><td>01/31/2027</td><td>Class QA</td></tr></table>'
            plan,rows=project(parse_html(raw),'Synthetic Alpha SFI 1.1 Test Reports on File.doc',digest('later-import'))
            plan=initial_decisions(plan,snapshot)
            found,_=candidates(plan,snapshot)
            self.assertTrue(any(p['id']==product['id'] for options in found['products'].values() for p in options))
            validation=validate_review(plan,snapshot,rows)
            self.assertTrue(validation['issues'])
            event=db.session.scalar(select(RecordAudit));self.assertTrue(event.source_refs);self.assertEqual(event.before['description'],product['description'])

    def test_superseding_reports_validate_ownership_and_cycles(self):
        cat=self.catalog();r=self.detail('reports',cat['reports'][0]['id'])
        new=self.create('reports',dict(manufacturer_id=self.makers[0],number='QA-SUPERSEDE',laboratory='',supersedes_id=r['id']));self.assertEqual(new.status_code,201)
        r=self.detail('reports',r['id']);self.assertEqual(self.edit('reports',r,dict(supersedes_id=new.json['id'])).status_code,422)
        foreign=next(x for x in cat['reports'] if x['manufacturer_id']==self.makers[1])
        self.assertEqual(self.edit('reports',r,dict(supersedes_id=foreign['id'])).status_code,422)

    def test_migration_repeat_restart_and_existing_table_preservation(self):
        row=self.create('manufacturers',self.manufacturer()).json
        with self.app.app_context():
            before=catalog_snapshot(db.session);upgrade(db.engine);upgrade(db.engine);self.assertEqual(before,catalog_snapshot(db.session))
        other=create_app(self.uri,self.config);client=other.test_client();client.post('/api/authenticate',json={'uid':'staff','password':'Isolated-only-test-password-2026'})
        self.assertEqual(client.get(self.path+'/manufacturers/'+row['key']).json['revision'],1)
        self.assertEqual(client.post(self.path+'/history',json={},headers=HEAD).json['total'],1)

    def test_nonstaff_lifecycle_states_never_grant_administrative_access(self):
        c=self.client('bob');self.assertEqual(self.submit(c).status_code,200)
        def denied():
            for method,path in [('GET',''),('POST','/history'),('POST','/manufacturers'),('PATCH','/products/1'),('POST','/products/1/archive'),('POST','/products/1/restore'),('POST','/associations')]:
                self.assertEqual(c.open(self.path+path,method=method,json={} if method!='GET' else None,headers=HEAD).status_code,403)
        denied();row=next(r for r in self.listing()['items'] if r['user']['uid']=='bob')
        rejected=self.decision(row,action='reject');self.assertEqual(rejected.status_code,200);denied()
        self.assertEqual(self.submit(c,revision=rejected.json['revision']).status_code,200)
        row=next(r for r in self.listing()['items'] if r['user']['uid']=='bob')
        approved=self.decision(row);self.assertEqual(approved.status_code,200);denied()
        self.assertEqual(self.decision(approved.json,action='revoke').status_code,200);denied()

    def test_legacy_batch_import_refuses_managed_database_without_writes(self):
        from scripts.import_manufacturer_records import run
        from types import SimpleNamespace
        from pathlib import Path
        args=SimpleNamespace(sources=Path(self.temp.name),database=Path(self.uri.removeprefix('sqlite:///')),report=Path(self.temp.name)/'private-report.json')
        before=self.catalog()
        with self.assertRaisesRegex(ValueError,'authorized staff import-review'):run(args)
        self.assertEqual(self.catalog(),before)


@unittest.skipUnless(os.environ.get('SFI_QA_ADMIN_MYSQL_URI'),'Set disposable SFI_QA_ADMIN_MYSQL_URI for Phase 2D migration verification')
class ManagementMySQLTests(unittest.TestCase):
    def test_repeat_additive_unicode_fk_revision_audit_and_rollback(self):
        engine=create_engine(os.environ['SFI_QA_ADMIN_MYSQL_URI']);self.addCleanup(engine.dispose)
        self.assertIn(engine.url.host,('localhost','127.0.0.1'));self.assertTrue(engine.url.database.startswith('sfi_phase1_qa_admin'))
        with engine.begin() as c:
            for t in ['sfi_record_audit','sfi_record_states','sfi_import_stages','sfi_manufacturers','users']:c.execute(text('DROP TABLE IF EXISTS '+t))
            c.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
            c.execute(text('CREATE TABLE sfi_manufacturers (id INTEGER PRIMARY KEY)'))
            c.execute(text('CREATE TABLE sfi_import_stages (id VARCHAR(36) PRIMARY KEY)'))
            c.execute(text('INSERT INTO users VALUES (1)'));c.execute(text('INSERT INTO sfi_manufacturers VALUES (1)'))
        upgrade(engine);upgrade(engine)
        with Session(engine) as s:
            s.add(RecordState(record_type='manufacturers',record_key='1',manufacturer_id=1,revision=1,archived=False,details={'contact_name':'Verificación Ñ'}))
            s.add(RecordAudit(manufacturer_id=1,record_type='manufacturers',record_key='1',actor_id=1,revision=1,action='update',before={},after={'name':'Verificación Ñ'},reason='Synthetic QA',source_refs=[]));s.commit()
        with Session(engine) as s:
            self.assertEqual(s.get(RecordState,('manufacturers','1')).details['contact_name'],'Verificación Ñ')
            s.get(RecordState,('manufacturers','1')).revision=2
            s.add(RecordAudit(manufacturer_id=999,record_type='manufacturers',record_key='1',actor_id=1,revision=2,action='update',before={},after={},reason='Synthetic rollback',source_refs=[]))
            with self.assertRaises(IntegrityError):s.commit()
            s.rollback();self.assertEqual(s.get(RecordState,('manufacturers','1')).revision,1)
            self.assertEqual(s.scalar(select(func.count()).select_from(RecordAudit)),1)
