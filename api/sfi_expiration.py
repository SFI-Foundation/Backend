"""Local staff planning and scoped manufacturer preferences. No delivery endpoint."""
from datetime import date
from flask import Blueprint, current_app, g, request
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from __init__ import db
from api.sfi_manufacturers import local_only, confidential, staff_only
from api.sfi_manufacturer_portal import approved
from api.sfi_imports import transaction
from model.user import User
from model.sfi_manufacturer_access import ManufacturerAccess
from model.sfi_manufacturer import now
from model.sfi_expiration import ReminderPolicy, NotificationPreference, NotificationRecipient, Notification, NotificationEvent
from record_management import EditError
from expiration_tracking import (STATES, ACTIVE, report_rows, local_today, validate_policy, recipient_options,
    notice_payload, event, render_template)

expiration_api=Blueprint('sfi_expiration',__name__,url_prefix='/api/sfi/private/expirations')


@expiration_api.before_request
def guard():
    refused=local_only()
    if refused:return refused
    if current_app.config.get('SFI_EXPIRATION_REMINDERS') is not True:return {'message':'Not found'},404
    if request.args:return {'message':'Use the private search form.','code':'fields'},400
    if request.method not in ('GET','HEAD','OPTIONS') and (request.headers.get('Origin') not in ('http://localhost:4500','http://127.0.0.1:4500') or request.headers.get('X-Requested-With')!='XMLHttpRequest'):
        return {'message':'Use the authorized interface.','code':'origin'},403


@expiration_api.after_request
def headers(response):
    response=confidential(response);response.headers['Referrer-Policy']='no-referrer';return response


@expiration_api.errorhandler(EditError)
def invalid(error):return {'message':str(error),'code':error.code},error.status


@expiration_api.errorhandler(SQLAlchemyError)
def conflict(error):
    db.session.rollback()
    return {'message':'The records changed. Reload and retry; no partial changes were saved.','code':'conflict'},409


def body(fields):
    value=request.get_json(silent=True)
    if not isinstance(value,dict) or set(value)!=set(fields):raise EditError('Invalid request fields.','fields',400)
    return value


def reason(value):
    if not isinstance(value,str) or not 1<=len(value.strip())<=1000:raise EditError('Provide a staff review reason.')
    return value.strip()


def revision(row,value):
    if type(value) is not int or value!=(row.revision if row else 0):raise EditError('Settings changed. Reload before saving.','conflict',409)


def filtered_reports(session,filters,mid=None):
    allowed={'manufacturer_id','program','query','start','end','status','offset'}
    if not isinstance(filters,dict) or set(filters)-allowed:raise EditError('Invalid expiration filters.','fields',400)
    query=filters.get('query','');program=filters.get('program','');status=filters.get('status','');offset=filters.get('offset',0)
    if not isinstance(query,str) or len(query)>200 or not isinstance(program,str) or len(program)>32 or status not in ('','upcoming','today','elapsed','needs_review','missing','archived','superseded','future') or type(offset) is not int or not 0<=offset<=100000:
        raise EditError('Invalid expiration filters.','fields',400)
    manufacturer=filters.get('manufacturer_id')
    if manufacturer is not None and (type(manufacturer) is not int or manufacturer<1):raise EditError('Invalid manufacturer.')
    limits={}
    for key in ('start','end'):
        raw=filters.get(key,'')
        if raw:
            try:
                if not isinstance(raw,str) or len(raw)!=10:raise ValueError()
                limits[key]=date.fromisoformat(raw).isoformat()
            except ValueError:raise EditError('Invalid date range.') from None
    if limits.get('start','')>limits.get('end','9999-12-31'):raise EditError('End date must follow start date.')
    policy=session.get(ReminderPolicy,1);today=local_today(policy.configuration)
    rows=report_rows(session,today,manufacturer_id=mid)
    manufacturers={r['manufacturer_id']:r['manufacturer'] for r in rows}
    programs=sorted({p for r in rows for p in r['specifications']})
    rows=[r for r in rows if (manufacturer is None or r['manufacturer_id']==manufacturer)
        and (not program or program in r['specifications'])
        and (not query or query.casefold() in ' '.join([r['manufacturer'],r['number'],*[p['name'] for p in r['products']]]).casefold())]
    if limits:rows=[r for r in rows if any(t['expiration'] and limits.get('start','0001-01-01')<=t['expiration']<=limits.get('end','9999-12-31') for t in r['dates'])]
    summary={key:sum((not r['dates'] and key=='missing') or any(t['status']==key for t in r['dates']) for r in rows if r['lifecycle']=='active') for key in ('upcoming','today','elapsed','needs_review','missing')}
    if status:rows=[r for r in rows if r['lifecycle']==status or r['lifecycle']=='active' and any(t['status']==status for t in r['dates']) or status=='missing' and not r['dates']]
    elif mid is not None:rows=[r for r in rows if r['lifecycle']=='active']
    rows.sort(key=lambda r:(min((t['expiration'] for t in r['dates'] if t['expiration']),default='9999-12-31'),r['id']))
    return dict(as_of=today.isoformat(),timezone=policy.configuration['timezone'],summary=summary,total=len(rows),offset=offset,limit=50,
        reports=rows[offset:offset+50],manufacturers=[dict(id=k,name=v) for k,v in manufacturers.items()],programs=programs,
        live_delivery=False,policy_provisional=True)


@expiration_api.get('')
@staff_only
def dashboard():
    with Session(db.engine) as s:return filtered_reports(s,{})


@expiration_api.post('/search')
@staff_only
def search():
    with Session(db.engine) as s:return filtered_reports(s,request.get_json(silent=True))


@expiration_api.get('/policy')
@staff_only
def policy():
    with Session(db.engine) as s:
        p=s.get(ReminderPolicy,1)
        return dict(revision=p.revision,configuration=p.configuration,live_delivery=False,policy_provisional=True)


@expiration_api.put('/policy')
@staff_only
def save_policy():
    b=body(('revision','configuration','reason'));why=reason(b['reason']);configuration=validate_policy(b['configuration'])
    with transaction() as s:
        p=s.get(ReminderPolicy,1);revision(p,b['revision']);before=p.configuration
        p.configuration=configuration;p.revision+=1
        event(s,'policy_updated',before,configuration,why,g.current_user.id)
    return {'saved':True,'live_delivery':False}


@expiration_api.post('/schedule')
@staff_only
def schedule():
    b=body(('reason',));why=reason(b['reason'])
    with transaction() as s:
        # Reconciliation runs once, before this transaction commits.
        event(s,'schedule_review',{}, {},why,g.current_user.id)
    return {'saved':True,'live_delivery':False}


@expiration_api.get('/recipients')
@staff_only
def recipients():
    with Session(db.engine) as s:
        result=[]
        for a in s.scalars(select(ManufacturerAccess).where(ManufacturerAccess.status=='approved')):
            option=next(v for v in recipient_options(s,a.manufacturer_id) if v['user_id']==a.user_id)
            r=s.get(NotificationRecipient,(a.manufacturer_id,a.user_id))
            result.append({**option,'manufacturer_id':a.manufacturer_id,'name':s.get(User,a.user_id).name,'uid':s.get(User,a.user_id).uid,
                'revision':r.revision if r else 0,'enabled':bool(r and r.enabled)})
        return {'recipients':result}


@expiration_api.put('/recipients/<int:user_id>')
@staff_only
def verify_recipient(user_id):
    b=body(('revision','access_revision','email','enabled','reason'));why=reason(b['reason'])
    if type(b['enabled']) is not bool or not isinstance(b['email'],str):raise EditError('Invalid recipient.')
    with transaction() as s:
        a=s.scalar(select(ManufacturerAccess).where(ManufacturerAccess.user_id==user_id))
        if not a or a.status!='approved':raise EditError('Approved account not found.','not_found',404)
        if type(b['access_revision']) is not int or b['access_revision']!=a.revision or b['email']!=a.business_email or '@' not in a.business_email or '\n' in a.business_email or '\r' in a.business_email:
            raise EditError('Verify the current approved business identity.','conflict',409)
        r=s.get(NotificationRecipient,(a.manufacturer_id,user_id));revision(r,b['revision'])
        before=dict(enabled=r.enabled,email=r.email) if r else {}
        if not r:
            r=NotificationRecipient(manufacturer_id=a.manufacturer_id,user_id=user_id,revision=0);s.add(r)
        r.email=a.business_email;r.access_revision=a.revision;r.verified_by=g.current_user.id;r.verified_at=now();r.enabled=b['enabled'];r.revision+=1
        event(s,'recipient_verified',before,dict(enabled=r.enabled,email=r.email),why,g.current_user.id,manufacturer=a.manufacturer_id)
    return {'saved':True,'live_delivery':False}


@expiration_api.post('/notifications/search')
@staff_only
def notifications():
    b=body(('state','manufacturer_id','query','offset'))
    if b['state'] not in ('',*STATES) or not isinstance(b['query'],str) or len(b['query'])>200 or type(b['offset']) is not int or not 0<=b['offset']<=100000 or (b['manufacturer_id'] is not None and (type(b['manufacturer_id']) is not int or b['manufacturer_id']<1)):
        raise EditError('Invalid notification filters.','fields',400)
    with Session(db.engine) as s:
        statement=select(Notification)
        if b['state']:statement=statement.where(Notification.state==b['state'])
        if b['manufacturer_id'] is not None:statement=statement.where(Notification.manufacturer_id==b['manufacturer_id'])
        rows=[notice_payload(n) for n in s.scalars(statement.order_by(Notification.scheduled_date,Notification.id))]
        if b['query']:rows=[r for r in rows if b['query'].casefold() in ' '.join(str(v) for v in r.values()).casefold()]
        return dict(items=rows[b['offset']:b['offset']+50],total=len(rows),offset=b['offset'],live_delivery=False)


@expiration_api.post('/notifications/<int:identifier>/cancel')
@staff_only
def cancel(identifier):
    b=body(('reason',));why=reason(b['reason'])
    with transaction() as s:
        n=s.get(Notification,identifier)
        if not n:raise EditError('Notification not found.','not_found',404)
        if n.state not in (*ACTIVE,'failed'):raise EditError('This notification cannot be cancelled.','conflict',409)
        before={'state':n.state};n.state='cancelled';n.reason='staff_cancelled';n.updated_at=now()
        event(s,'cancelled',before,{'state':n.state},why,g.current_user.id,n)
    return {'saved':True}


@expiration_api.get('/notifications/<int:identifier>/history')
@staff_only
def history(identifier):
    with Session(db.engine) as s:
        if not s.get(Notification,identifier):raise EditError('Notification not found.','not_found',404)
        return {'items':[dict(id=e.id,action=e.action,at=e.at.isoformat(),actor_id=e.actor_id,reason=e.reason,before=e.before,after=e.after)
            for e in s.scalars(select(NotificationEvent).where(NotificationEvent.notification_id==identifier).order_by(NotificationEvent.id))]}


@expiration_api.post('/notifications/<int:identifier>/preview')
@staff_only
def preview(identifier):
    b=body(('language',))
    with Session(db.engine) as s:
        n=s.get(Notification,identifier)
        if not n:raise EditError('Notification not found.','not_found',404)
        return {**render_template(n,s.get(ReminderPolicy,1).configuration,b['language']), 'live_delivery':False}


@expiration_api.get('/portal')
@approved
def portal():
    with Session(db.engine) as s:
        pref=s.get(NotificationPreference,(g.manufacturer_id,g.current_user.id))
        policy=s.get(ReminderPolicy,1)
        data=filtered_reports(s,{},g.manufacturer_id)
        # Other users' recipient addresses and notification choices never enter this projection.
        return {**data,'preference':dict(enabled=bool(pref and pref.enabled),revision=pref.revision if pref else 0),
            'intervals':policy.configuration['intervals'],
            'notifications':[notice_payload(n,True) for n in s.scalars(select(Notification).where(Notification.manufacturer_id==g.manufacturer_id,Notification.recipient_id==g.current_user.id).order_by(Notification.id.desc()).limit(100))]}


@expiration_api.patch('/portal/preferences')
@approved
def preference():
    b=body(('enabled','revision'))
    if type(b['enabled']) is not bool:raise EditError('Choose a notification preference.')
    with transaction() as s:
        a=s.scalar(select(ManufacturerAccess).where(ManufacturerAccess.user_id==g.current_user.id))
        if not a or a.status!='approved' or a.manufacturer_id!=g.manufacturer_id:raise EditError('Approved access changed.','access_required',403)
        from model.sfi_manufacturer import Manufacturer
        from record_management import archived
        if archived(s,'manufacturers',s.get(Manufacturer,g.manufacturer_id)):raise EditError('Approved access changed.','access_required',403)
        p=s.get(NotificationPreference,(g.manufacturer_id,g.current_user.id));revision(p,b['revision'])
        before={'enabled':bool(p and p.enabled)}
        if not p:p=NotificationPreference(manufacturer_id=g.manufacturer_id,user_id=g.current_user.id,revision=0);s.add(p)
        p.enabled=b['enabled'];p.revision+=1;p.updated_at=now()
        event(s,'preference_updated',before,{'enabled':p.enabled},'Account notification preference',g.current_user.id,manufacturer=g.manufacturer_id)
    return {'saved':True,'live_delivery':False}


@expiration_api.post('/history')
@staff_only
def all_history():
    b=body(('manufacturer_id','offset'))
    if type(b['offset']) is not int or not 0<=b['offset']<=100000 or b['manufacturer_id'] is not None and (type(b['manufacturer_id']) is not int or b['manufacturer_id']<1):
        raise EditError('Invalid history filters.','fields',400)
    with Session(db.engine) as s:
        q=select(NotificationEvent)
        if b['manufacturer_id'] is not None:q=q.where(NotificationEvent.manufacturer_id==b['manufacturer_id'])
        total=s.scalar(select(func.count()).select_from(q.subquery()))
        return {'total':total,'offset':b['offset'],'items':[dict(id=e.id,notification_id=e.notification_id,action=e.action,at=e.at.isoformat(),
            actor_id=e.actor_id,reason=e.reason,before=e.before,after=e.after) for e in s.scalars(q.order_by(NotificationEvent.id.desc()).offset(b['offset']).limit(25))]}
