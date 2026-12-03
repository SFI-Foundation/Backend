"""Only fictional data: covers the three legacy layouts and confidentiality gates."""
import json
from datetime import date
from pathlib import Path
import tempfile
import unittest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from __init__ import db
from scripts.phase1_local import create_app as public_app
from scripts.manufacturer_local import create_app
from api.sfi_manufacturers import status, reminder_dates, dashboard, manufacturer_api
from manufacturer_import import parse_html, import_document, digest, reconcile, private_path, date_value, resolve_merged_rows
from model.sfi_manufacturer import *
from model.sfi_spec import SfiSpec
from model.user import User
from model.persona import Persona, UserPersona
from model.sfi_onboarding import SfiOnboarding

HEADER='<tr><td>Product</td><td>Lab Report #</td><td>Current Test Date</td><td>Expiration</td><td>Spec</td></tr>'
def row(description, report='FICT-101', current='01/31/2026', expiration='03/31/2027', classification='Fictional class'):
    return f'<tr><td>{description}</td><td>{report}</td><td>{current}</td><td>{expiration}</td><td>{classification}</td></tr>'
def source(rows):
    return parse_html('<html><p>Fictional source</p><table>'+HEADER+rows+'</table></html>')


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        SfiSpec.__table__.create(self.engine)
        upgrade(self.engine)
    def tearDown(self):
        self.engine.dispose()
    def test_single_multiple_grouped_reconcile_idempotency_shared_and_ambiguous(self):
        layouts=[source(row('Spin Test:<br>Fictional flywheel A<br>Steel')),
            source(row('Spin Test:<br>Fictional flywheel B')+row('Burst Test:<br>Fictional flywheel C')),
            source('<tr><td colspan="5">Class one</td></tr>'+row('TPP = 9<br>Fictional suit A<br>Example fabric')+
                '<tr><td colspan="5">Class two</td></tr>'+row('TPP = 22<br>Fictional suit B<br>Example fabric',report='FICT-202')+
                '<tr><td colspan="5">Flammability</td></tr>'+row('Flammability:<br>Example fabric',report='FICT-303',current='',expiration='uncertain'))]
        with Session(self.engine) as session, session.begin():
            results=[import_document(session,f'Fictional Maker {i} SFI 1.1 Test Reports on File.doc',digest(i),layout) for i,layout in enumerate(layouts)]
            before={c.__name__:session.scalar(select(func.count()).select_from(c)) for c in TABLES}
            for i,layout in enumerate(layouts):
                self.assertTrue(import_document(session,f'Fictional Maker {i} SFI 1.1 Test Reports on File.doc',digest(i),layout)['skipped'])
            self.assertEqual(before,{c.__name__:session.scalar(select(func.count()).select_from(c)) for c in TABLES})
            self.assertEqual(before['Manufacturer'],3);self.assertEqual(before['ProductModel'],5)
            audit=reconcile(session,[r['source_id'] for r in results])
            self.assertTrue(all(r.get('matches_source',True) for d in audit for r in d['rows']))
            report=session.scalar(select(TestReport).filter_by(number='FICT-101',manufacturer_id=2))
            test_ids=session.scalars(select(TestEvidence.id).filter_by(report_id=report.id)).all()
            self.assertEqual(session.scalar(select(func.count()).select_from(ProductTest).filter(ProductTest.test_id.in_(test_ids))),2)
            self.assertEqual(session.scalar(select(func.count()).select_from(ProductTest).filter_by(state='needs_review')),2)
            bad=session.scalar(select(TestEvidence).filter_by(expiration_raw='uncertain'))
            self.assertIsNone(bad.expiration_date);self.assertEqual(bad.date_state,'needs_review')
    def test_atomic_batch_rollback(self):
        with self.assertRaises(ValueError):
            with Session(self.engine) as session, session.begin():
                import_document(session,'Fictional SFI 1.1 Test Reports on File.doc',digest('first'),source(row('Model:<br>Fictional product')))
                import_document(session,'invalid.doc',digest('second'),source(row('Other fictional product')))
        with Session(self.engine) as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Manufacturer)),0)
    def test_merged_empty_and_multiline_cells_preserved(self):
        result=parse_html('<table><tr><td rowspan="2">Line one<br>Line two</td><td></td></tr><tr><td>Other</td></tr></table>')
        cell=result['tables'][0][0][0]
        self.assertEqual(cell,{'text':'Line one\nLine two','rowspan':2,'colspan':1})
        self.assertEqual(result['tables'][0][0][1]['text'],'')
    def test_explicit_vertical_merge_reuses_report_without_filling_blanks(self):
        data = parse_html('<table>'+HEADER+
            '<tr><td>Spin Test:<br>Fictional product A</td><td rowspan="2">FICT-SHARED</td><td>01/01/2026</td><td>01/01/2027</td><td>Class A</td></tr>'+
            '<tr><td>Spin Test:<br>Fictional product B</td><td>01/01/2026</td><td>02/01/2027</td><td>Class B</td></tr></table>')
        resolved=resolve_merged_rows(data['tables'][0])
        self.assertEqual(resolved[2][1]['text'],'FICT-SHARED')
        self.assertEqual(resolved[2][1]['inherited_from'],[1,1])
        with Session(self.engine) as session, session.begin():
            imported=import_document(session,'Fictional SFI 1.1 Test Reports on File.doc',digest('merged'),data)
            self.assertEqual(session.scalar(select(func.count()).select_from(TestReport)),1)
            self.assertEqual(session.scalar(select(func.count()).select_from(ProductTest)),2)
            self.assertTrue(all(r.get('matches_source',True) for r in reconcile(session,[imported['source_id']])[0]['rows']))
    def test_private_path_refuses_worktree(self):
        with self.assertRaises(ValueError):private_path(Path(__file__).resolve().parent/'private.db')
    def test_dates_and_reminders(self):
        self.assertEqual([v['date'] for v in reminder_dates(date(2027,3,31))],['2027-01-31','2027-03-17','2027-03-31'])
        self.assertEqual(reminder_dates(date(2027,4,30))[0]['date'],'2027-02-28')
        self.assertEqual(reminder_dates(date(2028,4,30))[0]['date'],'2028-02-29')
        self.assertEqual(status(date(2027,1,1),date(2027,1,2)),'Elapsed')
        self.assertEqual(status(date(2027,1,1),date(2027,1,1)),'Expires today')
        self.assertEqual(status(None),'Unknown date')
        self.assertEqual(date_value('01/31/27')[1],'two_digit_year_unconfirmed')


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.app=create_app('sqlite://',{'enabled':True,'secret_key':'fictional-test-signing-secret-at-least-32-characters','staff_uids':['staff','ordinary','manufacturer']})
        self.app.config['TESTING']=True
        self.client=self.app.test_client()
        with self.app.app_context():
            db.create_all()
            for uid,role in [('staff','Admin'),('ordinary','User'),('manufacturer','Manufacturer'),('other-admin','Admin')]:
                db.session.add(User(name='Fictional '+uid,uid=uid,password='Fictional-test-password-2026',role=role))
            db.session.flush()
            ordinary=db.session.scalar(select(User).filter_by(_uid='ordinary'))
            db.session.add(SfiOnboarding(user_id=ordinary.id,answers={'involvement':['manufacturer','sfi_staff']}))
            db.session.commit()
    def login(self,uid):
        self.assertEqual(self.client.post('/api/authenticate',json={'uid':uid,'password':'Fictional-test-password-2026'}).status_code,200)
    def test_access_all_roles_and_no_store(self):
        path='/api/sfi/private/manufacturers'
        self.assertEqual(self.client.get(path).status_code,401)
        for uid in ('ordinary','manufacturer','other-admin'):
            self.login(uid);self.assertEqual(self.client.get(path).status_code,403)
        self.login('staff');response=self.client.get(path)
        self.assertEqual(response.status_code,200);self.assertIn('no-store',response.headers['Cache-Control'])
        self.assertEqual(self.client.get(path,headers={'Origin':'https://untrusted.example'}).status_code,403)
        self.assertEqual(self.client.get(path,environ_base={'REMOTE_ADDR':'192.0.2.1'}).status_code,404)
        self.app.config['IS_PRODUCTION']=True;self.assertEqual(self.client.get(path).status_code,404)
        self.app.config['IS_PRODUCTION']=False;self.app.config['SFI_PRIVATE_MANUFACTURERS']=False
        self.assertEqual(self.client.get(path).status_code,404)
    def test_actual_current_date_and_empty_state_ignore_simulation_parameters(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        before=datetime.now(ZoneInfo('America/Los_Angeles')).date().isoformat()
        self.login('staff')
        response=self.client.get('/api/sfi/private/manufacturers?as_of=1900-01-01&today=1900-01-01&demo=true')
        after=datetime.now(ZoneInfo('America/Los_Angeles')).date().isoformat()
        self.assertEqual(response.status_code,200);self.assertIn(response.json['as_of'],{before,after})
        self.assertEqual(response.json['manufacturers'],[]);self.assertEqual(response.json['products'],[]);self.assertEqual(response.json['tests'],[])
        self.assertEqual(response.json['overview']['models'],0);self.assertEqual(response.json['overview']['reports'],0)
        for path in ['/api/sfi/private/manufacturers/send','/api/sfi/private/manufacturers/reminders/send']:
            self.assertEqual(self.client.post(path).status_code,404)

    def test_public_default_app_has_no_private_routes(self):
        app=public_app('sqlite://')
        self.assertEqual(app.test_client().get('/api/sfi/private/manufacturers').status_code,404)
        self.assertFalse(any('private/manufacturers' in str(r) for r in app.url_map.iter_rules()))
    def test_shared_report_api_and_persistence(self):
        with self.app.app_context():
            import_document(db.session,'Fictional Maker SFI 1.1 Test Reports on File.doc',digest('fixture'),source(row('Spin Test:<br>Fictional product A')+row('Spin Test:<br>Fictional product B')))
            db.session.commit()
            payload=dashboard()
            self.assertEqual(payload['overview']['reports'],1)
            self.assertTrue(all(t['shared'] for t in payload['tests']))
            self.assertTrue(all(len(t['affected_models'])==2 for t in payload['tests']))
            self.assertTrue(all(t['result']=='unconfirmed' for t in payload['tests']))
            db.session.remove();self.assertEqual(dashboard()['overview'],payload['overview'])

    def test_shared_report_reminders_respect_individual_test_expiration_dates(self):
        with self.app.app_context():
            import_document(db.session,'Fictional Maker SFI 1.1 Test Reports on File.doc',digest('different-dates'),source(
                row('Spin Test:<br>Fictional product A',expiration='03/31/2027')+
                row('Spin Test:<br>Fictional product B',expiration='05/31/2027')))
            db.session.commit()
            payload=dashboard()
            self.assertTrue(all(t['shared'] for t in payload['tests']))
            self.assertTrue(all(len(t['shared_models'])==2 for t in payload['tests']))
            self.assertTrue(all(len(t['affected_models'])==1 for t in payload['tests']))
