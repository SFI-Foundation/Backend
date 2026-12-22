"""Staff-only administrative edits and immutable history. No public registration."""
from datetime import datetime, time, timedelta, timezone, date
from flask import Blueprint, current_app, g, request
from sqlalchemy import select, func, or_, cast, String
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from __init__ import db
from api.sfi_manufacturers import local_only, confidential, staff_only
from api.sfi_imports import transaction
from model.user import User
from model.sfi_spec import SfiSpec
from model.sfi_manufacturer import Manufacturer, ProductModel, Variation, Classification
from model.sfi_record_management import RecordState, RecordAudit
from record_management import (CLASSES, ACTIONS, EditError, get, owner, key_for, state,
    archived, detail, image, values, text, impact, affected, audit)

management_api=Blueprint('sfi_record_management',__name__,url_prefix='/api/sfi/private/records')


@management_api.before_request
def guard():
    denied=local_only()
    if denied:return denied
    if current_app.config.get('SFI_RECORD_MANAGEMENT') is not True:return {'message':'Not found'},404
    if request.args:return {'message':'Use the authorized record interface.','code':'fields'},400
    if request.method not in ('GET','HEAD','OPTIONS') and (request.headers.get('Origin') not in (
        'http://localhost:4500','http://127.0.0.1:4500') or request.headers.get('X-Requested-With')!='XMLHttpRequest'):
        return {'message':'Use the authorized record interface.','code':'origin'},403


@management_api.after_request
def headers(response):
    response=confidential(response);response.headers['Referrer-Policy']='no-referrer';return response


@management_api.errorhandler(EditError)
def edit_error(e):return {'message':str(e),'code':e.code},e.status


@management_api.errorhandler(SQLAlchemyError)
def sql_error(_):
    db.session.rollback()
    return {'message':'The record changed or conflicts with an existing record. Reload current values; no changes were saved.','code':'conflict'},409


@management_api.get('')
@staff_only
def catalog():
    with Session(db.engine) as s:
        result={}
        for kind,cls in CLASSES.items():
            rows=s.scalars(select(cls).limit(3001)).all()
            if len(rows)>3000:raise EditError('Use a smaller catalog before editing.','limit',409)
            result[kind]=[image(s,kind,r) for r in rows]
        result['specifications']=[dict(id=r.id,number=r.spec_number) for r in s.scalars(select(SfiSpec).order_by(SfiSpec.spec_number))]
        result['staff']=[dict(id=r.id,name=r.name) for r in s.scalars(select(User).where(User._uid.in_(current_app.config['SFI_MANUFACTURER_STAFF_UIDS'])))]
        return result


@management_api.get('/<kind>/<key>')
@staff_only
def read(kind,key):
    with Session(db.engine) as s:return detail(s,kind,get(s,kind,key))


def payload(create=False):
    b=request.get_json(silent=True)
    required={'values','reason'} if create else {'revision','impact','affected_products','values','reason'}
    if not isinstance(b,dict) or set(b)!=required:raise EditError('Invalid editing request.','fields',400)
    b['reason']=text(b['reason'],'Change reason',2000,True)
    return b


def lock_owner(s,mid):
    if not s.scalar(select(Manufacturer).where(Manufacturer.id==mid).with_for_update()):raise EditError('Manufacturer not found.','not_found',404)


@management_api.post('/<kind>')
@staff_only
def create(kind):
    if kind not in CLASSES:raise EditError('Unknown record type.','not_found',404)
    b=payload(True)
    with transaction() as s:
        # Serialize duplicate checks within an organization on engines with row locks.
        raw=b['values']
        if kind!='manufacturers' and isinstance(raw,dict):
            parent,field={'enrollments':('manufacturers','manufacturer_id'),'reports':('manufacturers','manufacturer_id'),
                'products':('enrollments','enrollment_id'),'tests':('reports','report_id'),'associations':('products','product_id')}[kind]
            if type(raw.get(field)) is not int:raise EditError('Select a related record.')
            lock_owner(s,owner(s,parent,get(s,parent,raw[field])))
        v,extra=values(s,kind,raw)
        obj=CLASSES[kind](**v);s.add(obj);s.flush()
        if kind=='products':replace_lines(s,obj,extra)
        audit(s,kind,obj,{},'associate' if kind=='associations' else 'create',b['reason'],g.current_user.id,extra)
        return detail(s,kind,obj),201


def replace_lines(s,obj,extra):
    s.execute(__import__('sqlalchemy').delete(Variation).where(Variation.product_id==obj.id))
    s.execute(__import__('sqlalchemy').delete(Classification).where(Classification.product_id==obj.id))
    for field,kind in [('materials','material_or_variation'),('variations','variation')]:
        for value in extra.pop(field):s.add(Variation(product_id=obj.id,kind=kind,source_value=value))
    for value in extra.pop('classifications'):s.add(Classification(product_id=obj.id,source_value=value))
    s.flush()


def check_revision(s,kind,obj,b):
    saved=state(s,kind,key_for(kind,obj));revision=saved.revision if saved else 0
    if type(b['revision']) is not int or b['revision']!=revision or not isinstance(b['impact'],str) or b['impact']!=impact(s,kind,obj):
        raise EditError('This record or its related records changed. Reload current values before saving.','conflict',409)
    expected=[p['id'] for p in affected(s,kind,obj)]
    if not isinstance(b['affected_products'],list) or any(type(i) is not int for i in b['affected_products']) or b['affected_products']!=expected:
        raise EditError('Review and confirm all affected products before saving.','affected_products',422)


@management_api.patch('/reports/<key>/certification')
@staff_only
def certification(key):
    """Extend private report metadata; original extracted dates remain unchanged."""
    from certification_deadlines import validate_facts
    b=payload();facts=validate_facts(b['values'])
    with transaction() as s:
        obj=get(s,'reports',key);lock_owner(s,obj.manufacturer_id);obj=get(s,'reports',key,True)
        check_revision(s,'reports',obj,b)
        if archived(s,'reports',obj):raise EditError('Restore archived records first.','archived',409)
        before=image(s,'reports',obj)
        audit(s,'reports',obj,before,'update',b['reason'],g.current_user.id,{'certification':facts})
        return detail(s,'reports',obj)


@management_api.patch('/<kind>/<key>')
@staff_only
def update(kind,key):
    b=payload()
    with transaction() as s:
        obj=get(s,kind,key);lock_owner(s,owner(s,kind,obj));obj=get(s,kind,key,True)
        check_revision(s,kind,obj,b)
        if archived(s,kind,obj):raise EditError('Restore this record and its parents before editing.','archived',409)
        before=image(s,kind,obj);v,extra=values(s,kind,b['values'],obj)
        for field,value in v.items():setattr(obj,field,value)
        if kind=='products':replace_lines(s,obj,extra)
        s.flush();audit(s,kind,obj,before,'update',b['reason'],g.current_user.id,extra)
        return detail(s,kind,obj)


@management_api.post('/<kind>/<key>/<action>')
@staff_only
def archive(kind,key,action):
    if action not in ('archive','restore'):raise EditError('Unknown action.','not_found',404)
    b=payload()
    if b['values']!={}:raise EditError('Archive actions do not edit record fields.')
    with transaction() as s:
        obj=get(s,kind,key);lock_owner(s,owner(s,kind,obj));obj=get(s,kind,key,True)
        check_revision(s,kind,obj,b);before=image(s,kind,obj);saved=state(s,kind,key)
        if bool(saved and saved.archived)==(action=='archive'):raise EditError('Record already has that archive state.','conflict',409)
        if action=='restore' and kind!='manufacturers':
            if kind=='associations':
                from model.sfi_manufacturer import TestEvidence
                if owner(s,'products',s.get(ProductModel,obj.product_id))!=owner(s,'tests',s.get(TestEvidence,obj.test_id)):
                    raise EditError('Report associations cannot cross manufacturers.')
            # Ignore this row's own archive flag while checking parent restrictions.
            saved.archived=False
            if archived(s,kind,obj):raise EditError('Restore archived parents first.','archived',409)
        if action=='archive' and archived(s,kind,obj):raise EditError('Restore the parent before changing its child archive state.','archived',409)
        if not saved:
            saved=RecordState(record_type=kind,record_key=key,manufacturer_id=owner(s,kind,obj),revision=1,archived=False,details={});s.add(saved);s.flush()
            saved.revision=0
        saved.archived=action=='archive'
        audit(s,kind,obj,before,'disassociate' if kind=='associations' and action=='archive' else action,b['reason'],g.current_user.id)
        return detail(s,kind,obj)


@management_api.post('/history')
@staff_only
def history():
    b=request.get_json(silent=True)
    allowed={'manufacturer_id','record_type','record_key','action','actor_id','start','end','query','offset'}
    if not isinstance(b,dict) or set(b)-allowed:raise EditError('Invalid history filters.','fields',400)
    kind=b.get('record_type','');action=b.get('action','');query=b.get('query','');offset=b.get('offset',0)
    if kind not in ('',*CLASSES) or action not in ('',*ACTIONS) or not isinstance(query,str) or len(query)>200 or type(offset) is not int or not 0<=offset<=100000:raise EditError('Invalid history filters.','fields',400)
    statement=select(RecordAudit)
    for field in ('manufacturer_id','actor_id'):
        v=b.get(field)
        if v is not None:
            if type(v) is not int or v<1:raise EditError('Invalid history identifier.','fields',400)
            statement=statement.where(getattr(RecordAudit,field)==v)
    if kind:statement=statement.where(RecordAudit.record_type==kind)
    if b.get('record_key'):
        if not kind:raise EditError('Choose a record type.','fields',400)
        from record_management import identifier
        identifier(kind,b['record_key']);statement=statement.where(RecordAudit.record_key==str(b['record_key']))
    if action:statement=statement.where(RecordAudit.action==action)
    dates={}
    for field in ('start','end'):
        raw=b.get(field,'')
        if raw:
            try:
                if not isinstance(raw,str) or len(raw)!=10:raise ValueError()
                dates[field]=datetime.combine(date.fromisoformat(raw),time(),tzinfo=timezone.utc)
            except (ValueError,TypeError):raise EditError('Invalid history date range.','fields',400) from None
    if len(dates)==2 and dates['end']<dates['start']:raise EditError('End date must follow start date.','fields',400)
    if 'start' in dates:statement=statement.where(RecordAudit.at>=dates['start'])
    if 'end' in dates:
        if dates['end'].date()==date.max:
            statement=statement.where(RecordAudit.at<=dates['end'].replace(hour=23,minute=59,second=59,microsecond=999999))
        else:statement=statement.where(RecordAudit.at<dates['end']+timedelta(days=1))
    if query:
        term='%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        statement=statement.where(or_(RecordAudit.reason.ilike(term,escape='\\'),cast(RecordAudit.before,String).ilike(term,escape='\\'),cast(RecordAudit.after,String).ilike(term,escape='\\')))
    with Session(db.engine) as s:
        total=s.scalar(select(func.count()).select_from(statement.subquery()))
        rows=s.scalars(statement.order_by(RecordAudit.id.desc()).offset(offset).limit(25)).all()
        return dict(total=total,offset=offset,limit=25,items=[dict(id=r.id,manufacturer_id=r.manufacturer_id,
            record_type=r.record_type,record_key=r.record_key,action=r.action,actor_id=r.actor_id,
            actor=s.get(User,r.actor_id).name,at=r.at.replace(tzinfo=timezone.utc).isoformat(),revision=r.revision,
            before=r.before,after=r.after,reason=r.reason,source_refs=r.source_refs,import_id=r.import_id) for r in rows])
