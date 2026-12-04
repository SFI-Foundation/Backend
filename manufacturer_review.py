"""Review/compare/apply the existing Phase 2A importer graph, atomically."""
from collections import Counter
from copy import deepcopy
from datetime import date, datetime
import json
import re
from sqlalchemy import select, delete
from sqlalchemy.orm import Session
from manufacturer_import import (digest, import_document, source_identity, private_engine, date_value)
from model.sfi_manufacturer import (TABLES, Manufacturer, Enrollment, ProductModel, Classification,
    Variation, TestReport, TestEvidence, ProductTest, SourceDocument, SourceRow, upgrade)
from model.sfi_spec import SfiSpec

GROUPS = ('manufacturers','enrollments','products','reports','tests','associations')
CLASSES = dict(manufacturers=Manufacturer,enrollments=Enrollment,products=ProductModel,reports=TestReport,tests=TestEvidence)
MAX_ITEMS = 1000


class ReviewError(ValueError):
    pass


def json_text(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,default=lambda v:v.isoformat() if hasattr(v,'isoformat') else str(v))


def row_value(row):
    return {c.name:getattr(row,c.name) for c in row.__table__.columns}


def catalog_snapshot(session):
    result={}
    for cls in TABLES:
        records=session.scalars(select(cls).limit(3001)).all()
        if len(records)>3000:raise ReviewError('The local catalog exceeds the review comparison limit.')
        result[cls.__tablename__]=sorted([json.loads(json_text(row_value(r))) for r in records],key=lambda r:json_text(r))
    from flask import has_app_context, current_app
    if has_app_context() and current_app.config.get('SFI_RECORD_MANAGEMENT') is True:
        from model.sfi_record_management import RecordState
        states=[json.loads(json_text(row_value(r))) for r in session.scalars(select(RecordState).order_by(RecordState.record_type,RecordState.record_key))]
        if states:result['sfi_record_states']=states
    return result


def fingerprint(snapshot):
    return digest(snapshot)


def project(extracted, filename, sha):
    """Use the existing relational importer in a private in-memory scratch database.

    Its full source rules/merge provenance stay authoritative; no live domain writes.
    """
    try:name,spec=source_identity(filename)
    except ValueError:
        name=next((p.split(':',1)[1].strip() for p in extracted['paragraphs'] if re.match(r'^Manufacturer\s*:',p,re.I)), '')
        spec=next((p.split(':',1)[1].strip() for p in extracted['paragraphs'] if re.match(r'^(SFI Specification|Specification)\s*:',p,re.I)), '')
    safe_spec=spec if re.fullmatch(r'\d{1,3}\.\d{1,3}[A-Z]?(?:/\d{1,3})?',spec) else '1.1'
    engine=private_engine('sqlite://');SfiSpec.__table__.create(engine);upgrade(engine)
    try:
        with Session(engine) as session,session.begin():
            result=import_document(session,f'{name or "Unconfirmed manufacturer"} SFI {safe_spec} Test Reports on File.doc',sha,extracted)
            plan={g:[] for g in GROUPS}
            keys={g:{r.id:f'{g[0]}{r.id}' for r in session.scalars(select(cls))} for g,cls in CLASSES.items()}
            # Different prefixes for reports/enrollments; keys are unique within group.
            resolution=lambda:dict(action='new',target_id=None,note='',keep_existing=False)
            for r in session.scalars(select(Manufacturer)):
                plan['manufacturers'].append(dict(key=keys['manufacturers'][r.id],name=name,resolution=resolution()))
            for r in session.scalars(select(Enrollment)):
                plan['enrollments'].append(dict(key=keys['enrollments'][r.id],manufacturer=keys['manufacturers'][r.manufacturer_id],specification=spec,resolution=resolution()))
            for r in session.scalars(select(ProductModel)):
                plan['products'].append(dict(key=keys['products'][r.id],enrollment=keys['enrollments'][r.enrollment_id],name=r.name,description=r.description,
                    materials=[x.source_value for x in session.scalars(select(Variation).filter_by(product_id=r.id))],
                    classifications=[x.source_value for x in session.scalars(select(Classification).filter_by(product_id=r.id))],resolution=resolution()))
            for r in session.scalars(select(TestReport)):
                plan['reports'].append(dict(key=keys['reports'][r.id],manufacturer=keys['manufacturers'][r.manufacturer_id],number=r.number or '',unknown=False,resolution=resolution()))
            for r in session.scalars(select(TestEvidence)):
                plan['tests'].append(dict(key=keys['tests'][r.id],report=keys['reports'][r.report_id],test_type=r.test_type or '',description=r.description,
                    current_raw=r.current_date_raw or '',expiration_raw=r.expiration_raw or '',accept_unknown=False,resolution=resolution()))
            for i,r in enumerate(session.scalars(select(ProductTest))):
                plan['associations'].append(dict(key=f'a{i+1}',product=keys['products'][r.product_id],test=keys['tests'][r.test_id],
                    state=r.state,basis=r.basis,confirmed=False))
            rows=[dict(table=r.table_index,row=r.row_index,cells=r.cells,review=r.review,test=keys['tests'].get(r.test_id)) for r in session.scalars(select(SourceRow))]
            for test in plan['tests']:
                test['source_refs']=[f"{r['table']+1}:{r['row']+1}" for r in rows if r.get('test')==test['key']]
            plan['accept_source_flags']=False
            plan['document_resolution']='new'
            return plan,rows
    finally:engine.dispose()


FIELDS={
 'manufacturers':{'key','name','resolution'},
 'enrollments':{'key','manufacturer','specification','resolution'},
 'products':{'key','enrollment','name','description','materials','classifications','resolution'},
 'reports':{'key','manufacturer','number','unknown','resolution'},
 'tests':{'key','report','test_type','description','current_raw','expiration_raw','accept_unknown','source_refs','resolution'},
 'associations':{'key','product','test','state','basis','confirmed'}}


def shape(plan):
    if not isinstance(plan,dict) or set(plan)!=set(GROUPS)|{'accept_source_flags','document_resolution'}:
        raise ReviewError('Unsupported review structure. Reload the review before saving.')
    if type(plan['accept_source_flags']) is not bool or plan['document_resolution'] not in ('new','link'):
        raise ReviewError('Invalid source review decision.')
    if len(json_text(plan).encode())>1024*1024:raise ReviewError('The review exceeds the 1 MB editing limit.')
    for group in GROUPS:
        rows=plan[group]
        if not isinstance(rows,list) or len(rows)>MAX_ITEMS:raise ReviewError('The review contains too many records.')
        seen=set()
        for row in rows:
            if not isinstance(row,dict) or set(row)!=FIELDS[group]:raise ReviewError('Unsupported record fields.')
            key=row['key']
            if not isinstance(key,str) or not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]{0,63}',key) or key in seen:raise ReviewError('Record references must be unique.')
            seen.add(key)
            for field,value in row.items():
                if field=='resolution':
                    if not isinstance(value,dict) or set(value)!={'action','target_id','note','keep_existing'}:raise ReviewError('Invalid duplicate resolution.')
                    if value['action'] not in ('new','link','correct','unresolved') or (value['target_id'] is not None and (type(value['target_id']) is not int or value['target_id']<1)) or type(value['keep_existing']) is not bool or not isinstance(value['note'],str) or len(value['note'])>2000:
                        raise ReviewError('Invalid duplicate resolution values.')
                elif field in ('materials','classifications','source_refs'):
                    if not isinstance(value,list) or len(value)>100 or any(not isinstance(x,str) or len(x)>10000 for x in value):raise ReviewError('Invalid material or classification lines.')
                elif field in ('unknown','accept_unknown','confirmed'):
                    if type(value) is not bool:raise ReviewError('Invalid interpretation decision.')
                elif not isinstance(value,str) or len(value)>10000 or any(ord(c)<32 and c not in '\n\t\r' for c in value):raise ReviewError('Invalid or oversized text field.')
    if len(plan['manufacturers'])!=1 or not plan['enrollments'] or not plan['tests']:raise ReviewError('At least one manufacturer, program and test is required.')
    return deepcopy(plan)


def candidates(plan,snapshot):
    """Comparisons use the saved server snapshot, never client-supplied records."""
    catalog={g:snapshot[cls.__tablename__] for g,cls in CLASSES.items()}
    output={g:{} for g in CLASSES}
    def parent_ids(group,key):
        row=next((r for r in plan[group] if r['key']==key),None)
        if not row:return set()
        resolution=row['resolution']
        if resolution['action'] in ('link','correct') and resolution['target_id']:return {resolution['target_id']}
        return {x['id'] for x in output[group].get(key,[])}
    for group in CLASSES:
        for row in plan[group]:
            found=[]
            for old in catalog[group]:
                if group=='manufacturers':match=old['name'].strip().casefold()==row['name'].strip().casefold()
                elif group=='enrollments':match=old['manufacturer_id'] in parent_ids('manufacturers',row['manufacturer']) and old['specification']==row['specification']
                elif group=='products':match=old['enrollment_id'] in parent_ids('enrollments',row['enrollment']) and (old['name'].casefold()==row['name'].strip().casefold() or old['description']==row['description'])
                elif group=='reports':match=old['manufacturer_id'] in parent_ids('manufacturers',row['manufacturer']) and (old['number'] or '').strip().casefold()==row['number'].strip().casefold()
                else:match=old['report_id'] in parent_ids('reports',row['report']) and (old['description']==row['description'] or bool(row['test_type']) and (old['test_type'] or '').casefold()==row['test_type'].casefold())
                # A manual rename/correction remains discoverable by its former source
                # values. Aliases are server-owned; imports cannot silently recreate it.
                state=next((s for s in snapshot.get('sfi_record_states',[]) if s['record_type']==group and s['record_key']==str(old['id'])),None)
                if not match and state:
                    aliases=state['details'].get('aliases',[])
                    parent_ok=(group=='manufacturers' or group=='enrollments' and old['manufacturer_id'] in parent_ids('manufacturers',row['manufacturer']) or group=='products' and old['enrollment_id'] in parent_ids('enrollments',row['enrollment']) or group=='reports' and old['manufacturer_id'] in parent_ids('manufacturers',row['manufacturer']) or group=='tests' and old['report_id'] in parent_ids('reports',row['report']))
                    match=parent_ok and any(any(field in row and isinstance(value,str) and value.strip().casefold()==row[field].strip().casefold() for field,value in alias.items()) for alias in aliases)
                if match:found.append(old)
            output[group][row['key']]=found
    return output,catalog


def material_values(snapshot,product_id):
    return ([r['source_value'] for r in snapshot['sfi_manufacturer_variations'] if r['product_id']==product_id],
            [r['source_value'] for r in snapshot['sfi_manufacturer_classifications'] if r['product_id']==product_id])


def differences(group,row,old,snapshot):
    fields={'manufacturers':['name'],'enrollments':['specification'],'products':['name','description'],'reports':['number'],
        'tests':['test_type','description','current_raw','expiration_raw']}[group]
    aliases={'current_raw':'current_date_raw','expiration_raw':'expiration_raw'}
    diff=[f for f in fields if (old.get(aliases.get(f,f)) or '')!=row[f]]
    if group=='products':
        materials,classes=material_values(snapshot,old['id'])
        if set(materials)!=set(row['materials']):diff.append('materials')
        if set(classes)!=set(row['classifications']):diff.append('classifications')
    return diff


def validate_review(plan,snapshot,source_rows,source_duplicate=False):
    shape(plan);issues=[];flags=[];matches,catalog=candidates(plan,snapshot)
    def issue(group,key,message):issues.append(dict(group=group,key=key,message=message))
    groups={g:{r['key']:r for r in plan[g]} for g in GROUPS}
    states={(s['record_type'],s['record_key']):s for s in snapshot.get('sfi_record_states',[])}
    def inactive(group,old):
        if states.get((group,str(old['id'])),{}).get('archived'):return True
        parent={'enrollments':('manufacturers','manufacturer_id'),'products':('enrollments','enrollment_id'),'reports':('manufacturers','manufacturer_id'),'tests':('reports','report_id')}.get(group)
        if parent:
            item=next((r for r in catalog[parent[0]] if r['id']==old[parent[1]]),None)
            return item is None or inactive(parent[0],item)
        return False
    if source_duplicate and plan['document_resolution']!='link':issue('document','source','Identical source already exists. Explicitly link to that source; no duplicate source will be created.')
    for group,rows in groups.items():
        signatures=set()
        for key,row in rows.items():
            if group in CLASSES and row['resolution']['action']=='new':
                fields={'manufacturers':['name'],'enrollments':['manufacturer','specification'],'products':['enrollment','description'],'reports':['manufacturer','number'],'tests':['report','description','current_raw','expiration_raw']}[group]
                signature=tuple(row[f].strip().casefold() for f in fields)
                if signature in signatures:issue(group,key,'This proposal repeats another new record in the same file. Resolve the duplicate before confirming.')
                signatures.add(signature)
            for field,parent in [('manufacturer','manufacturers'),('enrollment','enrollments'),('report','reports'),('product','products'),('test','tests')]:
                if field in row and row[field] not in groups[parent]:issue(group,key,'Choose a valid '+field+' reference.')
            if group=='manufacturers' and not row['name'].strip():issue(group,key,'Manufacturer name is required.')
            if group=='enrollments' and not re.fullmatch(r'\d{1,3}\.\d{1,3}[A-Z]?(?:/[1-9]\d{0,2})?',row['specification']):issue(group,key,'Enter a valid specification program, such as 1.1.')
            if group=='products' and (not row['name'].strip() or not row['description'].strip()):issue(group,key,'Product name and description are required.')
            if group=='reports' and not row['number'].strip() and not row['unknown']:issue(group,key,'Enter a report number or explicitly keep it unknown.')
            if group=='tests':
                coordinates={f"{r['table']+1}:{r['row']+1}" for r in source_rows}
                if not row['source_refs'] or any(ref not in coordinates for ref in row['source_refs']):issue(group,key,'Choose at least one valid original table:row source reference.')
                a,sa=date_value(row['current_raw']);b,sb=date_value(row['expiration_raw'])
                needs=sa!='source_stated' or sb!='source_stated' or not row['test_type'].strip() or a and b and b<=a
                if not row['description'].strip():issue(group,key,'Test description is required.')
                if needs:
                    flags.append(dict(group=group,key=key,message='Missing, ambiguous, two-digit-year or out-of-order dates/test type remain unconfirmed.'))
                    if not row['accept_unknown']:issue(group,key,'Correct the dates/type, or explicitly retain the unresolved interpretation.')
            if group=='associations':
                product=groups['products'].get(row['product']);test=groups['tests'].get(row['test'])
                if product and test:
                    pk=product['resolution']['target_id'];tk=test['resolution']['target_id']
                    if pk and tk and states.get(('associations',f'{pk}:{tk}'),{}).get('archived'):
                        issue(group,key,'This association is archived. Restore it explicitly before using it in an import.')
                if row['state'] not in ('source_stated','needs_review') or not row['basis'].strip():issue(group,key,'Coverage requires a source basis and a valid state.')
                if row['state']=='source_stated' and not row['confirmed']:issue(group,key,'Explicitly confirm this product/test coverage, or leave it needing review.')
                continue
            resolution=row['resolution'];action=resolution['action'];old=None
            if action=='unresolved':issue(group,key,'Choose how to resolve the duplicate candidate.')
            if action in ('link','correct'):
                old=next((x for x in catalog[group] if x['id']==resolution['target_id']),None)
                if not old:issue(group,key,'The selected existing record is unavailable.')
                else:
                    if inactive(group,old):issue(group,key,'This record or its parent is archived. Restore it in Manufacturer Dashboard before importing changes.')
                    parent_map={'enrollments':('manufacturers','manufacturer','manufacturer_id'),'products':('enrollments','enrollment','enrollment_id'),'reports':('manufacturers','manufacturer','manufacturer_id'),'tests':('reports','report','report_id')}
                    if group in parent_map:
                        parent_group,parent_field,id_field=parent_map[group]
                        parent=groups[parent_group].get(row[parent_field])
                        if parent and (parent['resolution']['action'] not in ('link','correct') or parent['resolution']['target_id']!=old[id_field]):issue(group,key,'The existing record belongs to a different or unresolved manufacturer, program or report.')
                    for other in matches[group].get(key,[]):
                        if action=='correct' and other['id']!=old['id']:
                            collision=(group in ('manufacturers','enrollments') or group=='products' and other['description']==row['description'] or group=='reports' and (other['number'] or '').strip().casefold()==row['number'].strip().casefold() or group=='tests' and other['identity']==digest([row['description'],row['current_raw'],row['expiration_raw']]))
                            if collision:issue(group,key,'This correction collides with another canonical record. Explicitly link the matching record instead.')
                    diff=differences(group,row,old,snapshot)
                    if action=='link' and diff and not resolution['keep_existing']:issue(group,key,'Values differ ('+', '.join(diff)+'). Explicitly keep existing values or authorize a correction.')
                    if action=='correct' and not resolution['note'].strip():issue(group,key,'An authorized correction requires a reason.')
            if action=='new' and matches[group].get(key):
                if not resolution['note'].strip():issue(group,key,'A similar record exists. Link/correct it, or explain why this is genuinely new.')
                # Canonically identical records cannot be recreated even with an explanation.
                for existing in matches[group][key]:
                    same=(group in ('manufacturers','enrollments') or group=='products' and existing['description']==row['description'] or group=='reports' and (existing['number'] or '').strip().casefold()==row['number'].strip().casefold() or group=='tests' and existing['identity']==digest([row['description'],row['current_raw'],row['expiration_raw']]))
                    aliases=states.get((group,str(existing['id'])),{}).get('details',{}).get('aliases',[])
                    same=same or any(any(field in row and isinstance(value,str) and value.strip().casefold()==row[field].strip().casefold() for field,value in a.items()) for a in aliases)
                    if same:issue(group,key,'An identical canonical record exists. Link to it or authorize a correction.');break
    original_flags=sum(bool(r['review']) for r in source_rows)
    if original_flags and not plan['accept_source_flags']:issue('document','source','Acknowledge the retained source/interpretation flags before confirming.')
    return dict(issues=issues,flags=flags,source_flagged_rows=original_flags,candidates=matches,catalog=catalog,
        summary=dict(manufacturers=len(plan['manufacturers']),products=len(plan['products']),reports=len(plan['reports']),
            duplicate_candidates=sum(bool(v) for group in matches.values() for v in group.values()),flagged_items=original_flags+len(flags)))


def initial_decisions(plan,snapshot):
    matches,_=candidates(plan,snapshot)
    for group in CLASSES:
        for row in plan[group]:
            possible=matches[group][row['key']]
            if possible:row['resolution'].update(action='unresolved',target_id=possible[0]['id'])
    # Every source-stated association still requires explicit staff coverage review.
    return plan


def apply_review(session,stage,plan,snapshot,source_rows):
    """Caller holds the database write lock and owns the single transaction."""
    source=session.scalar(select(SourceDocument).filter_by(sha256=stage.sha256))
    validation=validate_review(plan,snapshot,source_rows,bool(source))
    if validation['issues']:raise ReviewError('Resolve the validation indicators before confirming.')
    totals=Counter(created=0,linked=0,updated=0,unchanged=0);applied=[];mapped={g:{} for g in GROUPS}
    def record(group,action,obj,before=None):
        totals[action]+=1;applied.append(dict(entity=group,action=action,id=getattr(obj,'id',None),before=before,after=json.loads(json_text(row_value(obj)))))
    for group in CLASSES:
        cls=CLASSES[group]
        for row in plan[group]:
            decision=row['resolution'];action=decision['action'];old=session.get(cls,decision['target_id']) if action in ('link','correct') else None
            before=json.loads(json_text(row_value(old))) if old else None
            if group=='manufacturers':values=dict(name=row['name'].strip(),identity=digest(row['name'].strip().casefold()))
            elif group=='enrollments':
                mid=mapped['manufacturers'][row['manufacturer']].id
                catalog=session.scalar(select(SfiSpec).filter_by(spec_number=row['specification']).order_by(SfiSpec.id).limit(1))
                values=dict(manufacturer_id=mid,specification=row['specification'],catalog_spec_id=catalog.id if catalog else None)
            elif group=='products':values=dict(enrollment_id=mapped['enrollments'][row['enrollment']].id,name=row['name'].strip(),description=row['description'],identity=digest(row['description']))
            elif group=='reports':values=dict(manufacturer_id=mapped['manufacturers'][row['manufacturer']].id,number=row['number'].strip() or None,identity=digest(row['number'].strip() if row['number'].strip() else [stage.sha256,row['key']]))
            else:
                current,cs=date_value(row['current_raw']);expires,es=date_value(row['expiration_raw'])
                values=dict(report_id=mapped['reports'][row['report']].id,test_type=row['test_type'].strip() or None,description=row['description'],current_date_raw=row['current_raw'],expiration_raw=row['expiration_raw'],
                    current_date=current,expiration_date=expires,date_state='source_stated' if cs==es=='source_stated' and not(expires and current and expires<=current) and row['test_type'].strip() else 'needs_review',identity=digest([row['description'],row['current_raw'],row['expiration_raw']]))
                from flask import has_app_context, current_app
                if has_app_context() and current_app.config.get('SFI_RECORD_MANAGEMENT') is True:
                    values['result']='unconfirmed'
            if old:
                for field in ('manufacturer_id','enrollment_id','report_id'):
                    if field in values and getattr(old,field)!=values[field]:raise ReviewError('An existing record cannot be linked across a different manufacturer, program or report.')
                if action=='correct':
                    if group=='products':before['materials'],before['classifications']=material_values(snapshot,old.id)
                    for field,value in values.items():setattr(old,field,value)
                    obj=old;session.flush();record(group,'updated',obj,before)
                else:obj=old;record(group,'linked',obj)
            else:
                obj=cls(**values);session.add(obj);session.flush();record(group,'created',obj)
            mapped[group][row['key']]=obj
            if group=='products' and (not old or action=='correct'):
                # Replacement is limited to an explicitly authorized import correction.
                if old:
                    session.execute(delete(Variation).where(Variation.product_id==obj.id));session.execute(delete(Classification).where(Classification.product_id==obj.id))
                for value in dict.fromkeys(row['materials']):
                    if value.strip():session.add(Variation(product_id=obj.id,kind='material_or_variation',source_value=value))
                for value in dict.fromkeys(row['classifications']):
                    if value.strip():session.add(Classification(product_id=obj.id,source_value=value))
    for row in plan['associations']:
        product=mapped['products'][row['product']];test=mapped['tests'][row['test']]
        program=session.get(Enrollment,product.enrollment_id);report=session.get(TestReport,test.report_id)
        if program.manufacturer_id!=report.manufacturer_id:raise ReviewError('Product coverage cannot cross manufacturers.')
        old=session.get(ProductTest,(product.id,test.id))
        if old:
            # Existing coverage is never silently upgraded or rewritten by a new source.
            if old.state!=row['state'] or old.basis!=row['basis']:
                if not row['confirmed']:raise ReviewError('Changing existing product coverage requires explicit confirmation.')
                before=json.loads(json_text(row_value(old)));old.state=row['state'];old.basis=row['basis'];session.flush();record('associations','updated',old,before)
            else:record('associations','unchanged',old)
        else:
            obj=ProductTest(product_id=product.id,test_id=test.id,state=row['state'],basis=row['basis']);session.add(obj);session.flush();record('associations','created',obj)
    manufacturer=mapped['manufacturers'][plan['manufacturers'][0]['key']]
    if source:
        if source.manufacturer_id!=manufacturer.id:raise ReviewError('The existing source belongs to another manufacturer.')
        record('sources','unchanged',source)
    else:
        source=SourceDocument(sha256=stage.sha256,filename=stage.filename,manufacturer_id=manufacturer.id,extraction=stage.extraction);session.add(source);session.flush();record('sources','created',source)
        for row in source_rows:
            key=row.get('test');test=mapped['tests'].get(key)
            session.add(SourceRow(document_id=source.id,table_index=row['table'],row_index=row['row'],cells=row['cells'],test_id=test.id if test else None,
                review=[*row['review'],'Staff-reviewed import; original values and corrections retained in private import history']))
    from model.sfi_import import ImportTestSource
    source_links=set()
    for row in plan['tests']:
        for ref in set(row['source_refs']):
            if (mapped['tests'][row['key']].id,ref) in source_links:continue
            source_links.add((mapped['tests'][row['key']].id,ref))
            table_index,row_index=[int(x)-1 for x in ref.split(':')]
            session.add(ImportTestSource(stage_id=stage.id,test_id=mapped['tests'][row['key']].id,source_id=source.id,table_index=table_index,row_index=row_index))
    session.flush()
    return dict(**dict(totals),flagged_items=validation['summary']['flagged_items'],source_id=source.id,records=applied)
