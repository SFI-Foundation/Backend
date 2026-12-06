"""Disposable accounts/databases only; never operate on the private preview database."""
import copy
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from sqlalchemy import select, func, create_engine, text, inspect
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from __init__ import db
from scripts.manufacturer_local import create_app
from scripts.phase1_local import create_app as public_app
from model.user import User
from model.sfi_manufacturer import (Manufacturer, ProductModel, TestReport, TestEvidence, ProductTest, TABLES)
from model.sfi_manufacturer_access import ManufacturerAccess, ManufacturerAccessEvent, upgrade
from model.sfi_onboarding import SfiOnboarding
from manufacturer_import import import_document, parse_html, digest

BASE = '/api/sfi/private'
HEAD = {'Origin': 'http://localhost:4500', 'X-Requested-With': 'XMLHttpRequest'}
PASSWORD = 'Isolated-only-test-password-2026'


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='sfi-access-test-')
        self.addCleanup(self.temp.cleanup)
        self.uri = 'sqlite:///' + str(Path(self.temp.name) / 'records.db')
        self.config = dict(enabled=True, accounts_enabled=True, imports_enabled=True,
            import_directory=str(Path(self.temp.name) / 'imports'),
            secret_key='synthetic-access-signing-key-at-least-32-characters', staff_uids=['staff', 'reviewer'])
        self.app = create_app(self.uri, self.config)
        self.app.config['TESTING'] = True
        with self.app.app_context():
            db.create_all()
            for uid, role in [('staff','Admin'),('reviewer','Admin'),('unlisted','Admin'),
                              ('alice','User'),('bob','User'),('carol','User'),('applicant','Manufacturer')]:
                db.session.add(User(name='Synthetic '+uid, uid=uid, password=PASSWORD, role=role))
            db.session.flush()
            self.ids = {u.uid: u.id for u in db.session.scalars(select(User))}
            db.session.add(SfiOnboarding(user_id=self.ids['applicant'], answers={'involvement':['manufacturer','sfi_staff']}))
            header='<tr><td>Product</td><td>Report</td><td>Current</td><td>Expiration</td><td>Spec</td></tr>'
            for key in ['Alpha','Beta']:
                rows=''.join(f'<tr><td>Spin Test:<br>Synthetic {key} model {i}</td><td>QA-{key}-001</td><td>01/01/2026</td><td>01/31/2027</td><td>Class QA</td></tr>' for i in [1,2])
                import_document(db.session, f'Synthetic {key} SFI 1.1 Test Reports on File.doc', digest(key), parse_html('<table>'+header+rows+'</table>'))
            db.session.commit()
            self.makers = [m.id for m in db.session.scalars(select(Manufacturer).order_by(Manufacturer.id))]
        self.staff = self.client('staff')

    def client(self, uid=None):
        c = self.app.test_client()
        if uid:
            self.assertEqual(c.post('/api/authenticate', json={'uid':uid,'password':PASSWORD}).status_code, 200)
        return c

    def submit(self, client, revision=0, **changes):
        body=dict(company_name='Synthetic Applicant Company', business_email='staff@company.example',
            position='Compliance manager', verification='Isolated verification only', revision=revision)
        body.update(changes)
        return client.post(BASE+'/manufacturer-access', json=body, headers=HEAD)

    def listing(self, status=''):
        r=self.staff.post(BASE+'/manufacturer-accounts/search', json=dict(query='',status=status,offset=0),headers=HEAD)
        self.assertEqual(r.status_code,200)
        return r.json

    def decision(self, row, action='approve', maker=None, client=None, **changes):
        body=dict(revision=row['revision'],action=action,manufacturer_id=self.makers[0] if action=='approve' and maker is None else maker,reason='Synthetic staff verification')
        body.update(changes)
        return (client or self.staff).post(BASE+f"/manufacturer-accounts/{row['id']}/decision",json=body,headers=HEAD)

    def grant(self, uid, maker=0):
        c=self.client(uid);self.assertEqual(self.submit(c).status_code,200)
        row=next(r for r in self.listing()['items'] if r['user']['uid']==uid)
        response=self.decision(row,maker=self.makers[maker]);self.assertEqual(response.status_code,200)
        return c,response.json

    def test_public_default_production_and_local_gates(self):
        for path in ['/manufacturer-access','/manufacturer-accounts/organizations','/manufacturer-portal','/manufacturer-portal/products/1']:
            self.assertEqual(self.client().get(BASE+path).status_code,401)
            self.assertEqual(public_app('sqlite://').test_client().get(BASE+path).status_code,404)
        for key,value in [('IS_PRODUCTION',True),('SFI_MANUFACTURER_ACCOUNTS',False)]:
            old=self.app.config.get(key);self.app.config[key]=value
            self.assertEqual(self.client('alice').get(BASE+'/manufacturer-access').status_code,404)
            self.app.config[key]=old
        self.assertEqual(self.staff.get(BASE+'/manufacturer-access',environ_base={'REMOTE_ADDR':'192.0.2.1'}).status_code,404)
        self.assertEqual(self.staff.get(BASE+'/manufacturer-access',headers={'Origin':'https://attacker.example'}).status_code,403)

    def test_pending_claim_never_grants_directory_roles_or_records(self):
        c=self.client('applicant');r=self.submit(c);self.assertEqual(r.status_code,200)
        self.assertEqual(r.json['access']['status'],'pending')
        self.assertNotIn('manufacturer_id',r.json['access'])
        for path in ['/manufacturer-accounts/organizations','/manufacturer-accounts/1','/manufacturer-portal','/manufacturers','/imports/capabilities']:
            self.assertEqual(c.get(BASE+path).status_code,403)
        profile=c.get('/api/sfi/profile').json
        self.assertFalse(profile['manufacturer_access']['staff']);self.assertFalse(profile['manufacturer_access']['can_view'])
        self.assertFalse(profile['can_manage_roles'])

    def test_input_identity_and_privilege_tampering_is_rejected(self):
        c=self.client('alice')
        for field,value in [('manufacturer_id',self.makers[0]),('user_id',self.ids['bob']),('role','Admin'),('status','approved'),('approved_by',self.ids['staff'])]:
            self.assertEqual(self.submit(c,**{field:value}).status_code,400)
        for field,value in [('business_email','bad'),('position',''),('company_name',''),('verification','x'*2001),('revision',True)]:
            self.assertEqual(self.submit(c,**{field:value}).status_code,400)
        with self.app.app_context():self.assertEqual(db.session.scalar(select(func.count()).select_from(ManufacturerAccess)),0)

    def test_staff_requires_admin_and_allowlist(self):
        for uid in ['alice','applicant','unlisted']:
            c=self.client(uid)
            self.assertEqual(c.post(BASE+'/manufacturer-accounts/search',json={},headers=HEAD).status_code,403)
            self.assertEqual(c.post(BASE+'/manufacturer-accounts/1/decision',json={},headers=HEAD).status_code,403)

    def test_staff_approval_and_multiple_accounts_share_one_organization(self):
        a,row=self.grant('alice');b,_=self.grant('bob')
        for c in [a,b]:
            r=c.get(BASE+'/manufacturer-portal');self.assertEqual(r.status_code,200)
            self.assertEqual(r.json['company']['id'],self.makers[0]);self.assertEqual(len(r.json['products']),2)
            self.assertEqual(r.json['overview']['reports'],1);self.assertTrue(all(t['shared'] for t in r.json['tests']))
            self.assertIn('no-store',r.headers['Cache-Control'])
        self.assertEqual(row['approved_by'],self.ids['staff']);self.assertTrue(row['approved_at'])
        self.assertEqual([e['action'] for e in row['history']],['requested','approve'])

    def test_tenant_scope_direct_ids_search_aggregates_and_sources(self):
        a,_=self.grant('alice');b,_=self.grant('carol',1)
        alpha=a.get(BASE+'/manufacturer-portal').json;beta=b.get(BASE+'/manufacturer-portal').json
        self.assertNotIn('Beta',json.dumps(alpha));self.assertNotIn('Alpha',json.dumps(beta))
        for group in ['products','reports']:
            for item in beta[group]:
                self.assertEqual(a.get(BASE+f"/manufacturer-portal/{group}/{item['id']}").status_code,404)
        self.assertEqual(a.get(BASE+f'/manufacturer-portal/manufacturers/{self.makers[1]}').status_code,404)
        self.assertEqual(a.get(BASE+'/manufacturer-portal?manufacturer_id='+str(self.makers[1])).status_code,400)
        result=a.post(BASE+'/manufacturer-portal/search',json={'query':'Beta'},headers=HEAD)
        self.assertEqual(result.status_code,200);self.assertEqual(result.json['products'],[]);self.assertNotIn('Beta',json.dumps(result.json))
        self.assertEqual(a.post(BASE+'/manufacturer-portal/search',json={'query':'','manufacturer_id':self.makers[1]},headers=HEAD).status_code,400)
        def keys(value):
            if isinstance(value,dict):return set(value)|set().union(*(keys(v) for v in value.values()))
            if isinstance(value,list):return set().union(*(keys(v) for v in value))
            return set()
        self.assertFalse(keys(alpha)&{'sources','source_rows','source_refs','extraction','review','basis','identity','verification','staff','imported_at'})

    def test_corrupt_cross_organization_association_is_excluded(self):
        a,_=self.grant('alice');b,_=self.grant('carol',1)
        alpha=a.get(BASE+'/manufacturer-portal').json;beta=b.get(BASE+'/manufacturer-portal').json
        with self.app.app_context():
            db.session.add(ProductTest(product_id=alpha['products'][0]['id'],test_id=beta['tests'][0]['id'],state='source_stated',basis='Synthetic corruption'))
            db.session.commit()
        result=a.get(BASE+'/manufacturer-portal').json
        self.assertNotIn(beta['tests'][0]['id'],result['products'][0]['test_ids'])
        self.assertNotIn('Beta',json.dumps(result))

    # Keep session signing deterministic when the WSL host synchronizes its clock.
    # This test verifies current access revocation, not cookie age.
    @patch('itsdangerous.timed.TimestampSigner.get_timestamp', new=lambda self: 1_800_000_000)
    def test_revocation_enforced_during_existing_jwt_and_flask_sessions(self):
        c,row=self.grant('alice')
        session_client=self.app.test_client()
        with session_client.session_transaction() as s:s['_user_id']=str(self.ids['alice']);s['_fresh']=True
        self.assertEqual(session_client.get(BASE+'/manufacturer-portal').status_code,200)
        r=self.decision(row,action='revoke');self.assertEqual(r.status_code,200)
        for client in [c,session_client]:
            for path in ['/manufacturer-portal','/manufacturer-portal/products/1','/manufacturer-portal/reports/1','/manufacturer-portal/expirations']:
                self.assertEqual(client.get(BASE+path).status_code,403)
            self.assertFalse(client.get('/api/sfi/profile').json['manufacturer_access']['can_view'])
        own=c.get(BASE+'/manufacturer-access').json['access'];self.assertEqual(own['status'],'revoked');self.assertNotIn('manufacturer_id',own)

    def test_rejection_resubmit_revisions_and_audited_history(self):
        c=self.client('alice');self.submit(c);row=self.listing()['items'][0]
        rejected=self.decision(row,action='reject');self.assertEqual(rejected.status_code,200)
        self.assertEqual(self.submit(c,revision=0).status_code,409)
        self.assertEqual(self.submit(c,revision=rejected.json['revision']).status_code,200)
        row=self.listing()['items'][0];self.assertEqual(row['status'],'pending')
        approved=self.decision(row);self.assertEqual(approved.status_code,200)
        self.assertEqual([e['action'] for e in approved.json['history']],['requested','reject','resubmitted','approve'])
        self.assertEqual(self.submit(c,revision=approved.json['revision']).status_code,409)

    def test_csrf_stale_decisions_self_review_and_bad_organization(self):
        c=self.client('alice');self.submit(c);row=self.listing()['items'][0]
        self.assertEqual(self.decision(row,maker=99999).status_code,400)
        self.assertEqual(self.decision(row,revision=0).status_code,409)
        self.assertEqual(c.post(BASE+'/manufacturer-access',json={}).status_code,403)
        self.assertEqual(c.post(BASE+'/manufacturer-access',json={},headers={**HEAD,'Origin':'https://attacker.example'}).status_code,403)
        self.submit(self.staff);staff_row=next(r for r in self.listing()['items'] if r['user']['uid']=='staff')
        self.assertEqual(self.decision(staff_row).status_code,403)
        self.assertEqual(self.decision(staff_row,client=self.client('reviewer')).status_code,200)

    def test_search_filters_empty_results_and_no_directory_in_own_status(self):
        self.assertEqual(self.listing()['unfiltered_total'],0)
        c=self.client('alice');self.submit(c)
        for state,total in [('pending',1),('approved',0),('rejected',0),('revoked',0)]:
            result=self.listing(state);self.assertEqual(result['total'],total);self.assertEqual(result['unfiltered_total'],1)
        empty=self.staff.post(BASE+'/manufacturer-accounts/search',json={'query':'absent'},headers=HEAD).json
        self.assertEqual(empty['total'],0);self.assertEqual(empty['unfiltered_total'],1)
        self.assertNotIn('Synthetic Alpha',json.dumps(c.get(BASE+'/manufacturer-access').json))

    def test_readonly_portal_and_staff_imports_reject_manufacturer_users(self):
        c,_=self.grant('alice')
        for path in ['/manufacturer-portal','/manufacturer-portal/products/1','/manufacturer-portal/reports/1']:
            for method in ['POST','PUT','PATCH','DELETE']:
                self.assertEqual(c.open(BASE+path,method=method,json={},headers=HEAD).status_code,405)
        for path,method in [('/imports','GET'),('/imports/history','POST'),('/imports/capabilities','GET'),('/manufacturers','GET'),('/manufacturer-accounts/organizations','GET')]:
            self.assertEqual(c.open(BASE+path,method=method,json={} if method=='POST' else None,headers=HEAD).status_code,403)
        self.assertEqual(self.staff.get(BASE+'/imports/capabilities').status_code,200)
        self.assertEqual(self.staff.get(BASE+'/manufacturers').status_code,200)

    def test_additive_repeat_migration_and_persistence_after_restart(self):
        c,row=self.grant('alice')
        with self.app.app_context():
            before={t.__tablename__:[tuple(r) for r in db.session.execute(select(t.__table__))] for t in TABLES}
            upgrade(db.engine);upgrade(db.engine)
            self.assertEqual(before,{t.__tablename__:[tuple(r) for r in db.session.execute(select(t.__table__))] for t in TABLES})
        other=create_app(self.uri,self.config);client=other.test_client()
        self.assertEqual(client.post('/api/authenticate',json={'uid':'alice','password':PASSWORD}).status_code,200)
        self.assertEqual(client.get(BASE+'/manufacturer-portal').status_code,200)
        self.assertEqual(client.get(BASE+'/manufacturer-access').json['access']['status'],'approved')

    def test_unique_user_fk_and_status_constraints(self):
        c=self.client('alice');self.submit(c)
        with self.app.app_context():
            row=db.session.scalar(select(ManufacturerAccess));row.status='approved'
            with self.assertRaises(IntegrityError):db.session.commit()
            db.session.rollback()
            row=db.session.scalar(select(ManufacturerAccess));row.user_id=999999
            with self.assertRaises(IntegrityError):db.session.commit()
            db.session.rollback()

    def test_failed_audit_write_rolls_back_approval(self):
        c=self.client('alice');self.submit(c);row=self.listing()['items'][0]
        from sqlalchemy.exc import OperationalError
        with patch('api.sfi_manufacturer_access.record',side_effect=OperationalError('synthetic',{},Exception())):
            self.assertEqual(self.decision(row).status_code,409)
        self.assertEqual(c.get(BASE+'/manufacturer-access').json['access']['status'],'pending')
        self.assertEqual(c.get(BASE+'/manufacturer-portal').status_code,403)

    def test_concurrent_staff_decisions_have_one_audited_winner(self):
        c=self.client('alice');self.submit(c);row=self.listing()['items'][0]
        def decide(action):
            return self.decision(row,action=action,client=self.client('reviewer')).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes=list(pool.map(decide,['approve','reject']))
        self.assertEqual(sorted(codes),[200,409])
        detail=self.staff.get(BASE+f"/manufacturer-accounts/{row['id']}").json
        self.assertEqual(len(detail['history']),2)

    def test_registration_reuses_real_auth_without_privilege_fields(self):
        c=self.client()
        body={'name':'Synthetic Registrant','uid':'new-registrant','password':PASSWORD}
        self.assertEqual(c.post('/api/user',json={**body,'role':'Admin'}).status_code,400)
        self.assertEqual(c.post('/api/user',json=body).status_code,200)
        self.assertEqual(c.post('/api/authenticate',json={'uid':body['uid'],'password':PASSWORD}).status_code,200)
        self.assertFalse(c.get('/api/sfi/profile').json['can_manage_roles'])
        self.assertEqual(c.get('/api/user').status_code,405)


@unittest.skipUnless(os.environ.get('SFI_QA_ACCESS_MYSQL_URI'), 'Set a disposable SFI_QA_ACCESS_MYSQL_URI for access migration checks')
class AccessMySQLTests(unittest.TestCase):
    def test_repeat_additive_constraints_audit_and_unicode(self):
        engine=create_engine(os.environ['SFI_QA_ACCESS_MYSQL_URI'])
        self.addCleanup(engine.dispose)
        if engine.url.host not in ('localhost','127.0.0.1') or not engine.url.database.startswith('sfi_phase1_qa_access'):
            raise ValueError('A dedicated localhost access QA schema is required')
        with engine.begin() as c:
            for name in ['sfi_manufacturer_access_events','sfi_manufacturer_access','sfi_manufacturers','users']:
                c.execute(text('DROP TABLE IF EXISTS '+name))
            c.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY, sentinel VARCHAR(100))'))
            c.execute(text('CREATE TABLE sfi_manufacturers (id INTEGER PRIMARY KEY, sentinel VARCHAR(100))'))
            c.execute(text("INSERT INTO users VALUES (1,'Synthetic preserved'),(2,'Synthetic staff')"))
            c.execute(text("INSERT INTO sfi_manufacturers VALUES (1,'Synthetic preserved')"))
        upgrade(engine);upgrade(engine)
        with Session(engine) as session:
            row=ManufacturerAccess(user_id=1,status='pending',company_name='Synthetic café 安全',business_email='qa@company.example',position='QA',verification='')
            session.add(row);session.commit()
            self.assertEqual(session.get(ManufacturerAccess,row.id).company_name,'Synthetic café 安全')
            row.status='approved'
            with self.assertRaises((IntegrityError, OperationalError)) as failure:session.commit()
            self.assertEqual(failure.exception.orig.args[0],3819)
            session.rollback()
            self.assertEqual(session.execute(text('SELECT sentinel FROM users WHERE id=1')).scalar(),'Synthetic preserved')
            from model.sfi_manufacturer import now
            row=session.get(ManufacturerAccess,row.id)
            row.status='approved';row.manufacturer_id=1;row.approved_by=row.reviewed_by=2
            row.approved_at=row.reviewed_at=now();row.revision+=1
            session.add(ManufacturerAccessEvent(access_id=row.id,actor_id=2,action='approve',revision=row.revision,before={'status':'pending'},after={'status':'approved'},reason='Synthetic verification'))
            session.commit();identifier=row.id
            duplicate=ManufacturerAccess(user_id=1,status='pending',company_name='Synthetic duplicate',business_email='qa@company.example',position='QA',verification='')
            session.add(duplicate)
            with self.assertRaises(IntegrityError):session.commit()
            session.rollback()
        with Session(engine) as session:
            row=session.get(ManufacturerAccess,identifier);self.assertEqual(row.status,'approved')
            self.assertEqual(session.scalar(select(func.count()).select_from(ManufacturerAccessEvent)),1)
            row.manufacturer_id=9999
            with self.assertRaises(IntegrityError):session.commit()
            session.rollback()
            row=session.get(ManufacturerAccess,identifier);row.status='revoked';row.reviewed_at=now();row.revision+=1
            session.commit()
        with Session(engine) as session:self.assertEqual(session.get(ManufacturerAccess,identifier).status,'revoked')
