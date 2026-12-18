"""Directory review/publication over existing private staff gates and import ledger."""
import json
import uuid
from functools import wraps
from flask import Blueprint, current_app, request, g
from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from werkzeug.exceptions import HTTPException
from __init__ import db
from api.sfi_manufacturers import local_only, confidential, staff_only as existing_staff_only
from api.sfi_imports import transaction
from manufacturer_directory import (adapt_json, adapt_csv, validate, apply, publish, clean,
    STATUSES, directory_image, stable_id)
from manufacturer_import import digest
from model.sfi_import import ImportStage, ImportReviewEvent
from model.sfi_manufacturer import Manufacturer, Enrollment, now
from model.sfi_record_management import RecordAudit
from record_management import EditError
from directory_workflow import stage_import as save_stage, confirm_import

directory_admin_api = Blueprint('sfi_directory_admin', __name__, url_prefix='/api/sfi/private/directory')
MARKER = 'directory-v1'


def staff_only(fn):
    @existing_staff_only
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if g.current_user.role == 'Manufacturer':
            return {'error': 'Authorized SFI staff access required'}, 403
        return fn(*args, **kwargs)
    return wrapped


@directory_admin_api.before_request
def guard():
    denied = local_only()
    if denied:
        return denied
    if current_app.config.get('SFI_MANUFACTURER_DIRECTORY_ADMIN') is not True:
        return {'error': 'Not found'}, 404
    if request.content_length and request.content_length > 1024 * 1024:
        return {'error': 'Directory request exceeds 1 MB'}, 413
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and (
        request.headers.get('Origin') not in ('http://localhost:4500', 'http://127.0.0.1:4500')
        or request.headers.get('X-Requested-With') != 'XMLHttpRequest'):
        return {'error': 'Use the authorized directory interface'}, 403


@directory_admin_api.after_request
def headers(response):
    response = confidential(response)
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@directory_admin_api.errorhandler(Exception)
def failure(error):
    db.session.rollback()
    if isinstance(error, EditError):
        return {'error': str(error), 'code': error.code}, error.status
    if isinstance(error, HTTPException):
        return {'error': 'Invalid directory request'}, error.code
    if isinstance(error, SQLAlchemyError):
        return {'error': 'Directory storage unavailable or records changed; no partial changes saved.', 'code': 'conflict'}, 409
    return {'error': 'Directory operation failed; no partial changes saved.', 'code': 'operation_failed'}, 500


def body(fields):
    raw = request.get_json(silent=True)
    if not isinstance(raw, dict) or set(raw) - set(fields):
        raise EditError('Invalid request fields.', 'fields', 400)
    return raw


def rows_from(raw):
    kind = raw.get('format', 'json')
    if kind == 'json':
        return adapt_json(raw.get('data'))
    if kind == 'csv' and isinstance(raw.get('data'), str):
        return adapt_csv(raw['data'])
    raise EditError('Supported formats are json and csv.')


def report_json(report):
    return {key: report[key] for key in ('valid', 'rows', 'errors', 'inserted', 'matched')}


def statuses():
    return current_app.config.get('SFI_DIRECTORY_STATUSES', STATUSES)


@directory_admin_api.post('/validate')
@staff_only
def dry_run():
    raw = body({'format', 'data'})
    rows = rows_from(raw)
    with Session(db.engine) as session:
        report = validate(session, rows, statuses())
        return report_json(report), 200 if report['valid'] else 422


def stage_json(stage):
    return dict(id=stage.id, revision=stage.revision, status=stage.status,
                created_at=stage.created_at.isoformat(), modified_at=stage.modified_at.isoformat(),
                confirmed_at=stage.confirmed_at.isoformat() if stage.confirmed_at else None,
                confirmed_by=stage.confirmed_by, report=json.loads(stage.result),
                data=json.loads(stage.review_plan))


@directory_admin_api.post('/imports')
@staff_only
def stage_import():
    raw = body({'format', 'data'})
    rows = rows_from(raw)
    with transaction() as session:
        stage = save_stage(session, rows, g.current_user.id, statuses())
        return stage_json(stage), 201


def get_stage(session, identifier):
    stage = session.scalar(select(ImportStage).where(ImportStage.id == identifier,
        ImportStage.storage_name == MARKER).with_for_update())
    if not stage:
        raise EditError('Directory import not found.', 'not_found', 404)
    return stage


@directory_admin_api.get('/imports')
@staff_only
def import_history():
    from api.sfi_manufacturer_directory import pagination
    page, limit = pagination()
    with Session(db.engine) as session:
        statement = select(ImportStage).where(ImportStage.storage_name == MARKER)
        total = session.scalar(select(func.count()).select_from(statement.subquery()))
        rows = session.scalars(statement.order_by(ImportStage.created_at.desc(), ImportStage.id).offset((page - 1) * limit).limit(limit))
        return dict(items=[stage_json(r) for r in rows], total=total, page=page, limit=limit)


@directory_admin_api.get('/imports/<identifier>')
@staff_only
def read_import(identifier):
    with Session(db.engine) as session:
        stage = get_stage(session, identifier)
        result = stage_json(stage)
        result['events'] = [dict(action=e.action, actor_id=e.actor_id, at=e.at.isoformat(), revision=e.revision,
                                changes=json.loads(e.changes)) for e in session.scalars(select(ImportReviewEvent).where(
                                    ImportReviewEvent.stage_id == stage.id).order_by(ImportReviewEvent.id))]
        return result


@directory_admin_api.post('/imports/<identifier>/refresh')
@staff_only
def refresh(identifier):
    raw = body({'revision'})
    with transaction() as session:
        stage = get_stage(session, identifier)
        if type(raw.get('revision')) is not int or raw['revision'] != stage.revision or stage.status == 'directory_committed':
            raise EditError('Import changed or is already committed.', 'conflict', 409)
        report = validate(session, json.loads(stage.review_plan), statuses())
        stage.snapshot, stage.result = report['snapshot'], json.dumps(report_json(report))
        stage.status = 'directory_ready' if report['valid'] else 'directory_invalid'
        stage.revision += 1
        stage.modified_at = now()
        session.add(ImportReviewEvent(stage_id=stage.id, actor_id=g.current_user.id, revision=stage.revision,
                                     action='directory_refresh', changes=stage.result))
        return stage_json(stage)


@directory_admin_api.post('/imports/<identifier>/confirm')
@staff_only
def confirm(identifier):
    raw = body({'revision', 'reason'})
    reason = clean(raw.get('reason'), 'reason', 2000, True)
    with transaction() as session:
        stage, repeated = confirm_import(session, identifier, raw.get('revision'), g.current_user.id,
                                         reason, statuses(), apply_fn=apply)
        return {**stage_json(stage), **({'idempotent': True} if repeated else {})}


@directory_admin_api.put('/manufacturers/<key>')
@staff_only
def edit(key):
    raw = body({'manufacturer', 'revision', 'reason'})
    reason = clean(raw.get('reason'), 'reason', 2000, True)
    row = raw.get('manufacturer')
    if not isinstance(row, dict) or stable_id(row.get('manufacturer_id')) != stable_id(key):
        raise EditError('Path and manufacturer identifiers must agree.')
    with transaction() as session:
        report = validate(session, [row], statuses())
        if not report['valid']:
            return report_json(report), 422
        before = report['plan'][0]['before']
        revision = before['revision'] if before else 0
        if type(raw.get('revision')) is not int or raw['revision'] != revision:
            raise EditError('Manufacturer changed; reload current values.', 'conflict', 409)
        result = apply(session, report, g.current_user.id, reason)
        obj = session.scalar(select(Manufacturer).where(Manufacturer.directory_id == stable_id(key)))
        return {**directory_image(session, obj), 'result': result}, 200 if before else 201


@directory_admin_api.get('/manufacturers/<key>')
@staff_only
def read(key):
    with Session(db.engine) as session:
        obj = session.scalar(select(Manufacturer).where(Manufacturer.directory_id == stable_id(key)))
        if not obj:
            raise EditError('Manufacturer not found.', 'not_found', 404)
        return {**directory_image(session, obj), 'specifications': [directory_image(session, e) for e in session.scalars(
            select(Enrollment).where(Enrollment.manufacturer_id == obj.id).order_by(Enrollment.specification))]}


@directory_admin_api.post('/manufacturers/<key>/publication')
@staff_only
def publication(key):
    raw = body({'visible', 'revision', 'reason', 'specification'})
    reason = clean(raw.get('reason'), 'reason', 2000, True)
    spec = raw.get('specification')
    if 'specification' in raw and (not isinstance(spec, str) or len(spec) > 64):
        raise EditError('Invalid specification identifier.')
    with transaction() as session:
        return publish(session, key, raw.get('visible'), raw.get('revision'), g.current_user.id, reason, spec)


@directory_admin_api.get('/manufacturers/<key>/history')
@staff_only
def history(key):
    from api.sfi_manufacturer_directory import pagination
    page, limit = pagination()
    with Session(db.engine) as session:
        obj = session.scalar(select(Manufacturer).where(Manufacturer.directory_id == stable_id(key)))
        if not obj:
            raise EditError('Manufacturer not found.', 'not_found', 404)
        statement = select(RecordAudit).where(RecordAudit.manufacturer_id == obj.id,
                                             RecordAudit.action.like('directory_%'))
        total = session.scalar(select(func.count()).select_from(statement.subquery()))
        rows = session.scalars(statement.order_by(RecordAudit.id.desc()).offset((page - 1) * limit).limit(limit))
        return dict(items=[dict(id=r.id, action=r.action, actor_id=r.actor_id, at=r.at.isoformat(),
            record_type=r.record_type, record_key=r.record_key, revision=r.revision, before=r.before,
            after=r.after, reason=r.reason, import_id=r.import_id) for r in rows], total=total, page=page, limit=limit)
