"""Validated edits over the existing graph; callers own the single transaction."""
from datetime import date
import json
import re
from sqlalchemy import select, delete, exists, and_
from model.sfi_manufacturer import (Manufacturer, Enrollment, ProductModel, TestReport,
    TestEvidence, ProductTest, Classification, Variation, SourceRow, SourceDocument)
from model.sfi_record_management import RecordState, RecordAudit
from model.sfi_import import ImportTestSource
from model.sfi_spec import SfiSpec
from manufacturer_import import digest
from manufacturer_review import json_text, row_value, material_values

CLASSES = dict(manufacturers=Manufacturer, enrollments=Enrollment, products=ProductModel,
               reports=TestReport, tests=TestEvidence, associations=ProductTest)
FIELDS = dict(manufacturers={'name','contact_name','email','phone','address','website'},
    enrollments={'manufacturer_id','specification','status'},
    products={'enrollment_id','name','description','identity_status','materials','variations','classifications'},
    reports={'manufacturer_id','number','laboratory','supersedes_id'},
    tests={'report_id','test_type','description','current_date','expiration_date','result','outcome_basis','review_status'},
    associations={'product_id','test_id','state','basis'})
ACTIONS = ('create','update','archive','restore','associate','disassociate','import_create','import_update')


class EditError(ValueError):
    def __init__(self, message, code='validation', status=422):
        super().__init__(message); self.code=code; self.status=status


def identifier(kind, key):
    if kind not in CLASSES: raise EditError('Unknown record type.', 'not_found', 404)
    pattern = r'[1-9]\d{0,9}:[1-9]\d{0,9}' if kind=='associations' else r'[1-9]\d{0,9}'
    if not re.fullmatch(pattern,str(key)): raise EditError('Invalid record identifier.', 'not_found',404)
    return tuple(map(int,str(key).split(':'))) if kind=='associations' else int(key)


def get(session, kind, key, lock=False):
    pk=identifier(kind,key); cls=CLASSES[kind]
    obj=session.get(cls,pk,with_for_update=lock)
    if not obj: raise EditError('Record not found.', 'not_found',404)
    return obj


def key_for(kind,obj):
    return f'{obj.product_id}:{obj.test_id}' if kind=='associations' else str(obj.id)


def owner(session, kind, obj):
    if kind=='manufacturers':return obj.id
    if kind in ('enrollments','reports'):return obj.manufacturer_id
    if kind=='products':return session.get(Enrollment,obj.enrollment_id).manufacturer_id
    if kind=='tests':return session.get(TestReport,obj.report_id).manufacturer_id
    return owner(session,'products',session.get(ProductModel,obj.product_id))


def state(session,kind,key):return session.get(RecordState,(kind,str(key)))


def archived(session,kind,obj):
    own=state(session,kind,key_for(kind,obj))
    if own and own.archived:return True
    mid=owner(session,kind,obj)
    if kind!='manufacturers':
        m=state(session,'manufacturers',mid)
        if m and m.archived:return True
    if kind=='products':return archived(session,'enrollments',session.get(Enrollment,obj.enrollment_id))
    if kind=='tests':return archived(session,'reports',session.get(TestReport,obj.report_id))
    if kind=='associations':return archived(session,'products',session.get(ProductModel,obj.product_id)) or archived(session,'tests',session.get(TestEvidence,obj.test_id))
    return False


def active_predicate(kind, column):
    from sqlalchemy import cast, String
    return ~exists(select(RecordState.record_key).where(RecordState.record_type==kind,
        RecordState.record_key==cast(column,String),RecordState.archived.is_(True)))


def source_refs(session,kind,obj):
    mid=owner(session,kind,obj)
    source_ids=session.scalars(select(SourceDocument.id).where(SourceDocument.manufacturer_id==mid)).all()
    query=select(SourceRow).where(SourceRow.document_id.in_(source_ids))
    test_ids=None
    if kind=='tests':test_ids=[obj.id]
    elif kind=='reports':test_ids=session.scalars(select(TestEvidence.id).where(TestEvidence.report_id==obj.id)).all()
    elif kind=='products':test_ids=session.scalars(select(ProductTest.test_id).where(ProductTest.product_id==obj.id)).all()
    elif kind=='associations':test_ids=[obj.test_id]
    if test_ids is not None:query=query.where(SourceRow.test_id.in_(test_ids))
    result=[dict(source_id=r.document_id,table=r.table_index+1,row=r.row_index+1,original_flags=r.review) for r in session.scalars(query)]
    links=select(ImportTestSource).where(ImportTestSource.source_id.in_(source_ids))
    if test_ids is not None:links=links.where(ImportTestSource.test_id.in_(test_ids))
    result.extend(dict(source_id=r.source_id,table=r.table_index+1,row=r.row_index+1,import_id=r.stage_id) for r in session.scalars(links))
    return result


def image(session,kind,obj):
    s=state(session,kind,key_for(kind,obj))
    result=json.loads(json_text(row_value(obj)))
    # SQLite returns UTC datetimes without tzinfo after reload. Normalize both
    # in-transaction and reloaded images so an immediate follow-up edit is valid.
    for field in ('imported_at','modified_at'):
        if result.get(field):result[field]=result[field].removesuffix('+00:00')
    result.update(key=key_for(kind,obj),record_type=kind,manufacturer_id=owner(session,kind,obj),
        revision=s.revision if s else 0,archived=bool(s and s.archived),effectively_archived=archived(session,kind,obj),details=s.details if s else {})
    if kind=='products':
        result['materials']=[r.source_value for r in session.scalars(select(Variation).where(Variation.product_id==obj.id,Variation.kind!='variation'))]
        result['variations']=[r.source_value for r in session.scalars(select(Variation).where(Variation.product_id==obj.id,Variation.kind=='variation'))]
        result['classifications']=session.scalars(select(Classification.source_value).where(Classification.product_id==obj.id)).all()
    return result


def affected(session,kind,obj):
    if kind not in ('reports','tests'):return []
    query=select(ProductModel).join(ProductTest,ProductTest.product_id==ProductModel.id).join(TestEvidence,TestEvidence.id==ProductTest.test_id)
    query=query.where(TestEvidence.report_id==obj.id) if kind=='reports' else query.where(TestEvidence.id==obj.id)
    return [dict(id=p.id,name=p.name) for p in session.scalars(query.distinct().order_by(ProductModel.id))]


def impact(session,kind,obj):
    # Any concurrent edit/import/association change invalidates an open detail form.
    mid=owner(session,kind,obj)
    graph={k:[image(session,k,r) for r in session.scalars(select(cls).order_by(*cls.__table__.primary_key.columns)) if owner(session,k,r)==mid] for k,cls in CLASSES.items()}
    return digest(graph)


def detail(session,kind,obj):
    refs=source_refs(session,kind,obj)
    coordinates={(r['source_id'],r['table']-1,r['row']-1) for r in refs}
    originals=[dict(source_id=r.document_id,table=r.table_index+1,row=r.row_index+1,cells=r.cells,flags=r.review)
        for r in session.scalars(select(SourceRow).where(SourceRow.document_id.in_({r['source_id'] for r in refs})))
        if (r.document_id,r.table_index,r.row_index) in coordinates]
    return {**image(session,kind,obj),'source_refs':refs,'original_source_rows':originals,
        'affected_products':affected(session,kind,obj),'impact':impact(session,kind,obj)}


def text(value,label,limit=2000,required=False):
    if not isinstance(value,str) or len(value)>limit or any(ord(c)<32 and c not in '\n\r\t' for c in value):raise EditError('Invalid '+label+'.')
    value=value.strip()
    if required and not value:raise EditError(label+' is required.')
    return value


def lines(value,label):
    if not isinstance(value,list) or len(value)>100:raise EditError('Invalid '+label+'.')
    result=[text(v,label,2000,True) for v in value]
    if len(set(v.casefold() for v in result))!=len(result):raise EditError('Duplicate '+label+'.','duplicate',409)
    return result


def related(session,kind,key):
    if type(key) is not int:raise EditError('Select a valid related record.')
    obj=get(session,kind,key)
    if archived(session,kind,obj):raise EditError('Restore archived related records first.','archived',409)
    return obj


def values(session,kind,data,obj=None):
    if not isinstance(data,dict) or set(data)!=FIELDS[kind]:raise EditError('Provide only the supported record fields.')
    v=dict(data);extra={}
    for k in ('manufacturer_id','enrollment_id','report_id','product_id','test_id'):
        if k in v:
            target={'manufacturer_id':'manufacturers','enrollment_id':'enrollments','report_id':'reports','product_id':'products','test_id':'tests'}[k]
            related(session,target,v[k])
            if obj and kind!='products' and getattr(obj,k)!=v[k]:raise EditError('Record ownership cannot be changed.')
    if kind=='manufacturers':
        v['name']=text(v['name'],'Company name',200,True)
        for k in ('contact_name','email','phone','address','website'):extra[k]=text(v.pop(k),k,500)
        if extra['email'] and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',extra['email']):raise EditError('Invalid email.')
        if extra['website'] and not re.fullmatch(r'https?://[^\s]+',extra['website']):raise EditError('Website must start with http:// or https://.')
        v['identity']=digest(v['name'].casefold())
        duplicates=select(Manufacturer).where(Manufacturer.identity==v['identity'])
    elif kind=='enrollments':
        v['specification']=text(v['specification'],'Specification',32,True)
        spec=session.scalar(select(SfiSpec).where(SfiSpec.spec_number==v['specification']).order_by(SfiSpec.id).limit(1))
        if not spec:raise EditError('Select an existing specification program.')
        if v['status'] not in ('unconfirmed','participating','inactive'):raise EditError('Invalid program status.')
        v['catalog_spec_id']=spec.id
        duplicates=select(Enrollment).where(Enrollment.manufacturer_id==v['manufacturer_id'],Enrollment.specification==v['specification'])
        if obj and obj.specification!=v['specification'] and session.scalar(select(ProductModel.id).where(ProductModel.enrollment_id==obj.id).limit(1)):raise EditError('A program with products cannot change specification. Add the program and explicitly move products.')
    elif kind=='products':
        v['name']=text(v['name'],'Model identifier',200,True);v['description']=text(v['description'],'Description',10000,True)
        if v['identity_status'] not in ('unconfirmed','confirmed'):raise EditError('Invalid identifier status.')
        if obj and owner(session,kind,obj)!=owner(session,'enrollments',session.get(Enrollment,v['enrollment_id'])):raise EditError('Products cannot move across manufacturers.')
        for k in ('materials','variations','classifications'):extra[k]=lines(v.pop(k),k)
        v['identity']=digest(v['description'])
        duplicates=select(ProductModel).where(ProductModel.enrollment_id==v['enrollment_id'])
    elif kind=='reports':
        v['number']=text(v['number'],'Report number',200,True);v['laboratory']=text(v['laboratory'],'Laboratory',500) or None
        supersedes=v.pop('supersedes_id');extra['supersedes_id']=supersedes
        if supersedes is not None:
            prior=related(session,'reports',supersedes)
            if prior.manufacturer_id!=v['manufacturer_id'] or obj and prior.id==obj.id:raise EditError('Invalid superseding report reference.')
            visited={obj.id} if obj else set();node=prior
            while node:
                if node.id in visited:raise EditError('Superseding report references cannot form a cycle.')
                visited.add(node.id);s=state(session,'reports',node.id);next_id=(s.details or {}).get('supersedes_id') if s else None
                node=session.get(TestReport,next_id) if next_id else None
        v['identity']=digest(v['number'])
        duplicates=select(TestReport).where(TestReport.manufacturer_id==v['manufacturer_id'])
    elif kind=='tests':
        v['test_type']=text(v['test_type'] if v['test_type'] is not None else '','Test type',2000) or None
        v['description']=text(v['description'],'Description',10000,True)
        extra['outcome_basis']=text(v.pop('outcome_basis'),'Outcome basis',2000)
        extra['review_status']=v.pop('review_status')
        extra['dates_reviewed']=True
        if extra['review_status'] not in ('needs_review','resolved'):raise EditError('Invalid interpretation review status.')
        for k in ('current_date','expiration_date'):
            raw=v[k]
            if raw=='':v[k]=None
            else:
                if not isinstance(raw,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',raw):raise EditError('Use an explicit YYYY-MM-DD date, or leave it unknown.')
                try:v[k]=date.fromisoformat(raw)
                except ValueError:raise EditError('Invalid calendar date.') from None
        if v['current_date'] and v['expiration_date'] and v['expiration_date']<=v['current_date']:raise EditError('Expiration must be after the test date.')
        if v['result'] not in ('unconfirmed','passed','failed','inconclusive'):raise EditError('Invalid test outcome.')
        if v['result']!='unconfirmed' and not extra['outcome_basis']:raise EditError('Explicit outcomes require a source or verification basis.')
        if extra['review_status']=='resolved' and (not v['current_date'] or not v['expiration_date'] or not v['test_type']):raise EditError('Uncertain dates or test types must remain marked for review.')
        v['date_state']='confirmed' if extra['review_status']=='resolved' else 'needs_review'
        # Raw extraction remains unchanged on manual correction. New manual records have no extracted strings.
        if not obj:v.update(current_date_raw=None,expiration_raw=None)
        v['identity']=obj.identity if obj else digest([v['test_type'],v['description'],str(v['current_date']),str(v['expiration_date'])])
        duplicates=select(TestEvidence).where(TestEvidence.report_id==v['report_id'])
    else:
        p=session.get(ProductModel,v['product_id']);t=session.get(TestEvidence,v['test_id'])
        if owner(session,'products',p)!=owner(session,'tests',t):raise EditError('Report associations cannot cross manufacturers.')
        if v['state'] not in ('source_stated','needs_review'):raise EditError('Invalid association state.')
        v['basis']=text(v['basis'],'Association basis',2000,True)
        if not obj and session.get(ProductTest,(v['product_id'],v['test_id'])):raise EditError('This association already exists; edit or restore it.','duplicate',409)
        duplicates=None
    if duplicates is not None:
        for old in session.scalars(duplicates):
            if obj and old.id==obj.id:continue
            same=(kind in ('manufacturers','enrollments') or kind=='products' and (old.name.strip().casefold()==v['name'].casefold() or old.description.strip().casefold()==v['description'].casefold()) or kind=='reports' and (old.number or '').strip().casefold()==v['number'].casefold() or kind=='tests' and old.test_type==v['test_type'] and old.description==v['description'] and old.current_date==v['current_date'] and old.expiration_date==v['expiration_date'])
            if same:raise EditError('A matching record already exists. Edit or restore it instead.','duplicate',409)
    return v,extra


def audit(session,kind,obj,before,action,reason,actor_id,extra=None,import_id=None):
    key=key_for(kind,obj);s=state(session,kind,key)
    if not s:
        s=RecordState(record_type=kind,record_key=key,manufacturer_id=owner(session,kind,obj),revision=0,archived=False,details={});session.add(s)
    s.revision+=1
    details={**(s.details or {}),**(extra or {})}
    aliases=list(details.get('aliases',[]))
    for field in ('name','description','number','test_type'):
        if field in before and before[field]!=getattr(obj,field,None):
            alias={field:before[field]}
            if alias not in aliases:aliases.append(alias)
    if aliases:details['aliases']=aliases
    s.details=details;session.flush()
    event=RecordAudit(manufacturer_id=owner(session,kind,obj),record_type=kind,record_key=key,action=action,
        actor_id=actor_id,revision=s.revision,before=before,after=image(session,kind,obj),reason=reason,
        source_refs=source_refs(session,kind,obj),import_id=import_id)
    session.add(event);session.flush()
    return event


def audit_import(session,stage,plan,snapshot,result,actor_id):
    """Extend the existing confirmation transaction, preserving its original ledger."""
    seen=set()
    for r in result['records']:
        kind=r['entity']
        if kind not in CLASSES or r['action'] not in ('created','updated'):continue
        key=f"{r['after']['product_id']}:{r['after']['test_id']}" if kind=='associations' else str(r['id'])
        # Multiple reviewed source rows may correct the same canonical record.
        # Record its first before-image and final after-image once per atomic import.
        if (kind,key) in seen:continue
        seen.add((kind,key))
        obj=get(session,kind,key);before=r['before'] or {}
        if before:
            saved=next((x for x in snapshot.get('sfi_record_states',[]) if x['record_type']==kind and x['record_key']==key),{})
            before={**before,'revision':saved.get('revision',0),'archived':saved.get('archived',False),'details':saved.get('details',{})}
            if kind=='products':
                variants=[v for v in snapshot['sfi_manufacturer_variations'] if v['product_id']==obj.id]
                before['materials']=[v['source_value'] for v in variants if v['kind']!='variation']
                before['variations']=[v['source_value'] for v in variants if v['kind']=='variation']
                before['classifications']=[v['source_value'] for v in snapshot['sfi_manufacturer_classifications'] if v['product_id']==obj.id]
        reasons=[row['resolution']['note'] for row in plan.get(kind,[]) if 'resolution' in row and row['resolution']['action']=='correct' and row['resolution']['target_id']==r.get('id')]
        reason='; '.join(filter(None,reasons)) or 'Staff-confirmed document import; reviewed proposal and original source retained in import history.'
        extra={'review_status':'needs_review','outcome_basis':'','dates_reviewed':False} if kind=='tests' else None
        audit(session,kind,obj,before,'import_create' if r['action']=='created' else 'import_update',reason,actor_id,extra,import_id=stage.id)
