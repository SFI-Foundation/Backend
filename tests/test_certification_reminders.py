"""Fictional records only, deterministic reference dates and disposable storage."""
import copy
from datetime import date, datetime, timezone
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from sqlalchemy import create_engine, select, func, inspect
from sqlalchemy.orm import Session
from __init__ import db
import test_expiration_reminders as fixtures
from certification_deadlines import validate_facts, project_facts
from expiration_tracking import default_policy, local_today, proposed_notices, reconcile
from api.sfi_manufacturers import reminder_due
from api.sfi_imports import transaction
from model.sfi_manufacturer import Manufacturer, TestReport, TestEvidence
from model.sfi_expiration import Notification, NotificationEvent, ReminderPolicy, upgrade
from model.sfi_record_management import RecordState
from notification_delivery import IsolatedTestTransport, dispatch_isolated

BASE=fixtures.BASE
HEAD=fixtures.HEAD


def facts(day='2028-08-31', verification='confirmed', lifecycle='active', status='approved'):
    return dict(status=status,lifecycle=lifecycle,basis='Fictional staff verification; no SFI customer data',
        deadlines=[dict(kind='retesting',date=day,verification=verification,source='Synthetic source row QA-1')])


class DeadlineArithmeticTests(unittest.TestCase):
    def test_six_months_is_calendar_arithmetic_including_leap_and_year_boundaries(self):
        interval=dict(unit='months',amount=6)
        for deadline,expected in [('2028-08-31','2028-02-29'),('2027-08-31','2027-02-28'),
                                  ('2028-03-31','2027-09-30'),('2027-01-31','2026-07-31')]:
            self.assertEqual(reminder_due(date.fromisoformat(deadline),interval).isoformat(),expected)
        self.assertNotEqual((date(2028,8,31)-date(2028,2,29)).days,180)

    def test_ninety_days_and_overflow(self):
        self.assertEqual(reminder_due(date(2028,5,29),dict(unit='days',amount=90)),date(2028,2,29))
        for interval in [dict(unit='months',amount=6),dict(unit='days',amount=90)]:
            with self.assertRaises((ValueError,OverflowError)):reminder_due(date.min,interval)

    def test_timezone_reference_dates_are_explicit(self):
        cfg=default_policy();instant=datetime(2028,3,1,1,tzinfo=timezone.utc)
        self.assertEqual(local_today(cfg,instant),date(2028,2,29))
        self.assertEqual(local_today(cfg,date(2028,3,1)),date(2028,3,1))
        cfg['timezone']='Pacific/Auckland';self.assertEqual(local_today(cfg,instant),date(2028,3,1))
        with self.assertRaises(ValueError):local_today(cfg,datetime(2028,3,1))

    def test_source_validation_rejects_invalid_dates_and_never_infers_approval(self):
        reference=date(2028,2,29)
        self.assertEqual(project_facts(None,reference)['status'],'unverified')
        for raw in ['2028-02-30','2027-02-29','02/29/2028',True,{},'2028-2-29']:
            with self.subTest(raw=raw),self.assertRaises(ValueError):validate_facts(facts(raw))
        missing=facts(None,'missing');self.assertEqual(validate_facts(missing)['deadlines'][0]['date'],None)
        self.assertEqual(project_facts(missing,reference)['deadlines'][0]['status'],'missing')
        for day,verified,expected in [('2028-03-01','confirmed','upcoming'),('2028-02-29','confirmed','today'),
                                      ('2028-02-28','confirmed','elapsed'),('2028-02-28','unverified','needs_review')]:
            self.assertEqual(project_facts(facts(day,verified),reference)['deadlines'][0]['status'],expected)
        empty_source=facts();empty_source['deadlines'][0]['source']=''
        with self.assertRaises(ValueError):validate_facts(empty_source)
        duplicate=facts();duplicate['deadlines']*=2
        with self.assertRaises(ValueError):validate_facts(duplicate)


class CertificationWorkflowTests(unittest.TestCase):
    def setUp(self):
        fixtures.ExpirationTests.setUp(self)
        # Freeze only the deadline reference, leaving authentication and audit
        # clocks alone. Expectations remain reproducible in later years.
        for target in ('expiration_tracking.local_today','api.sfi_expiration.local_today',
                       'notification_delivery.local_today'):
            clock=patch(target,return_value=date(2028,2,29))
            clock.start();self.addCleanup(clock.stop)

    cleanup_database=fixtures.ExpirationTests.cleanup_database
    client=fixtures.ExpirationTests.client
    submit=fixtures.ExpirationTests.submit
    listing=fixtures.ExpirationTests.listing
    decision=fixtures.ExpirationTests.decision
    grant=fixtures.ExpirationTests.grant
    catalog=fixtures.ExpirationTests.catalog
    detail=fixtures.ExpirationTests.detail
    fields=fixtures.ExpirationTests.fields
    edit=fixtures.ExpirationTests.edit
    plan=fixtures.ExpirationTests.plan
    notices=fixtures.ExpirationTests.notices

    def set_facts(self,value=None,report=None,client=None):
        report=report or self.catalog()['reports'][0]
        row=self.detail('reports',report['id'])
        return (client or self.staff).patch('/api/sfi/private/records/reports/'+str(row['id'])+'/certification',
            json=dict(values=value or facts(),revision=row['revision'],impact=row['impact'],
                affected_products=[p['id'] for p in row['affected_products']],reason='Synthetic source confirmation'),headers=HEAD)

    def enable_intervals(self):
        p=self.staff.get(BASE+'/policy').json
        for interval in p['configuration']['intervals']:
            interval['enabled']=interval['id'] in ('six-months','ninety-days')
        r=self.staff.put(BASE+'/policy',json=dict(revision=p['revision'],configuration=p['configuration'],reason='Synthetic preview timing only'),headers=HEAD)
        self.assertEqual(r.status_code,200)

    def recipient(self,opt_in=True):
        alice,_=self.grant('alice')
        if opt_in:self.assertEqual(alice.patch(BASE+'/portal/preferences',json=dict(enabled=True,revision=0),headers=HEAD).status_code,200)
        r=next(v for v in self.staff.get(BASE+'/recipients').json['recipients'] if v['user_id']==self.ids['alice'])
        payload={k:r[k] for k in ('revision','access_revision','email')};payload.update(enabled=True,reason='Synthetic recipient verification')
        self.assertEqual(self.staff.put(BASE+f"/recipients/{r['user_id']}",json=payload,headers=HEAD).status_code,200)
        return alice

    def source_notices(self):
        return [n for n in self.notices() if n['deadline_kind']=='retesting' and n['state']!='cancelled']

    def review(self,n,action='approve',override=False,client=None,reason='Synthetic preview review'):
        return (client or self.staff).post(BASE+f"/notifications/{n['id']}/decision",json=dict(identity=n['identity'],
            review_revision=n['review_revision'],action=action,reason=reason,override=override),headers=HEAD)

    def test_default_disabled_intervals_and_explicit_preview_only_policy(self):
        p=self.staff.get(BASE+'/policy').json
        self.assertFalse(p['policy_approved']);self.assertEqual(p['planning_mode'],'private_preview_only')
        self.assertTrue(all(not i['enabled'] for i in p['configuration']['intervals'] if i['id'] in ('six-months','ninety-days')))
        self.set_facts();self.plan()
        self.assertFalse(any(n['interval'] in ('six-months','ninety-days') for n in self.notices()))
        p['configuration']['delivery_enabled']=True
        self.assertEqual(self.staff.put(BASE+'/policy',json=dict(revision=p['revision'],configuration=p['configuration'],reason='Forbidden activation'),headers=HEAD).status_code,400)

    def test_private_source_metadata_preserves_raw_extraction_and_audits(self):
        old=self.catalog()['tests'];r=self.set_facts();self.assertEqual(r.status_code,200)
        new=self.catalog()['tests'];self.assertEqual(old,new)
        report=next(v for v in self.staff.get(BASE).json['reports'] if v['id']==r.json['id'])
        self.assertEqual(report['certification']['status'],'approved')
        self.assertEqual(report['certification']['deadlines'][0]['date'],'2028-08-31')
        history=self.staff.post('/api/sfi/private/records/history',json=dict(manufacturer_id=r.json['manufacturer_id']),headers=HEAD).json
        self.assertEqual(history['items'][0]['after']['details']['certification']['basis'],facts()['basis'])

    def test_invalid_missing_unverified_and_all_source_kinds(self):
        bad=facts('2028-02-30');self.assertEqual(self.set_facts(bad).status_code,422)
        value=facts(None,'missing');value['deadlines']+=[dict(kind='testing',date='2028-03-01',verification='unverified',source='Synthetic QA'),
            dict(kind='certification_expiration',date='2028-04-01',verification='confirmed',source='Synthetic QA')]
        self.assertEqual(self.set_facts(value).status_code,200)
        self.enable_intervals()
        rows=self.staff.get(BASE).json['reports'][0]['certification']['deadlines']
        self.assertEqual({r['status'] for r in rows},{'missing','needs_review','upcoming'})
        self.assertFalse(self.source_notices())

    def test_preview_approval_rejection_cancellation_and_tombstones(self):
        self.recipient();self.enable_intervals();self.set_facts()
        notices=self.source_notices();self.assertEqual(len(notices),2)
        self.assertEqual({n['scheduled_date'] for n in notices},{'2028-02-29','2028-06-02'})
        n=notices[0];preview=self.staff.post(BASE+f"/notifications/{n['id']}/preview",json={'language':'en'},headers=HEAD).json
        self.assertIn('UNAPPROVED',preview['subject']);self.assertIn('Backend #71',preview['body'])
        self.assertEqual(self.review(n).status_code,200)
        self.assertEqual(self.review(n).status_code,409)
        self.assertEqual(self.review(notices[1],'reject').status_code,200)
        self.plan();self.assertFalse(any(n['review_status']=='unreviewed' for n in self.source_notices()))
        approved=next(n for n in self.source_notices() if n['review_status']=='approved')
        self.assertEqual(self.staff.post(BASE+f"/notifications/{approved['id']}/cancel",json={'reason':'Synthetic cancellation'},headers=HEAD).status_code,200)
        self.plan();self.assertFalse(self.source_notices())
        history=self.staff.get(BASE+f"/notifications/{approved['id']}/history").json['items']
        self.assertEqual([v['action'] for v in history],['planned','approved','cancelled'])

    def test_consent_cannot_be_overridden_and_opt_out_invalidates_approval(self):
        alice=self.recipient(False);self.enable_intervals();self.set_facts()
        n=self.source_notices()[0];self.assertEqual(self.review(n,override=True).status_code,409)
        self.assertEqual(alice.patch(BASE+'/portal/preferences',json=dict(enabled=True,revision=0),headers=HEAD).status_code,200)
        n=self.source_notices()[0];self.assertEqual(self.review(n).status_code,200)
        self.assertEqual(alice.patch(BASE+'/portal/preferences',json=dict(enabled=False,revision=1),headers=HEAD).status_code,200)
        old=next(v for v in self.notices() if v['id']==n['id'])
        self.assertEqual(old['state'],'cancelled');self.assertNotEqual(old['review_status'],'approved')

    def test_reasoned_date_override_is_audited_without_source_mutation(self):
        self.recipient();self.enable_intervals();self.set_facts(facts(verification='unverified'))
        n=self.source_notices()[0];self.assertEqual(self.review(n).status_code,409)
        self.assertEqual(self.review(n,override=True,reason=' ').status_code,422)
        self.assertEqual(self.review(n,override=True).status_code,200)
        event=self.staff.get(BASE+f"/notifications/{n['id']}/history").json['items'][-1]
        self.assertTrue(event['after']['override']);self.assertFalse(event['after']['policy_approved'])
        self.assertEqual(self.staff.get(BASE).json['reports'][0]['certification']['deadlines'][0]['verification'],'unverified')

    def test_deadline_change_and_direct_source_change_cannot_leave_silent_approval(self):
        self.recipient();self.enable_intervals();r=self.set_facts();n=self.source_notices()[0]
        self.assertEqual(self.review(n).status_code,200)
        self.set_facts(facts('2028-09-30'))
        old=next(v for v in self.notices() if v['id']==n['id']);self.assertEqual(old['state'],'cancelled')
        n=self.source_notices()[0];self.assertEqual(self.review(n).status_code,200)
        # Simulate an external writer that bypassed the shared transaction hook.
        with self.app.app_context(),Session(db.engine) as s,s.begin():
            row=s.get(RecordState,('reports',str(r.json['id'])))
            details=copy.deepcopy(row.details);details['certification']['deadlines'][0]['date']='2028-10-31';row.details=details
        old=next(v for v in self.notices() if v['id']==n['id'])
        self.assertTrue(old['stale']);self.assertEqual(old['review_status'],'stale')
        self.assertEqual(self.review(n).status_code,409)

    def test_hold_removal_archive_renewal_and_supersession_fail_closed(self):
        self.enable_intervals();r=self.set_facts()
        for lifecycle in ('held','removed'):
            self.assertEqual(self.set_facts(facts(lifecycle=lifecycle)).status_code,200)
            self.assertFalse(self.source_notices())
            self.assertEqual(self.staff.get(BASE).json['reports'][0]['lifecycle'],lifecycle)
        self.set_facts(facts(status='renewed'));self.assertFalse(self.source_notices())
        self.set_facts();self.assertTrue(self.source_notices())
        report=self.detail('reports',r.json['id']);self.assertEqual(self.edit('reports',report,action='archive').status_code,200)
        self.assertFalse(self.source_notices())

    def test_manufacturer_directory_hold_or_removed_cancels_existing_approvals(self):
        self.recipient();self.enable_intervals();self.set_facts()
        for directory_status in ('on-hold','suspended','removed'):
            with self.app.app_context(),transaction() as s:s.get(Manufacturer,self.makers[0]).directory_status=directory_status
            self.assertFalse(self.source_notices())
            with self.app.app_context(),transaction() as s:s.get(Manufacturer,self.makers[0]).directory_status='unknown'
            self.assertTrue(self.source_notices())

    def test_manufacturer_isolation_staff_guards_and_private_projections(self):
        alice=self.recipient();bob,_=self.grant('bob',1);self.enable_intervals();self.set_facts()
        n=self.source_notices()[0]
        for client in (alice,bob,self.client(),self.client('unlisted')):
            self.assertIn(self.review(n,client=client).status_code,(401,403))
            self.assertIn(self.set_facts(client=client).status_code,(401,403))
        self.assertEqual(bob.post(BASE+'/portal/search',json={'manufacturer_id':self.makers[0]},headers=HEAD).status_code,404)
        self.assertTrue(all(n['manufacturer_id']==self.makers[1] and n['deadline_kind']!='retesting'
                            for n in bob.get(BASE+'/portal').json['notifications']))
        data=alice.get(BASE+'/portal').json
        self.assertTrue(all(r['manufacturer_id']==self.makers[0] for r in data['reports']))
        for row in data['notifications']:
            self.assertNotIn('recipient',row);self.assertNotIn('receipt',row)
        self.assertIn('no-store',alice.get(BASE+'/portal').headers['Cache-Control'])
        from scripts.phase1_local import create_app
        public=create_app('sqlite://').test_client()
        for path in (BASE,BASE+'/portal','/api/sfi/private/records/reports/1/certification'):
            self.assertEqual(public.get(path).status_code,404)

    def test_filtering_and_duplicate_concurrent_generation(self):
        self.recipient();self.enable_intervals();self.set_facts()
        def run(_):
            with self.app.app_context(),transaction():pass
        with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(run,range(3)))
        self.assertEqual(len(self.source_notices()),2)
        n=self.source_notices()[0];self.review(n)
        query=dict(state='',manufacturer_id=self.makers[0],query='',offset=0,program='1.1',
                   start='2028-08-01',end='2028-08-31',review_status='approved')
        r=self.staff.post(BASE+'/notifications/search',json=query,headers=HEAD)
        self.assertEqual(r.status_code,200);self.assertEqual(r.json['total'],1)
        for changes in ({'start':'2028-02-30'},{'end':'2020-01-01'},{'review_status':'delivered'},{'offset':True}):
            self.assertIn(self.staff.post(BASE+'/notifications/search',json={**query,**changes},headers=HEAD).status_code,(400,422))

    def test_capture_transport_requires_review_and_remains_isolated(self):
        self.recipient();self.enable_intervals();self.set_facts(facts('2027-01-31'))
        sink=IsolatedTestTransport()
        with patch('notification_delivery.local_today',return_value=date(2028,1,1)),self.app.app_context(),transaction() as s:
            s.info['isolated_notification_test']=True
            self.assertEqual(dispatch_isolated(s,sink,default_policy()),0)
        n=self.source_notices()[0];self.assertEqual(self.review(n).status_code,200)
        with patch('notification_delivery.local_today',return_value=date(2028,1,1)),self.app.app_context(),transaction() as s:
            s.info['isolated_notification_test']=True
            self.assertEqual(dispatch_isolated(s,sink,default_policy()),1)
            self.assertEqual(dispatch_isolated(s,sink,default_policy()),0)
        self.assertEqual(len(sink.messages),1)
        self.assertIn('UNAPPROVED',next(iter(sink.messages.values())).subject)

    def test_concurrent_review_accepts_one_decision_and_history_failure_rolls_back(self):
        self.recipient();self.enable_intervals();self.set_facts()
        n=self.source_notices()[0]
        clients=[self.client('staff'),self.client('reviewer')]
        def run(client):return self.review(n,client=client).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:codes=list(pool.map(run,clients))
        self.assertEqual(sorted(codes),[200,409])
        other=next(v for v in self.source_notices() if v['id']!=n['id'])
        from sqlalchemy.exc import OperationalError
        with patch('api.sfi_expiration.event',side_effect=OperationalError('synthetic',{},Exception())):
            self.assertEqual(self.review(other).status_code,409)
        unchanged=next(v for v in self.source_notices() if v['id']==other['id'])
        self.assertEqual(unchanged['review_status'],'unreviewed')

    def test_existing_migrations_repeat_and_sqlite_backup_restore_preserve_source_facts(self):
        from pathlib import Path
        import sqlite3
        from scripts.migrate_manufacturer_directory import upgrade as directory_upgrade
        r=self.set_facts();before=self.catalog()
        database=Path(self.temp.name)/'records.db';backup=Path(self.temp.name)/'qa-backup.db'
        with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as source,sqlite3.connect(backup) as target:
            source.backup(target)
        with self.app.app_context():
            directory_upgrade(db.engine);directory_upgrade(db.engine);upgrade(db.engine);upgrade(db.engine)
        self.assertEqual(self.catalog(),before)
        with sqlite3.connect(backup.as_uri()+'?mode=ro',uri=True) as restored:
            self.assertEqual(restored.execute('PRAGMA foreign_key_check').fetchall(),[])
            payload=restored.execute("SELECT details FROM sfi_record_states WHERE record_type='reports' AND record_key=?",(str(r.json['id']),)).fetchone()[0]
        import json
        self.assertEqual(json.loads(payload)['certification'],facts())


@unittest.skipUnless(os.environ.get('SFI_CERTIFICATION_QA_MYSQL_URI'),'Set a disposable SFI_CERTIFICATION_QA_MYSQL_URI')
class CertificationMySQLTests(unittest.TestCase):
    def test_full_graph_repeatable_migrations_source_preservation_and_concurrent_reconciliation(self):
        from model.user import User,Section,UserSection
        from model.persona import Persona,UserPersona
        from model.group import SfiGroup,sfi_user_groups
        from model.sfi_spec import SfiSpec,SfiCatalogEntry
        from model.sfi_manufacturer import TABLES
        from model.sfi_import import ImportStage,ImportReviewEvent,ImportTestSource
        from model.sfi_record_management import RecordAudit
        from model.sfi_manufacturer_access import ManufacturerAccess,ManufacturerAccessEvent
        from model.sfi_expiration import TABLES as NOTIFICATION_TABLES
        from scripts.migrate_manufacturer_directory import upgrade as directory_upgrade
        engine=create_engine(os.environ['SFI_CERTIFICATION_QA_MYSQL_URI'],hide_parameters=True)
        self.addCleanup(engine.dispose)
        self.assertIn(engine.url.host,('localhost','127.0.0.1'))
        self.assertTrue(engine.url.database.startswith('sfi_phase1_qa_certification'))
        classes=[User,Section,UserSection,Persona,UserPersona,SfiGroup,SfiSpec,SfiCatalogEntry,*TABLES,
                 ImportStage,ImportReviewEvent,ImportTestSource,RecordState,RecordAudit,ManufacturerAccess,ManufacturerAccessEvent,*NOTIFICATION_TABLES]
        tables=[c.__table__ for c in classes]+[sfi_user_groups]
        db.metadata.create_all(engine,tables=tables);upgrade(engine)
        with Session(engine) as s,s.begin():
            m=Manufacturer(name='FICTIONAL MySQL certification QA',identity='certification-qa');s.add(m);s.flush()
            report=TestReport(manufacturer_id=m.id,identity='certification-qa',number='FICTIONAL-001');s.add(report);s.flush()
            source=TestEvidence(report_id=report.id,identity='certification-qa',description='FICTIONAL test',
                current_date_raw='unverified original QA',expiration_raw='invalid QA source',date_state='needs_review')
            s.add(source);s.add(RecordState(record_type='reports',record_key=str(report.id),manufacturer_id=m.id,revision=1,
                archived=False,details={'certification':facts()}));s.flush();source_id=source.id;report_id=report.id
            cfg=default_policy()
            for i in cfg['intervals']:i['enabled']=i['id'] in ('six-months','ninety-days')
            s.get(ReminderPolicy,1).configuration=cfg
        directory_upgrade(engine);directory_upgrade(engine);upgrade(engine);upgrade(engine)
        def run(_):
            with Session(engine) as s,s.begin():
                s.scalar(select(ReminderPolicy).where(ReminderPolicy.id==1).with_for_update())
                return reconcile(s,today=date(2028,2,29))
        with ThreadPoolExecutor(max_workers=3) as pool:results=list(pool.map(run,range(3)))
        self.assertEqual(sum(r['created'] for r in results),2)
        with Session(engine) as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(Notification)),2)
            self.assertEqual(s.get(TestEvidence,source_id).expiration_raw,'invalid QA source')
            self.assertEqual({n.scheduled_date for n in s.scalars(select(Notification))},{date(2028,2,29),date(2028,6,2)})
            before=s.get(RecordState,('reports',str(report_id))).details
            changed=copy.deepcopy(before);changed['certification']=facts('2028-09-30')
            s.get(RecordState,('reports',str(report_id))).details=changed;s.flush();reconcile(s)
            s.rollback()
        with Session(engine) as s:
            self.assertEqual(s.get(RecordState,('reports',str(report_id))).details,before)
            self.assertEqual(s.scalar(select(func.count()).select_from(Notification)),2)
