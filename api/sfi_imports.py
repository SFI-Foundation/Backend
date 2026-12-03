"""Local staff-only upload/review/commit. Private payloads never enter logs/URLs."""
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
import io
import json
import os
import re
import threading
import tempfile
import subprocess
import sys
import uuid
import zipfile
from flask import Blueprint, current_app, g, request, send_file
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.exceptions import RequestEntityTooLarge
from __init__ import db
from api.sfi_manufacturers import local_only, confidential, staff_only
from manufacturer_import import private_path, digest, date_value
from manufacturer_documents import validate, extract_word, DocumentError, MAX_UPLOAD
from manufacturer_review import (ReviewError, json_text, project, shape, initial_decisions, catalog_snapshot,
    fingerprint, validate_review, apply_review, material_values)
from model.sfi_import import ImportStage, ImportReviewEvent
from model.sfi_manufacturer import SourceDocument, now
from model.user import User

imports_api=Blueprint('sfi_private_imports',__name__,url_prefix='/api/sfi/private/imports')
PROCESS_SLOTS=threading.BoundedSemaphore(2)
LEASE_SECONDS=45


@imports_api.before_request
def guard():
    refused=local_only()
    if refused:return refused
    if current_app.config.get('SFI_DOCUMENT_IMPORTS') is not True:return {'message':'Not found'},404
    if request.method not in ('GET','HEAD','OPTIONS') and request.headers.get('X-Requested-With')!='XMLHttpRequest':
        return {'message':'Use the authorized import interface.'},403


@imports_api.after_request
def headers(response):
    response=confidential(response)
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Content-Security-Policy']="default-src 'none'; frame-ancestors 'none'"
    return response


@imports_api.errorhandler(Exception)
def fixed_error(error):
    # SQL/converter/parser exceptions may contain confidential values. No traceback/log.
    if isinstance(error,RequestEntityTooLarge):return {'message':'Choose a Word file up to 8 MB.'},413
    if isinstance(error,(DocumentError,ReviewError)):return {'message':str(error)},422
    if isinstance(error,(IntegrityError,OperationalError)):return {'message':'The records changed or another import is writing. Refresh comparisons and retry; no partial import was saved.'},409
    return {'message':'The import could not be completed. Your saved review remains available.'},500


@contextmanager
def transaction():
    with db.engine.connect() as connection:
        if connection.dialect.name=='sqlite':connection.exec_driver_sql('BEGIN IMMEDIATE')
        else:connection.begin()
        with Session(bind=connection,join_transaction_mode='control_fully') as session:
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback();raise


def owned(session,identifier):
    stage=session.scalar(select(ImportStage).where(ImportStage.id==identifier,ImportStage.owner_id==g.current_user.id).with_for_update())
    return stage


def event(session,stage,action,changes=None):
    session.add(ImportReviewEvent(stage_id=stage.id,actor_id=g.current_user.id,revision=stage.revision,action=action,changes=json_text(changes or {})))
    stage.modified_at=now()


def revision(stage,data):
    return isinstance(data,dict) and type(data.get('revision')) is int and data['revision']==stage.revision


def storage():
    return private_path(current_app.config['SFI_IMPORT_DIRECTORY'],directory=True)


def meta(stage,session):
    owner=session.get(User,stage.owner_id)
    flagged=0
    if stage.source_rows:flagged+=sum(bool(r['review']) for r in json.loads(stage.source_rows))
    if stage.review_plan:
        for test in json.loads(stage.review_plan)['tests']:
            a,sa=date_value(test['current_raw']);b,sb=date_value(test['expiration_raw'])
            flagged+=int(sa!='source_stated' or sb!='source_stated' or not test['test_type'] or bool(a and b and b<=a))
    utc=lambda value:value.replace(tzinfo=timezone.utc).isoformat() if value else None
    return dict(id=stage.id,filename=stage.filename,flagged_items=flagged,status=stage.status,revision=stage.revision,
        created_at=utc(stage.created_at),modified_at=utc(stage.modified_at),staff=owner.name if owner else 'Staff',
        processing_started=utc(stage.processing_started),error=stage.error,
        result=json.loads(stage.result) if stage.result else None)


def details(stage,session):
    result=meta(stage,session)
    if stage.review_plan:
        plan=json.loads(stage.review_plan);snapshot=json.loads(stage.comparison);rows=json.loads(stage.source_rows)
        duplicate=session.scalar(select(SourceDocument.id).filter_by(sha256=stage.sha256))
        validation=validate_review(plan,snapshot,rows,bool(duplicate))
        for product in validation['catalog']['products']:
            product['materials'],product['classifications']=material_values(snapshot,product['id'])
        result.update(plan=plan,original=json.loads(stage.original_plan),extraction=json.loads(stage.extraction),source_rows=rows,
            validation=validation,duplicate_source_id=duplicate,
            stale=fingerprint(catalog_snapshot(session))!=stage.snapshot)
    result['events']=[dict(at=e.at.replace(tzinfo=timezone.utc).isoformat(),staff_id=e.actor_id,revision=e.revision,action=e.action,changes=json.loads(e.changes)) for e in reversed(session.scalars(select(ImportReviewEvent).filter_by(stage_id=stage.id).order_by(ImportReviewEvent.id.desc()).limit(25)).all())]
    return result


@imports_api.get('/capabilities')
@staff_only
def capabilities():
    return {'document_imports':True,'max_bytes':MAX_UPLOAD,'max_queue':10}


@imports_api.get('')
@staff_only
def list_stages():
    with Session(db.engine) as session:
        stages=session.scalars(select(ImportStage).where(ImportStage.owner_id==g.current_user.id,ImportStage.status.in_(['uploaded','processing','review','failed'])).order_by(ImportStage.created_at.desc()).limit(50)).all()
        return {'items':[meta(s,session) for s in stages]}


@imports_api.post('/history')
@staff_only
def history():
    data=request.get_json(silent=True) or {};q=data.get('query','');status=data.get('status','');offset=data.get('offset',0)
    if not isinstance(q,str) or len(q)>200 or status not in ('','uploaded','processing','review','failed','committed','cancelled','discarded') or type(offset) is not int or not 0<=offset<=100000:
        return {'message':'Invalid history search.'},400
    with Session(db.engine) as session:
        query=select(ImportStage).where(ImportStage.owner_id==g.current_user.id)
        if q:query=query.where(ImportStage.filename.ilike('%'+q.replace('%','\\%').replace('_','\\_')+'%',escape='\\'))
        if status:query=query.where(ImportStage.status==status)
        total=session.scalar(select(func.count()).select_from(query.subquery()))
        records=session.scalars(query.order_by(ImportStage.created_at.desc(),ImportStage.id).offset(offset).limit(50)).all()
        return {'items':[meta(s,session) for s in records],'total':total,'offset':offset,'limit':50}


@imports_api.post('')
@staff_only
def upload():
    if request.content_length and request.content_length>MAX_UPLOAD+256*1024:return {'message':'Choose a Word file up to 8 MB.'},413
    file=request.files.get('file')
    if not file or len(request.files)!=1:return {'message':'Upload one Word file at a time; use the queue for multiple documents.'},400
    name=file.filename or ''
    if len(name)>180 or not name or any(c in name for c in '\\/:\x00\r\n') or name!=Path(name).name:return {'message':'Use a simple document filename, without path characters.'},400
    data=file.stream.read(MAX_UPLOAD+1)
    validate(data,name)
    sha=digest(data);identifier=str(uuid.uuid4());path=storage()/(identifier+Path(name).suffix.lower())
    try:
        with transaction() as session:
            previous=session.scalar(select(ImportStage).where(ImportStage.owner_id==g.current_user.id,ImportStage.sha256==sha,ImportStage.status.in_(['uploaded','processing','review','committed'])).order_by(ImportStage.created_at.desc()))
            if previous:return {**meta(previous,session),'duplicate_upload':True},200
            active=session.scalar(select(func.count()).select_from(ImportStage).where(ImportStage.owner_id==g.current_user.id,ImportStage.status.in_(['uploaded','processing','review','failed'])))
            if active>=10:return {'message':'The queue has 10 active files. Confirm, cancel or discard one before uploading more.'},429
            try:
                with path.open('xb') as stream:os.chmod(path,0o600);stream.write(data);stream.flush();os.fsync(stream.fileno())
                stage=ImportStage(id=identifier,owner_id=g.current_user.id,filename=name,sha256=sha,storage_name=path.name,status='uploaded',revision=1)
                session.add(stage);session.flush();event(session,stage,'uploaded')
            except Exception:
                path.unlink(missing_ok=True);raise
            result=meta(stage,session)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return result,201


@imports_api.get('/<uuid:identifier>')
@staff_only
def preview(identifier):
    with Session(db.engine) as session:
        stage=owned(session,str(identifier))
        if not stage:return {'message':'Import not found.'},404
        return details(stage,session)


def prepare_document(path,name,sha):
    with tempfile.TemporaryDirectory(prefix='review-',dir=storage()) as folder:
        spec=Path(folder)/'input.json';output=Path(folder)/'output.json'
        spec.write_text(json_text(dict(path=str(path),filename=name,sha256=sha,private=str(storage()),
            converter=current_app.config.get('SFI_WORD_CONVERTER','wvWare'),converter_config=current_app.config.get('SFI_WORD_CONVERTER_CONFIG'))));spec.chmod(0o600)
        env={k:v for k,v in os.environ.items() if k in ('PATH','LD_LIBRARY_PATH','LANG','LC_ALL')}
        if current_app.config.get('SFI_WORD_CONVERTER_LIBRARY_PATH'):env['LD_LIBRARY_PATH']=current_app.config['SFI_WORD_CONVERTER_LIBRARY_PATH']
        env.update(PYTHON_DOTENV_DISABLED='1',SFI_DATABASE_URI='sqlite://',MPLCONFIGDIR=folder)
        try:
            result=subprocess.run([sys.executable,str(Path(__file__).resolve().parents[1]/'scripts/manufacturer_review_worker.py'),str(spec),str(output)],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,timeout=35,env=env,start_new_session=True)
            if result.returncode or not output.is_file() or output.stat().st_size>12*1024*1024:raise DocumentError('Document processing exceeded its safety limits or failed. Try a corrected .docx file.')
            data=json.loads(output.read_text())
            if 'error' in data:raise DocumentError(data['error'])
            return data['extracted'],data['plan'],data['rows']
        except subprocess.TimeoutExpired:
            raise DocumentError('Document processing exceeded the 35-second limit. Your saved upload can be retried.') from None


@imports_api.post('/<uuid:identifier>/process')
@staff_only
def process(identifier):
    identifier=str(identifier)
    if not PROCESS_SLOTS.acquire(blocking=False):return {'message':'Two documents are processing. Retry this queued file shortly.'},429
    try:
        token=str(uuid.uuid4())
        with transaction() as session:
            stage=owned(session,identifier)
            if not stage:return {'message':'Import not found.'},404
            if stage.status in ('review','committed'):return meta(stage,session)
            if stage.status in ('cancelled','discarded'):return {'message':'This import was cancelled or discarded.'},409
            if stage.status=='processing' and stage.processing_started and (now().replace(tzinfo=None)-stage.processing_started.replace(tzinfo=None)).total_seconds()<LEASE_SECONDS:
                return {'message':'This file is still processing. Interrupted work can be retried after 45 seconds.'},409
            stage.status='processing';stage.processing_token=token;stage.processing_started=now();stage.error=None;stage.revision+=1
            event(session,stage,'processing');name,sha,path=stage.filename,stage.sha256,storage()/stage.storage_name
        try:
            extracted,plan,rows=prepare_document(path,name,sha)
            with transaction() as session:
                stage=owned(session,identifier)
                if not stage or stage.status!='processing' or stage.processing_token!=token:return {'message':'Processing was cancelled; no records were imported.'},409
                snapshot=catalog_snapshot(session);plan=initial_decisions(plan,snapshot)

                stage.extraction=json_text(extracted);stage.original_plan=json_text(plan);stage.review_plan=json_text(plan);stage.source_rows=json_text(rows)
                stage.snapshot=fingerprint(snapshot);stage.comparison=json_text(snapshot);stage.status='review';stage.revision+=1
                event(session,stage,'extracted')
                return details(stage,session)
        except Exception as error:
            message=str(error) if isinstance(error,DocumentError) else 'Extraction could not finish. The original file remains private; retry or discard it.'
            with transaction() as session:
                stage=owned(session,identifier)
                if stage and stage.status=='processing' and stage.processing_token==token:
                    stage.status='failed';stage.error=message;stage.revision+=1;event(session,stage,'extraction_failed')
            return {'message':message},422
    finally:PROCESS_SLOTS.release()


def review_changes(before,after):
    changes=[]
    for group in ('manufacturers','enrollments','products','reports','tests','associations'):
        old={r['key']:r for r in before[group]};new={r['key']:r for r in after[group]}
        for key in sorted(set(old)|set(new)):
            if key not in old or key not in new:changes.append(dict(group=group,key=key,before=old.get(key),after=new.get(key)))
            else:
                for field in new[key]:
                    if old[key][field]!=new[key][field]:changes.append(dict(group=group,key=key,field=field,before=old[key][field],after=new[key][field]))
    for field in ('accept_source_flags','document_resolution'):
        if before[field]!=after[field]:changes.append(dict(field=field,before=before[field],after=after[field]))
    return {'changes':changes}


@imports_api.patch('/<uuid:identifier>')
@staff_only
def save(identifier):
    data=request.get_json(silent=True)
    if not data or set(data)!={'revision','plan'}:return {'message':'Send the current revision and review plan.'},400
    plan=shape(data['plan'])
    with transaction() as session:
        stage=owned(session,str(identifier))
        if not stage:return {'message':'Import not found.'},404
        if stage.status!='review' or not revision(stage,data):return {'message':'This review changed in another tab. Reload it before saving.'},409
        previous=json.loads(stage.review_plan)
        stage.review_plan=json_text(plan);stage.revision+=1
        event(session,stage,'review_saved',review_changes(previous,plan))
        return details(stage,session)


@imports_api.post('/<uuid:identifier>/compare')
@staff_only
def compare(identifier):
    data=request.get_json(silent=True) or {}
    with transaction() as session:
        stage=owned(session,str(identifier))
        if not stage:return {'message':'Import not found.'},404
        if stage.status!='review' or not revision(stage,data):return {'message':'Reload the current review before refreshing comparisons.'},409
        snapshot=catalog_snapshot(session)
        reset=[]
        if stage.snapshot!=fingerprint(snapshot):
            plan=json.loads(stage.review_plan)
            for group in ('manufacturers','enrollments','products','reports','tests'):
                for row in plan[group]:
                    if row['resolution']['action'] in ('link','correct'):
                        row['resolution'].update(action='unresolved',keep_existing=False)
                        reset.append(dict(group=group,key=row['key']))
            stage.review_plan=json_text(plan)
        stage.snapshot=fingerprint(snapshot);stage.comparison=json_text(snapshot);stage.revision+=1
        event(session,stage,'comparisons_refreshed',{'decisions_requiring_review':reset})
        return details(stage,session)


@imports_api.post('/<uuid:identifier>/confirm')
@staff_only
def confirm(identifier):
    data=request.get_json(silent=True) or {}
    with transaction() as session:
        stage=owned(session,str(identifier))
        if not stage:return {'message':'Import not found.'},404
        if stage.status=='committed':return {**meta(stage,session),'idempotent':True}
        if stage.status!='review' or not revision(stage,data):return {'message':'Save or reload the current review before confirming.'},409
        snapshot=catalog_snapshot(session)
        if fingerprint(snapshot)!=stage.snapshot:return {'message':'Manufacturer records changed since comparison. Refresh comparisons and explicitly review conflicts before confirming.','stale':True},409
        plan=json.loads(stage.review_plan);rows=json.loads(stage.source_rows)
        result=apply_review(session,stage,plan,snapshot,rows)
        stage.before_confirmation=json_text(snapshot);stage.result=json_text(result);stage.source_id=result['source_id']
        stage.confirmed_at=now();stage.confirmed_by=g.current_user.id;stage.status='committed';stage.revision+=1
        event(session,stage,'confirmed',dict(result=result))
        return meta(stage,session)


@imports_api.post('/<uuid:identifier>/cancel')
@staff_only
def cancel(identifier):
    data=request.get_json(silent=True) or {}
    with transaction() as session:
        stage=owned(session,str(identifier))
        if not stage:return {'message':'Import not found.'},404
        if stage.status in ('committed','discarded'):return {'message':'Committed/discarded imports cannot be cancelled.'},409
        if not revision(stage,data):return {'message':'Reload this import before cancelling.'},409
        stage.status='cancelled';stage.revision+=1;event(session,stage,'cancelled')
        return meta(stage,session)


@imports_api.delete('/<uuid:identifier>')
@staff_only
def discard(identifier):
    data=request.get_json(silent=True) or {}
    with transaction() as session:
        stage=owned(session,str(identifier))
        if not stage:return {'message':'Import not found.'},404
        if stage.status=='committed':return {'message':'Committed import provenance cannot be discarded.'},409
        if not revision(stage,data):return {'message':'Reload this import before discarding.'},409
        path=storage()/stage.storage_name
        stage.status='discarded';stage.filename='Discarded document';stage.extraction=None;stage.original_plan=None;stage.review_plan=None;stage.comparison=None;stage.source_rows=None;stage.error=None;stage.revision+=1
        from sqlalchemy import delete
        session.execute(delete(ImportReviewEvent).where(ImportReviewEvent.stage_id==stage.id));event(session,stage,'discarded')
        result=meta(stage,session)
    # Redact the durable review before deleting its file. A failed unlink can be
    # retried using the discarded stage; a failed SQL commit leaves the file intact.
    path.unlink(missing_ok=True)
    return result


@imports_api.get('/<uuid:identifier>/original')
@staff_only
def original(identifier):
    with Session(db.engine) as session:
        stage=owned(session,str(identifier))
        if not stage or stage.status=='discarded':return {'message':'Document not found.'},404
        path=storage()/stage.storage_name
        if not path.is_file():return {'message':'Document unavailable.'},404
        return send_file(path,as_attachment=True,download_name=stage.filename,mimetype='application/octet-stream',max_age=0,conditional=False)


def example_document():
    """A generated fictional fixture, never a copy of confidential source data."""
    from xml.sax.saxutils import escape
    def p(text):return '<w:p><w:r><w:t xml:space="preserve">'+escape(text)+'</w:t></w:r></w:p>'
    def cell(text):return '<w:tc>'+''.join(p(line) for line in text.split('\n'))+'</w:tc>'
    rows=[['Product','Lab Report #','Current Test Date','Expiration','Spec'],
        ['Spin Test:\nFictional demo flywheel A\nFictional steel','FICT-IMPORT-101','01/31/2026','03/31/2027','Fictional class A'],
        ['Burst Test:\nFictional demo flywheel B\nFictional aluminum','FICT-IMPORT-101','02/01/2026','05/31/2027','Fictional class B'],
        ['Heat Test:\nFictional demo flywheel A\nFictional steel','FICT-IMPORT-202','','Unknown','Fictional class A']]
    xml='<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+p('Manufacturer: Fictional Import Workshop')+p('SFI Specification: 1.1')+'<w:tbl>'+''.join('<w:tr>'+''.join(cell(c) for c in row)+'</w:tr>' for row in rows)+'</w:tbl></w:body></w:document>'
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(zipfile.ZipInfo('[Content_Types].xml',(2026,1,1,0,0,0)),'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr(zipfile.ZipInfo('_rels/.rels',(2026,1,1,0,0,0)),'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr(zipfile.ZipInfo('word/document.xml',(2026,1,1,0,0,0)),xml)
    return output.getvalue()


@imports_api.get('/example.docx')
@staff_only
def example():
    return send_file(io.BytesIO(example_document()),as_attachment=True,download_name='Fictional Import Workshop SFI 1.1 Test Reports on File.docx',mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document',max_age=0,conditional=False)
