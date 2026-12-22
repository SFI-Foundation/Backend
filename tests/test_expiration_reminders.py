"""Synthetic records only. Every database and transport is explicitly disposable."""
import unittest,json
from datetime import date,datetime,timezone
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError
from __init__ import db
import test_record_management as fixtures
from model.sfi_expiration import upgrade,ReminderPolicy,Notification,NotificationEvent,NotificationPreference
from model.sfi_manufacturer import TestEvidence,TestReport,ProductTest
from model.sfi_record_management import RecordState
from scripts.manufacturer_local import create_app
from api.sfi_imports import transaction
from expiration_tracking import default_policy,validate_policy,date_status,local_today,reconcile,report_rows,render_template
from api.sfi_manufacturers import two_months
from notification_delivery import DeliveryDisabled,Message,IsolatedTestTransport,dispatch_isolated
BASE='/api/sfi/private/expirations'
HEAD=fixtures.HEAD


class CalendarTests(unittest.TestCase):
    def test_calendar_month_end_leap_and_day_boundaries(self):
        self.assertEqual(two_months(date(2028,4,30)),date(2028,2,29))
        self.assertEqual(two_months(date(2027,4,30)),date(2027,2,28))
        self.assertEqual(two_months(date(2028,1,31)),date(2027,11,30))
        for exp,confirmed,raw,status in [(None,False,'','missing'),(None,False,'unknown','needs_review'),(date(2026,12,5),False,'','needs_review'),(date(2026,12,5),True,'','today'),(date(2026,12,4),True,'','elapsed'),(date(2027,1,1),True,'','upcoming'),(date(2028,1,1),True,'','future')]:
            self.assertEqual(date_status(exp,confirmed,date(2026,12,5),raw),status)

    def test_timezone_uses_current_instant_and_validates_policy(self):
        cfg=default_policy()
        with patch('expiration_tracking.datetime',wraps=datetime) as clock:
            clock.now.side_effect=lambda tz:datetime(2026,12,5,2,tzinfo=timezone.utc).astimezone(tz)
            self.assertEqual(local_today(cfg),date(2026,12,4))
            cfg['timezone']='Pacific/Auckland';self.assertEqual(local_today(cfg),date(2026,12,5))
        self.assertEqual(validate_policy(default_policy())['timezone'],'America/Los_Angeles')
        for mutate in [lambda c:c.update(timezone='Invalid/SFI'),lambda c:c.update(delivery_enabled=True),lambda c:c['templates']['en'].update(subject='{manufacturer.__class__}'),lambda c:c['intervals'][0].update(amount=True),lambda c:c['templates']['en'].update(subject='Header\nInjection')]:
            c=default_policy();mutate(c)
            with self.assertRaises(ValueError):validate_policy(c)
        duplicate=default_policy();duplicate['intervals'].append(dict(id='same-day',unit='months',amount=0,enabled=True))
        with self.assertRaises(ValueError):validate_policy(duplicate)
        self.assertFalse(DeliveryDisabled().send(Message('qa@example.test','Subject','Body','key')).accepted)


class ExpirationTests(unittest.TestCase):
    client=fixtures.ManagementTests.client
    submit=fixtures.ManagementTests.submit
    listing=fixtures.ManagementTests.listing
    decision=fixtures.ManagementTests.decision
    grant=fixtures.ManagementTests.grant
    catalog=fixtures.ManagementTests.catalog
    detail=fixtures.ManagementTests.detail
    fields=fixtures.ManagementTests.fields
    edit=fixtures.ManagementTests.edit

    def setUp(self):
        fixtures.ManagementTests.setUp(self)
        with self.app.app_context():upgrade(db.engine)
        self.config['expiration_reminders_enabled']=True
        self.app=create_app(self.uri,self.config);self.app.config['TESTING']=True
        self.staff=self.client('staff');self.addCleanup(self.cleanup_database)

    def cleanup_database(self):
        with self.app.app_context():db.session.remove();db.engine.dispose()

    def plan(self):return self.staff.post(BASE+'/schedule',json={'reason':'Synthetic schedule review'},headers=HEAD)

    def notices(self):
        r=self.staff.post(BASE+'/notifications/search',json=dict(state='',manufacturer_id=None,query='',offset=0),headers=HEAD)
        self.assertEqual(r.status_code,200);return r.json['items']

    def test_unconfirmed_shared_reports_persist_once_and_reads_never_write(self):
        self.assertEqual(self.plan().status_code,200)
        first=self.notices();self.assertEqual(len(first),6)
        self.assertTrue(all(n['state']=='pending_review' and n['reason']=='date_confirmation' for n in first))
        self.assertEqual(self.plan().status_code,200);self.assertEqual(first,self.notices())
        data=self.staff.get(BASE).json;self.assertEqual(len(data['reports']),2);self.assertTrue(all(len(r['products'])==2 for r in data['reports']))
        self.assertEqual(len({r['id'] for r in data['reports']}),2)
        with self.app.app_context():
            upgrade(db.engine)
            self.assertEqual(db.session.scalar(select(func.count()).select_from(Notification)),6)
        restarted=create_app(self.uri,self.config).test_client();self.assertEqual(restarted.post('/api/authenticate',json={'uid':'staff','password':fixtures.access_fixtures.PASSWORD}).status_code,200)
        self.assertEqual(restarted.get(BASE).json['reports'],data['reports'])
        self.assertEqual(self.staff.post(BASE+'/search',json={'as_of':'2000-01-01'},headers=HEAD).status_code,400)

    def test_staff_guards_origin_default_off_every_endpoint(self):
        self.plan()
        reads=['','/policy','/recipients','/notifications/1/history']
        writes=[('/search',{}),('/schedule',{'reason':'Synthetic review'}),('/notifications/search',dict(state='',manufacturer_id=None,query='',offset=0)),('/history',dict(manufacturer_id=None,offset=0)),('/notifications/1/preview',{'language':'en'}),('/notifications/1/cancel',{'reason':'Synthetic cancellation'})]
        for uid in [None,'alice','applicant','unlisted']:
            c=self.client(uid)
            for path in reads:self.assertIn(c.get(BASE+path).status_code,(401,403))
            for path,payload in writes:self.assertIn(c.post(BASE+path,json=payload,headers=HEAD).status_code,(401,403))
            self.assertIn(c.put(BASE+'/policy',json={},headers=HEAD).status_code,(401,403))
            self.assertIn(c.put(BASE+'/recipients/1',json={},headers=HEAD).status_code,(401,403))
        self.assertEqual(self.staff.post(BASE+'/schedule',json={'reason':'Synthetic'}).status_code,403)
        self.app.config['IS_PRODUCTION']=True;self.assertEqual(self.staff.get(BASE).status_code,404);self.app.config['IS_PRODUCTION']=False
        self.app.config['SFI_EXPIRATION_REMINDERS']=False;self.assertEqual(self.staff.get(BASE).status_code,404)

    def test_verified_identity_opt_in_organization_isolation_and_revocation(self):
        alice,a=self.grant('alice');bob,b=self.grant('bob',1)
        self.assertEqual(alice.get(BASE+'/portal').status_code,200)
        self.assertEqual(alice.patch(BASE+'/portal/preferences',json=dict(enabled=True,revision=0),headers=HEAD).status_code,200)
        self.assertEqual(alice.patch(BASE+'/portal/preferences',json=dict(enabled=False,revision=0),headers=HEAD).status_code,409)
        r=next(v for v in self.staff.get(BASE+'/recipients').json['recipients'] if v['user_id']==self.ids['alice'])
        payload={k:r[k] for k in ('revision','access_revision','email')};payload.update(enabled=True,reason='Synthetic verified identity')
        self.assertEqual(self.staff.put(BASE+f"/recipients/{r['user_id']}",json={**payload,'email':'imported@unverified.example'},headers=HEAD).status_code,409)
        self.assertEqual(self.staff.put(BASE+f"/recipients/{r['user_id']}",json=payload,headers=HEAD).status_code,200)
        portal=alice.get(BASE+'/portal').json
        self.assertEqual({v['manufacturer_id'] for v in portal['reports']},{self.makers[0]})
        self.assertTrue(all('recipient' not in n for n in portal['notifications']))
        self.assertEqual(self.decision(a,'revoke',maker=None).status_code,200)
        self.assertEqual(alice.get(BASE+'/portal').status_code,403)
        self.assertTrue(all(n['state']=='cancelled' for n in self.notices() if n['recipient_id']==self.ids['alice']))

    def test_corrected_dates_archive_and_superseding_cancel_atomically(self):
        self.plan();before=self.notices()
        row=self.detail('tests',self.catalog()['tests'][0]['id'])
        r=self.edit('tests',row,dict(current_date='2026-01-01',expiration_date='2027-05-31',test_type='Synthetic spin',review_status='resolved'))
        self.assertEqual(r.status_code,200)
        self.assertTrue(any(n['expiration']=='2027-01-31' and n['state']=='cancelled' for n in self.notices()))
        report=self.detail('reports',row['report_id'])
        self.assertEqual(self.edit('reports',report,action='archive').status_code,200)
        self.assertTrue(all(n['state']=='cancelled' for n in self.notices() if n['report_id']==report['id']))
        self.assertEqual(next(r for r in self.staff.get(BASE).json['reports'] if r['id']!=report['id'])['lifecycle'],'active')
        # Restoring a parent reactivates automatically cancelled eligible plans,
        # while the separate manual-cancellation test preserves its tombstone.
        self.assertEqual(self.edit('reports',self.detail('reports',report['id']),action='restore').status_code,200)
        active_before={n['id'] for n in self.notices() if n['report_id']==report['id'] and n['state']!='cancelled'}
        parent=self.detail('manufacturers',report['manufacturer_id'])
        self.assertEqual(self.edit('manufacturers',parent,action='archive').status_code,200)
        self.assertEqual(self.edit('manufacturers',self.detail('manufacturers',parent['id']),action='restore').status_code,200)
        active_after={n['id'] for n in self.notices() if n['report_id']==report['id'] and n['state']!='cancelled'}
        self.assertTrue(active_after);self.assertEqual(active_after,active_before)


    def test_rollback_on_notification_history_failure_and_concurrent_schedule(self):
        row=self.detail('tests',self.catalog()['tests'][0]['id'])
        with patch('expiration_tracking.event',side_effect=OperationalError('synthetic',{},Exception())):
            self.assertEqual(self.edit('tests',row,dict(expiration_date='2027-03-31')).status_code,409)
        self.assertEqual(self.detail('tests',row['id'])['expiration_date'],row['expiration_date'])
        def run(_):
            with self.app.app_context(),transaction():pass
        with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(run,range(3)))
        self.assertEqual(len(self.notices()),6)
        n=self.notices()[0];self.assertEqual(self.staff.post(BASE+f"/notifications/{n['id']}/cancel",json={'reason':'Synthetic cancellation'},headers=HEAD).status_code,200)
        self.plan();self.assertEqual(next(x for x in self.notices() if x['id']==n['id'])['state'],'cancelled')

    def test_policy_corrections_template_safety_and_disabled_transport(self):
        p=self.staff.get(BASE+'/policy').json
        p['configuration']['intervals'][0]['amount']=1
        p['configuration']['timezone']='Pacific/Auckland'
        self.assertEqual(self.staff.put(BASE+'/policy',json=dict(revision=p['revision'],configuration=p['configuration'],reason='Synthetic proposed schedule'),headers=HEAD).status_code,200)
        self.assertEqual(self.staff.put(BASE+'/policy',json=dict(revision=p['revision'],configuration=p['configuration'],reason='Synthetic stale policy'),headers=HEAD).status_code,409)
        legacy=self.staff.get('/api/sfi/private/manufacturers').json
        self.assertEqual(legacy['timezone'],'Pacific/Auckland')
        self.assertEqual(legacy['tests'][0]['reminders'][0]['amount'],1)
        self.assertEqual(legacy['tests'][0]['reminders'][0]['date'],two_months(date.fromisoformat(legacy['tests'][0]['expiration_date']),-1).isoformat())
        n=self.notices()[0];self.assertFalse(self.staff.post(BASE+f"/notifications/{n['id']}/preview",json={'language':'es'},headers=HEAD).json['live_delivery'])
        with self.app.app_context(),transaction() as s:
            with self.assertRaises(ValueError):dispatch_isolated(s,IsolatedTestTransport(),default_policy())
        self.assertTrue(all(n['state']!='delivered' for n in self.notices()))

    def test_superseding_restoration_and_missing_dates(self):
        self.plan()
        with self.app.app_context(),transaction() as s:
            old=s.scalar(select(TestReport).where(TestReport.manufacturer_id==self.makers[0]))
            replacement=TestReport(manufacturer_id=old.manufacturer_id,identity='synthetic-replacement',number='Synthetic renewal');s.add(replacement);s.flush()
            s.add(RecordState(record_type='reports',record_key=str(replacement.id),manufacturer_id=old.manufacturer_id,revision=1,archived=False,details={'supersedes_id':old.id}))
            old_id=old.id;new_id=replacement.id
        data=self.staff.get(BASE).json
        self.assertEqual(next(r for r in data['reports'] if r['id']==old_id)['status'],'superseded')
        self.assertEqual(next(r for r in data['reports'] if r['id']==new_id)['status'],'missing')
        self.assertTrue(all(n['state']=='cancelled' for n in self.notices() if n['report_id']==old_id))
        replacement=self.detail('reports',new_id);self.assertEqual(self.edit('reports',replacement,action='archive').status_code,200)
        self.assertEqual(next(r for r in self.staff.get(BASE).json['reports'] if r['id']==old_id)['lifecycle'],'superseded')

    def test_timezone_threshold_does_not_duplicate_and_intervals_use_calendar_months(self):
        with patch('expiration_tracking.local_today',return_value=date(2026,10,1)):self.plan()
        initial=self.notices()
        with patch('expiration_tracking.local_today',return_value=date(2027,2,1)):self.plan()
        self.assertEqual(initial,self.notices())
        with self.app.app_context(),transaction() as s:
            for t in s.scalars(select(TestEvidence)):
                t.expiration_date=date(2028,4,30);t.date_state='confirmed'
        active=[n for n in self.notices() if n['state']!='cancelled']
        self.assertTrue(any(n['interval']=='two-months' and n['scheduled_date']=='2028-02-29' for n in active))

    def test_in_memory_delivery_is_due_only_idempotent_and_requires_approval_opt_in(self):
        alice,a=self.grant('alice');self.assertEqual(alice.patch(BASE+'/portal/preferences',json={'enabled':True,'revision':0},headers=HEAD).status_code,200)
        r=next(v for v in self.staff.get(BASE+'/recipients').json['recipients'] if v['user_id']==self.ids['alice'])
        payload={k:r[k] for k in ('revision','access_revision','email')};payload.update(enabled=True,reason='Synthetic recipient verified')
        self.assertEqual(self.staff.put(BASE+f"/recipients/{r['user_id']}",json=payload,headers=HEAD).status_code,200)
        with self.app.app_context(),transaction() as s:
            for t in s.scalars(select(TestEvidence)):
                t.expiration_date=date(2027,1,31);t.date_state='confirmed'
        # Capture-only dispatch now also requires an explicit staff review.
        for n in self.notices():
            if n['recipient_id']==self.ids['alice'] and n['state']=='delivery_disabled':
                self.assertEqual(self.staff.post(BASE+f"/notifications/{n['id']}/decision",json=dict(
                    identity=n['identity'],review_revision=n['review_revision'],action='approve',
                    reason='Synthetic capture-only approval',override=False),headers=HEAD).status_code,200)
        transport=IsolatedTestTransport()
        with patch('expiration_tracking.local_today',return_value=date(2026,1,1)),patch('notification_delivery.local_today',return_value=date(2026,1,1)),self.app.app_context(),transaction() as s:
            s.info['isolated_notification_test']=True
            self.assertEqual(dispatch_isolated(s,transport,default_policy()),0)
        with patch('expiration_tracking.local_today',return_value=date(2027,1,31)),patch('notification_delivery.local_today',return_value=date(2027,1,31)),self.app.app_context(),transaction() as s:
            s.info['isolated_notification_test']=True
            self.assertEqual(dispatch_isolated(s,transport,default_policy()),3)
            self.assertEqual(dispatch_isolated(s,transport,default_policy()),0)
        self.assertEqual(len(transport.messages),3)
        delivered=[n for n in self.notices() if n['state']=='delivered'];self.assertEqual(len(delivered),3)
        self.assertTrue(all(n['delivered_at'] and n['receipt'].startswith('isolated-test:') for n in delivered))

    def test_failed_in_memory_transport_preserves_history(self):
        self.test_in_memory_delivery_is_due_only_idempotent_and_requires_approval_opt_in()
        # A policy edit produces fresh proposed notices while preserving test receipts.
        p=self.staff.get(BASE+'/policy').json;p['configuration']['intervals'][0]['amount']=1
        self.assertEqual(self.staff.put(BASE+'/policy',json={'revision':p['revision'],'configuration':p['configuration'],'reason':'Synthetic replacement'},headers=HEAD).status_code,200)
        for n in self.notices():
            if n['recipient_id']==self.ids['alice'] and n['state']=='delivery_disabled':
                self.assertEqual(self.staff.post(BASE+f"/notifications/{n['id']}/decision",json=dict(
                    identity=n['identity'],review_revision=n['review_revision'],action='approve',
                    reason='Synthetic revised capture-only approval',override=False),headers=HEAD).status_code,200)
        with patch.object(IsolatedTestTransport,'send',side_effect=RuntimeError('Synthetic sink failure')),patch('notification_delivery.local_today',return_value=date(2027,1,31)),self.app.app_context(),transaction() as s:
            s.info['isolated_notification_test']=True
            dispatch_isolated(s,IsolatedTestTransport(),default_policy())
        self.assertTrue(any(n['state']=='failed' for n in self.notices()))
        self.assertEqual(len([n for n in self.notices() if n['state']=='delivered']),3)


import os
@unittest.skipUnless(os.environ.get('SFI_QA_REMINDER_MYSQL_URI'),'Set a disposable SFI_QA_REMINDER_MYSQL_URI')
class ExpirationMySQLTests(unittest.TestCase):
    def test_additive_defaults_unicode_constraints_persistence_concurrent_lock_and_rollback(self):
        from sqlalchemy import create_engine,text
        from sqlalchemy.exc import IntegrityError
        from model.sfi_expiration import NotificationRecipient
        engine=create_engine(os.environ['SFI_QA_REMINDER_MYSQL_URI']);self.addCleanup(engine.dispose)
        self.assertIn(engine.url.host,('localhost','127.0.0.1'));self.assertTrue(engine.url.database.startswith('sfi_phase1_qa_reminder'))
        with engine.begin() as c:
            for name in ('users','sfi_manufacturers','sfi_manufacturer_reports','sfi_manufacturer_tests','sfi_record_states','sfi_manufacturer_access'):
                c.execute(text('CREATE TABLE '+name+' (id INTEGER PRIMARY KEY)'))
            c.execute(text('INSERT INTO users VALUES(1)'));c.execute(text('INSERT INTO sfi_manufacturers VALUES(1)'));c.execute(text('INSERT INTO sfi_manufacturer_reports VALUES(1)'))
        upgrade(engine);upgrade(engine)
        def run(_):
            with Session(engine) as s,s.begin():
                s.scalar(select(ReminderPolicy).where(ReminderPolicy.id==1).with_for_update())
                if not s.scalar(select(Notification.id).where(Notification.identity=='a'*64)):
                    s.add(Notification(identity='a'*64,manufacturer_id=1,report_id=1,expiration_date=date(2027,1,31),scheduled_date=date(2026,11,30),interval='two-months',state='pending_review',reason='date_confirmation',snapshot={'manufacturer':'Verificación Ñ','report':'QA'}))
        with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(run,range(3)))
        with Session(engine) as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(Notification)),1)
            self.assertEqual(s.scalar(select(Notification)).snapshot['manufacturer'],'Verificación Ñ')
            s.get(ReminderPolicy,1).revision=2
            s.add(NotificationPreference(manufacturer_id=999,user_id=1,enabled=True))
            with self.assertRaises(IntegrityError):s.commit()
            s.rollback();self.assertEqual(s.get(ReminderPolicy,1).revision,1)
        with Session(engine) as s:self.assertEqual(s.scalar(select(func.count()).select_from(Notification)),1)
