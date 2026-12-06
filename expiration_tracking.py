"""Manufacturer report dates only. Callers own transactions; no scheduler daemon or I/O."""
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from string import Formatter
import hashlib
import json
from sqlalchemy import select
from model.sfi_manufacturer import Manufacturer, TestReport, TestEvidence, ProductTest, ProductModel, Enrollment, now
from model.sfi_manufacturer_access import ManufacturerAccess
from model.sfi_expiration import ReminderPolicy, NotificationPreference, NotificationRecipient, Notification, NotificationEvent
from record_management import archived, state, EditError
from api.sfi_manufacturers import two_months, reminder_due

ACTIVE = ('pending_review', 'scheduled', 'delivery_disabled')
STATES = (*ACTIVE, 'cancelled', 'delivered', 'failed')
TOKENS = {'manufacturer', 'specification', 'report', 'products', 'expiration', 'time_remaining', 'next_steps'}


def default_policy():
    return dict(timezone='America/Los_Angeles', intervals=[dict(id='two-months', unit='months', amount=2, enabled=True),
        dict(id='two-weeks', unit='days', amount=14, enabled=True), dict(id='expiration-day', unit='days', amount=0, enabled=True)],
        templates={
            'en':dict(subject='SFI report date reminder: {report}', body='Manufacturer: {manufacturer}\nSpecification: {specification}\nProducts: {products}\nReport: {report}\nRecorded expiration: {expiration}\n{time_remaining}\n{next_steps}\nThis notice describes a report date, not product certification or a confirmed renewal requirement.'),
            'es':dict(subject='Aviso de fecha del informe SFI: {report}', body='Fabricante: {manufacturer}\nEspecificación: {specification}\nProductos: {products}\nInforme: {report}\nVencimiento registrado: {expiration}\n{time_remaining}\n{next_steps}\nEste aviso describe una fecha del informe, no la certificación del producto ni un requisito de renovación confirmado.')},
        next_steps={'en':'', 'es':''})


def validate_policy(value):
    if not isinstance(value, dict) or set(value) != {'timezone','intervals','templates','next_steps'}:
        raise EditError('Invalid reminder policy.', 'fields', 400)
    try:
        if not isinstance(value['timezone'], str) or len(value['timezone']) > 80: raise ValueError()
        ZoneInfo(value['timezone'])
    except (ValueError, ZoneInfoNotFoundError): raise EditError('Choose a valid IANA timezone.') from None
    rows=value['intervals']
    if not isinstance(rows,list) or not 1<=len(rows)<=8: raise EditError('Configure one to eight reminder intervals.')
    seen=set(); semantic=set()
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'id','unit','amount','enabled'}: raise EditError('Invalid interval.')
        import re
        if not isinstance(row['id'],str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,39}',row['id']): raise EditError('Invalid interval identifier.')
        if row['id'] in seen or row['unit'] not in ('days','months') or type(row['amount']) is not int or not 0<=row['amount']<=(730 if row['unit']=='days' else 24) or type(row['enabled']) is not bool:
            raise EditError('Invalid or duplicate interval.')
        meaning=('zero',0) if row['amount']==0 else (row['unit'],row['amount'])
        if meaning in semantic:raise EditError('Duplicate reminder interval.')
        semantic.add(meaning);seen.add(row['id'])
    for field in ('templates','next_steps'):
        if not isinstance(value[field],dict) or set(value[field])!={'en','es'}: raise EditError('Provide English and Spanish wording.')
    for lang, template in value['templates'].items():
        if not isinstance(template,dict) or set(template)!={'subject','body'}: raise EditError('Invalid template.')
        for key,text in template.items():
            if not isinstance(text,str) or not text.strip() or len(text)>(200 if key=='subject' else 5000) or (key=='subject' and ('\n' in text or '\r' in text)):
                raise EditError('Invalid template length or subject.')
            try:
                for _, token, spec, conversion in Formatter().parse(text):
                    if token is not None and (token not in TOKENS or spec or conversion): raise ValueError()
            except ValueError: raise EditError('Use supported template placeholders only.') from None
        contact=value['next_steps'][lang]
        if not isinstance(contact,str) or len(contact)>1000: raise EditError('Invalid confirmed next steps.')
    return json.loads(json.dumps(value))


def local_today(configuration):
    return datetime.now(ZoneInfo(configuration['timezone'])).date()


def date_status(expiration, confirmed, today, raw=''):
    if not expiration: return 'needs_review' if raw else 'missing'
    if not confirmed: return 'needs_review'
    if expiration < today: return 'elapsed'
    if expiration == today: return 'today'
    return 'upcoming' if expiration <= two_months(today, 2) else 'future'


def report_rows(session, today=None, configuration=None, manufacturer_id=None):
    policy=session.get(ReminderPolicy,1)
    configuration=configuration or (policy.configuration if policy else default_policy())
    today=today or local_today(configuration)
    def scope(statement, column):
        return statement.where(column==manufacturer_id) if manufacturer_id is not None else statement
    companies={m.id:m for m in session.scalars(scope(select(Manufacturer),Manufacturer.id))}
    programs={e.id:e for e in session.scalars(scope(select(Enrollment),Enrollment.manufacturer_id))}
    products={p.id:p for p in session.scalars(select(ProductModel).where(ProductModel.enrollment_id.in_(programs)))}
    reports=list(session.scalars(scope(select(TestReport).order_by(TestReport.id),TestReport.manufacturer_id)))
    tests=list(session.scalars(select(TestEvidence).where(TestEvidence.report_id.in_([r.id for r in reports])).order_by(TestEvidence.id)))
    links=list(session.scalars(select(ProductTest).where(ProductTest.test_id.in_([t.id for t in tests]),ProductTest.product_id.in_(products)).order_by(ProductTest.product_id,ProductTest.test_id)))
    from model.sfi_record_management import RecordState
    states={(s.record_type,s.record_key):s for s in session.scalars(scope(select(RecordState),RecordState.manufacturer_id))}
    reports_by_id={r.id:r for r in reports}
    superseded=set()
    for report in reports:
        meta=states.get(('reports',str(report.id)))
        prior=reports_by_id.get(meta.details.get('supersedes_id')) if meta else None
        if prior and prior.manufacturer_id==report.manufacturer_id:superseded.add(prior.id)
    result=[]
    for report in reports:
        if manufacturer_id is not None and report.manufacturer_id!=manufacturer_id: continue
        hidden=archived(session,'reports',report)
        lifecycle='archived' if hidden else 'superseded' if report.id in superseded else 'active'
        evidence=[]
        report_products={}
        for test in [t for t in tests if t.report_id==report.id]:
            if archived(session,'tests',test): continue
            meta=states.get(('tests',str(test.id)))
            confirmed=test.date_state=='confirmed' and not (meta and meta.details.get('review_status')=='needs_review')
            related=[]
            for link in links:
                if link.test_id!=test.id or link.state!='source_stated' or archived(session,'associations',link):continue
                product=products[link.product_id];program=programs[product.enrollment_id]
                if program.manufacturer_id!=report.manufacturer_id:continue
                item=dict(id=product.id,name=product.name,specification=program.specification)
                related.append(item);report_products[product.id]=item
            evidence.append(dict(id=test.id,description=test.description,test_type=test.test_type,
                expiration=test.expiration_date.isoformat() if test.expiration_date else None,confirmed=confirmed,
                status=date_status(test.expiration_date,confirmed,today,test.expiration_raw),products=related,
                revision=meta.revision if meta else 0))
        statuses={t['status'] for t in evidence}
        status=lifecycle if lifecycle!='active' else next((v for v in ('needs_review','missing','elapsed','today','upcoming','future') if v in statuses),'missing')
        result.append(dict(id=report.id,manufacturer_id=report.manufacturer_id,manufacturer=companies[report.manufacturer_id].name,
            number=report.number or '',lifecycle=lifecycle,status=status,products=list(report_products.values()),
            specifications=sorted({p['specification'] for p in report_products.values()}),dates=evidence,
            revision=states.get(('reports',str(report.id))).revision if ('reports',str(report.id)) in states else 0))
    return result


def event(session,action,before,after,reason,actor=None,notification=None,manufacturer=None):
    session.add(NotificationEvent(action=action,before=before,after=after,reason=reason,actor_id=actor,
        notification_id=notification.id if notification else None,manufacturer_id=manufacturer if manufacturer is not None else notification.manufacturer_id if notification else None))
    session.flush()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def recipient_options(session,mid):
    access=session.scalars(select(ManufacturerAccess).where(ManufacturerAccess.manufacturer_id==mid,ManufacturerAccess.status=='approved').order_by(ManufacturerAccess.user_id)).all()
    result=[]
    for association in access:
        pref=session.get(NotificationPreference,(mid,association.user_id))
        recipient=session.get(NotificationRecipient,(mid,association.user_id))
        verified=bool(recipient and recipient.enabled and recipient.access_revision==association.revision and recipient.email==association.business_email)
        result.append(dict(user_id=association.user_id,email=association.business_email,access_revision=association.revision,
            verified=verified,opted_in=bool(pref and pref.enabled),preference_revision=pref.revision if pref else 0,
            verification_revision=recipient.revision if recipient else 0))
    return result


def reconcile(session,actor=None):
    """Global policy lock is acquired before business locks by the shared transaction helper."""
    policy=session.get(ReminderPolicy,1)
    if not policy:raise EditError('Run the explicit reminder migration first.','migration',409)
    cfg=policy.configuration;today=local_today(cfg);wanted=set();due_keys=set();created=cancelled=0
    existing={r.identity:r for r in session.scalars(select(Notification))}
    for row in report_rows(session,today,cfg):
        if row['lifecycle']!='active':continue
        recipients=recipient_options(session,row['manufacturer_id']) or [dict(user_id=None,verified=False,opted_in=False)]
        dates=sorted({t['expiration'] for t in row['dates'] if t['expiration']})
        for expiration in dates:
            group=[t for t in row['dates'] if t['expiration']==expiration]
            confirmed=all(t['confirmed'] for t in group)
            products=sorted({p['name'] for t in group for p in t['products']})
            for interval in cfg['intervals']:
                if not interval['enabled']:continue
                exp=date.fromisoformat(expiration)
                try:
                    due=reminder_due(exp,interval)
                except (ValueError,OverflowError):
                    continue  # No invented schedule outside the supported calendar range.
                for recipient in recipients:
                    due_key=(row['id'],expiration,due,recipient['user_id'])
                    if due_key in due_keys:continue
                    due_keys.add(due_key)
                    snapshot=dict(manufacturer=row['manufacturer'],report=row['number'],products=products,
                        specification=', '.join(row['specifications']),expiration=expiration,tests=[{k:v for k,v in t.items() if k!='status'} for t in group],
                        report_revision=row['revision'],recipient=recipient,policy_revision=policy.revision,timezone=cfg['timezone'],
                        template_configuration=dict(templates=cfg['templates'],next_steps=cfg['next_steps'],timezone=cfg['timezone']))
                    key=fingerprint([row['manufacturer_id'],row['id'],expiration,interval,snapshot])
                    wanted.add(key)
                    reason='date_confirmation' if not confirmed else 'recipient_verification' if not recipient['verified'] else 'notification_opt_in' if not recipient['opted_in'] else 'live_delivery_disabled'
                    if key in existing:
                        prior=existing[key]
                        if prior.state=='cancelled' and prior.reason=='source_or_eligibility_changed':
                            prior.state='delivery_disabled' if reason=='live_delivery_disabled' else 'pending_review'
                            prior.reason=reason;prior.updated_at=now()
                            event(session,'eligibility_restored',{'state':'cancelled'},{'state':prior.state},'Source eligibility restored',actor,prior)
                        continue  # Staff cancellations remain tombstones; delivered history is immutable.
                    notice=Notification(identity=key,manufacturer_id=row['manufacturer_id'],report_id=row['id'],recipient_id=recipient['user_id'],
                        expiration_date=exp,scheduled_date=due,interval=interval['id'],state='delivery_disabled' if reason=='live_delivery_disabled' else 'pending_review',reason=reason,snapshot=snapshot)
                    session.add(notice);session.flush();existing[key]=notice;created+=1
                    event(session,'planned',{},dict(state=notice.state,scheduled_date=due.isoformat()),reason,actor,notice)
    for key,notice in existing.items():
        if key not in wanted and notice.state in (*ACTIVE,'failed'):
            before=dict(state=notice.state);notice.state='cancelled';notice.reason='source_or_eligibility_changed';notice.updated_at=now();cancelled+=1
            event(session,'cancelled',before,dict(state='cancelled'),notice.reason,actor,notice)
    session.flush()
    return dict(created=created,cancelled=cancelled,live_delivery=False)


def notice_payload(n,portal=False):
    base=dict(id=n.id,report_id=n.report_id,report=n.snapshot['report'],manufacturer_id=n.manufacturer_id,
        manufacturer=n.snapshot['manufacturer'],products=n.snapshot['products'],specification=n.snapshot['specification'],
        expiration=n.expiration_date.isoformat(),scheduled_date=n.scheduled_date.isoformat(),interval=n.interval,
        state=n.state,reason=n.reason,timezone=n.snapshot['timezone'],delivered_at=n.delivered_at.isoformat() if n.delivered_at else None)
    if not portal:base.update(recipient_id=n.recipient_id,recipient=n.snapshot['recipient'].get('email'),receipt=n.receipt)
    return base


def render_template(notice,configuration,language='en',today=None):
    if language not in ('en','es'):raise EditError('Unsupported template language.')
    configuration=notice.snapshot.get('template_configuration',configuration)
    today=today or local_today(configuration);days=(notice.expiration_date-today).days
    remaining=(f'{days} days remaining' if days>=0 else f'{-days} days elapsed') if language=='en' else (f'Quedan {days} días' if days>=0 else f'Han transcurrido {-days} días')
    values={k:str(notice.snapshot.get(k,'')) for k in TOKENS}
    values.update(products=', '.join(notice.snapshot['products']),time_remaining=remaining,next_steps=configuration['next_steps'][language])
    rendered={k:v.format_map(values) for k,v in configuration['templates'][language].items()}
    rendered['subject']=' '.join(rendered['subject'].splitlines())[:998]
    return rendered
