"""Confidential read API: explicit local opt-in + existing auth + staff allowlist."""
import calendar
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import json
from functools import wraps
from flask import Blueprint, current_app, g, request, has_app_context
from sqlalchemy import select
from api.authorize import auth_required
from api.auth_utils import is_admin
from __init__ import db
from model.sfi_manufacturer import (Manufacturer, Enrollment, ProductModel, Classification,
    Variation, TestReport, TestEvidence, ProductTest, SourceDocument, SourceRow)

manufacturer_api = Blueprint('sfi_private_manufacturers', __name__, url_prefix='/api/sfi/private/manufacturers')


def enabled():
    return (current_app.config.get('SFI_PRIVATE_MANUFACTURERS') is True
        and current_app.config.get('SFI_RUNTIME') == 'local-development'
        and not current_app.config.get('IS_PRODUCTION', False))


@manufacturer_api.before_request
def local_only():
    if not enabled() or request.remote_addr not in ('127.0.0.1', '::1') or request.host.split(':')[0] not in ('localhost','127.0.0.1','[', '::1'):
        return {'error':'Not found'}, 404
    # Origin check also prevents cross-site reads via a forged local Host header.
    if request.headers.get('Origin') not in (None,'http://localhost:4500','http://127.0.0.1:4500'):
        return {'error':'Forbidden'}, 403


@manufacturer_api.after_request
def confidential(response):
    response.headers['Cache-Control'] = 'no-store, private'
    response.headers['Pragma'] = 'no-cache'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


def staff_only(fn):
    @auth_required()
    @wraps(fn)
    def wrapped(*args, **kwargs):
        user = g.current_user
        if user.uid not in current_app.config.get('SFI_MANUFACTURER_STAFF_UIDS', ()) or not is_admin(user):
            return {'error':'Forbidden', 'message':'Authorized SFI staff access required'},403
        return fn(*args,**kwargs)
    return wrapped


def status(expiration, today=None):
    today = today or date.today()
    if expiration is None:
        return 'Unknown date'
    if expiration < today:
        return 'Elapsed'
    if expiration == today:
        return 'Expires today'
    return 'Expiring soon' if expiration <= two_months(today, 2) else 'Future date'


def two_months(value, delta=-2):
    index=value.year*12+value.month-1+delta
    year, month=divmod(index,12); month+=1
    return value.replace(year=year,month=month,day=min(value.day,calendar.monthrange(year,month)[1]))


def reminder_due(expiration, interval):
    return two_months(expiration,-interval['amount']) if interval['unit']=='months' else expiration-timedelta(days=interval['amount'])


def reminder_dates(expiration):
    if not expiration:
        return []
    if has_app_context() and current_app.config.get('SFI_EXPIRATION_REMINDERS') is True:
        from model.sfi_expiration import ReminderPolicy
        policy=db.session.get(ReminderPolicy,1);rows=[];seen=set()
        for interval in policy.configuration['intervals']:
            if not interval['enabled']:continue
            try:due=reminder_due(expiration,interval)
            except (ValueError,OverflowError):continue
            if due in seen:continue
            seen.add(due)
            rows.append(dict(id=interval['id'],unit=interval['unit'],amount=interval['amount'],date=due.isoformat()))
        return rows
    return [{'label':label,'date':value.isoformat()} for label,value in (
        ('Two calendar months before',two_months(expiration)),
        ('Two weeks before',expiration-timedelta(days=14)),('Expiration date',expiration))]


def manufacturer_timezone():
    if current_app.config.get('SFI_EXPIRATION_REMINDERS') is True:
        from model.sfi_expiration import ReminderPolicy
        policy=db.session.get(ReminderPolicy,1)
        if policy:return policy.configuration['timezone']
    return current_app.config.get('SFI_MANUFACTURER_TIMEZONE','America/Los_Angeles')


def dashboard():
    timezone = manufacturer_timezone()
    today = datetime.now(ZoneInfo(timezone)).date()
    manufacturers=db.session.scalars(select(Manufacturer).order_by(Manufacturer.id)).all()
    enrollments={x.id:x for x in db.session.scalars(select(Enrollment))}
    products=db.session.scalars(select(ProductModel).order_by(ProductModel.id)).all()
    reports={x.id:x for x in db.session.scalars(select(TestReport))}
    tests=db.session.scalars(select(TestEvidence).order_by(TestEvidence.id)).all()
    associations=db.session.scalars(select(ProductTest)).all()
    product_names={p.id:p.name for p in products}
    report_products={}
    test_by_id={t.id:t for t in tests}
    for link in associations:
        if link.state=='source_stated':
            report_products.setdefault(test_by_id[link.test_id].report_id,set()).add(link.product_id)
    sources={x.id:x for x in db.session.scalars(select(SourceDocument))}
    rows=db.session.scalars(select(SourceRow)).all()
    if current_app.config.get('SFI_DOCUMENT_IMPORTS') is True:
        from model.sfi_import import ImportTestSource,ImportStage
        from types import SimpleNamespace
        seen={(r.document_id,r.table_index,r.row_index,r.test_id) for r in rows}
        for link in db.session.scalars(select(ImportTestSource)):
            key=(link.source_id,link.table_index,link.row_index,link.test_id)
            if key not in seen:
                rows.append(SimpleNamespace(document_id=link.source_id,table_index=link.table_index,row_index=link.row_index,test_id=link.test_id,
                    review=['Staff-reviewed import; original extraction and corrections retained in import history']))
                seen.add(key)
    test_payload=[]
    for test in tests:
        report=reports[test.report_id]
        evidence_rows=[r for r in rows if r.test_id==test.id]
        affected=sorted(report_products.get(report.id,set()))
        # Reminders for one date affect only models with a source-stated test
        # association on that report and date; other tests may expire separately.
        reminder_affected=sorted({a.product_id for a in associations
            if a.state=='source_stated' and test_by_id[a.test_id].report_id==report.id
            and test_by_id[a.test_id].expiration_date==test.expiration_date})
        test_payload.append(dict(id=test.id,report_id=report.id,report_number=report.number,
            laboratory=report.laboratory,manufacturer_id=report.manufacturer_id,
            test_type=test.test_type,description=test.description,current_date=test.current_date.isoformat() if test.current_date else None,
            expiration_date=test.expiration_date.isoformat() if test.expiration_date else None,
            current_date_raw=test.current_date_raw,expiration_raw=test.expiration_raw,
            status=status(test.expiration_date, today),date_state=test.date_state,result=test.result,
            shared=len(affected)>1,shared_models=[{'id':i,'name':product_names[i]} for i in affected],
            affected_models=[{'id':i,'name':product_names[i]} for i in reminder_affected],
            reminders=reminder_dates(test.expiration_date),review=sorted({v for r in evidence_rows for v in r.review}),
            sources=[{'document_id':r.document_id,'reference':sources[r.document_id].filename,'table':r.table_index+1,'row':r.row_index+1} for r in evidence_rows]))
    states={rid:[status(t.expiration_date, today) for t in tests if t.report_id==rid] for rid in reports}
    return dict(as_of=today.isoformat(),timezone=timezone,date_note='Date status only; test results, enrollment and certification are unconfirmed. Two-digit years require source confirmation.',
        overview={'manufacturers':len(manufacturers),'models':len(products),'reports':len(reports),
            'expiring_soon':sum(any(s in ('Expiring soon','Expires today') for s in values) for values in states.values()),
            'elapsed':sum('Elapsed' in values for values in states.values())},
        manufacturers=[{'id':m.id,'name':m.name} for m in manufacturers],
        products=[dict(id=p.id,name=p.name,description=p.description,identity_status=p.identity_status,
            enrollment_id=p.enrollment_id,
            manufacturer_id=enrollments[p.enrollment_id].manufacturer_id,specification=enrollments[p.enrollment_id].specification,
            enrollment_status=enrollments[p.enrollment_id].status,
            classifications=[c.source_value for c in db.session.scalars(select(Classification).filter_by(product_id=p.id))],
            variations=[v.source_value for v in db.session.scalars(select(Variation).filter_by(product_id=p.id))],
            associations=[{'test_id':a.test_id,'state':a.state,'basis':a.basis,'required_state':a.required_state} for a in associations if a.product_id==p.id],
            imported_at=p.imported_at.isoformat(),modified_at=p.modified_at.isoformat()) for p in products],
        tests=test_payload,unassociated_tests=[t.id for t in tests if not any(a.test_id==t.id and a.state=='source_stated' for a in associations)])


@manufacturer_api.get('')
@staff_only
def records():
    result={**dashboard(), "capabilities":{"document_imports":current_app.config.get("SFI_DOCUMENT_IMPORTS") is True,
        "record_management":current_app.config.get('SFI_RECORD_MANAGEMENT') is True}}
    if current_app.config.get('SFI_RECORD_MANAGEMENT') is True:
        from model.sfi_record_management import RecordState
        result['record_states']=[dict(record_type=s.record_type,record_key=s.record_key,revision=s.revision,
            archived=s.archived,details=s.details) for s in db.session.scalars(select(RecordState))]
    return result
