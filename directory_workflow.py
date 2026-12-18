"""Shared directory ledger transactions for HTTP staff tools and offline operators."""
import json
import uuid
from sqlalchemy import select
from manufacturer_directory import validate, apply, STATUSES
from manufacturer_import import digest
from model.sfi_import import ImportStage, ImportReviewEvent
from model.sfi_manufacturer import now
from record_management import EditError

MARKER = 'directory-v1'


def summary(report):
    return {key: report[key] for key in ('valid', 'rows', 'errors', 'inserted', 'matched')}


def stage_import(session, rows, actor_id, statuses=STATUSES):
    report = validate(session, rows, statuses)
    stage = ImportStage(id=str(uuid.uuid4()), owner_id=actor_id, filename='directory-v1.json',
        sha256=digest({'directory-v1': rows}), storage_name=MARKER,
        status='directory_ready' if report['valid'] else 'directory_invalid', revision=1,
        original_plan=json.dumps(rows), review_plan=json.dumps(rows), snapshot=report['snapshot'],
        result=json.dumps(summary(report)))
    session.add(stage)
    session.flush()
    session.add(ImportReviewEvent(stage_id=stage.id, actor_id=actor_id, revision=1,
                                 action='directory_validate', changes=json.dumps(summary(report))))
    return stage


def get_stage(session, identifier):
    stage = session.scalar(select(ImportStage).where(ImportStage.id == identifier,
        ImportStage.storage_name == MARKER).with_for_update())
    if not stage:
        raise EditError('Directory import not found.', 'not_found', 404)
    return stage


def confirm_import(session, identifier, revision, actor_id, reason, statuses=STATUSES, *, apply_fn=apply):
    stage = get_stage(session, identifier)
    if stage.status == 'directory_committed':
        return stage, True
    if type(revision) is not int or revision != stage.revision:
        raise EditError('Import changed; refresh review.', 'conflict', 409)
    report = validate(session, json.loads(stage.review_plan), statuses)
    if not report['valid'] or report['snapshot'] != stage.snapshot:
        raise EditError('Records or catalog changed; refresh validation before confirming.', 'conflict', 409)
    stage.before_confirmation = json.dumps(report['plan'])
    result = apply_fn(session, report, actor_id, reason, stage.id)
    stage.result = json.dumps({**summary(report), **result})
    stage.status = 'directory_committed'
    stage.confirmed_at = stage.modified_at = now()
    stage.confirmed_by = actor_id
    stage.revision += 1
    session.add(ImportReviewEvent(stage_id=stage.id, actor_id=actor_id, revision=stage.revision,
                                 action='directory_confirm', changes=json.dumps({'reason': reason, **result})))
    return stage, False
