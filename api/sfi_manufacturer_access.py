"""Private manufacturer account requests and audited staff decisions. No mail IO."""
from datetime import timezone
import re
from flask import Blueprint, current_app, g, request
from sqlalchemy import select, func, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from __init__ import db
from api.authorize import auth_required
from api.auth_utils import is_admin
from api.sfi_manufacturers import local_only, confidential, staff_only
from api.sfi_imports import transaction
from model.sfi_manufacturer import Manufacturer, now
from model.sfi_manufacturer_access import ManufacturerAccess, ManufacturerAccessEvent
from model.user import User

access_api = Blueprint('sfi_manufacturer_access', __name__, url_prefix='/api/sfi/private')
STATES = ('pending', 'approved', 'rejected', 'revoked')
INPUTS = {'company_name': 200, 'business_email': 254, 'position': 120, 'verification': 2000}


def staff(user):
    return user.uid in current_app.config.get('SFI_MANUFACTURER_STAFF_UIDS', ()) and is_admin(user)


def utc(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def access_for(user_id, session=None):
    return (session or db.session).scalar(select(ManufacturerAccess).where(
        ManufacturerAccess.user_id == user_id).execution_options(populate_existing=True))


def summary(user):
    row = access_for(user.id)
    allowed=bool(row and row.status=='approved')
    if allowed and current_app.config.get('SFI_RECORD_MANAGEMENT') is True:
        from model.sfi_record_management import RecordState
        record=db.session.get(RecordState,('manufacturers',str(row.manufacturer_id)))
        allowed=not(record and record.archived)
    return dict(staff=staff(user), status=row.status if row else 'none',
                can_view=allowed,
                revision=row.revision if row else 0)


@access_api.before_request
def guard():
    denied = local_only()
    if denied:
        return denied
    if current_app.config.get('SFI_MANUFACTURER_ACCOUNTS') is not True:
        return {'message': 'Not found'}, 404
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and (
        request.headers.get('Origin') not in ('http://localhost:4500', 'http://127.0.0.1:4500')
        or request.headers.get('X-Requested-With') != 'XMLHttpRequest'
    ):
        return {'message': 'Use the authorized account interface.', 'code': 'origin'}, 403


@access_api.after_request
def private_headers(response):
    response = confidential(response)
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@access_api.errorhandler(SQLAlchemyError)
def database_error(_):
    db.session.rollback()
    return {'message': 'The request changed or could not be saved. Refresh and try again.', 'code': 'conflict'}, 409


def image(row):
    return {**{key: getattr(row, key) for key in INPUTS},
            'status': row.status, 'manufacturer_id': row.manufacturer_id,
            'approved_at': utc(row.approved_at), 'approved_by': row.approved_by,
            'reviewed_at': utc(row.reviewed_at), 'reviewed_by': row.reviewed_by}


def record(session, row, action, before, reason=''):
    row.updated_at = now()
    session.add(ManufacturerAccessEvent(access_id=row.id, actor_id=g.current_user.id,
        action=action, revision=row.revision, before=before, after=image(row), reason=reason))


def own(row, session):
    if not row:
        return None
    # Pending/rejected/revoked applicants receive no directory identifiers or staff notes.
    result = {**{key: getattr(row, key) for key in INPUTS}, 'status': row.status,
        'revision': row.revision, 'requested_at': utc(row.requested_at), 'updated_at': utc(row.updated_at),
        'approved_at': utc(row.approved_at) if row.status == 'approved' else None,
        'reviewed_at': utc(row.reviewed_at)}
    result['history'] = [dict(action=e.action, at=utc(e.at)) for e in session.scalars(
        select(ManufacturerAccessEvent).where(ManufacturerAccessEvent.access_id == row.id)
        .order_by(ManufacturerAccessEvent.id))]
    return result


@access_api.get('/manufacturer-access')
@auth_required()
def current_access():
    with Session(db.engine) as session:
        return {'access': own(access_for(g.current_user.id, session), session), 'permissions': summary(g.current_user)}


@access_api.post('/manufacturer-access')
@auth_required()
def submit():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) != set(INPUTS) | {'revision'} or type(body['revision']) is not int:
        return {'message': 'Provide only company, business email, position, verification and revision.', 'code': 'fields'}, 400
    values = {}
    for key, maximum in INPUTS.items():
        value = body[key]
        if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 and c not in '\n\t' for c in value):
            return {'message': 'Check the request fields and their lengths.', 'code': 'fields'}, 400
        values[key] = value.strip()
    if not values['company_name'] or not values['position'] or not re.fullmatch(
        r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}", values['business_email']):
        return {'message': 'Enter company, position and a valid business email.', 'code': 'fields'}, 400
    values['business_email'] = values['business_email'].lower()
    with transaction() as session:
        row = session.scalar(select(ManufacturerAccess).where(
            ManufacturerAccess.user_id == g.current_user.id).with_for_update())
        if body['revision'] != (row.revision if row else 0):
            return {'message': 'Reload the current request before saving.', 'code': 'conflict'}, 409
        if row and row.status == 'approved':
            return {'message': 'Contact SFI to change an approved association.', 'code': 'approved'}, 409
        before = image(row) if row else {}
        action = 'updated' if row and row.status == 'pending' else 'resubmitted' if row else 'requested'
        if row:
            row.revision += 1
        else:
            row = ManufacturerAccess(user_id=g.current_user.id, revision=1)
            session.add(row)
        for key, value in values.items():
            setattr(row, key, value)
        row.status = 'pending'
        row.manufacturer_id = row.approved_by = row.approved_at = row.reviewed_by = row.reviewed_at = None
        session.flush()
        record(session, row, action, before)
        session.flush()
        return {'access': own(row, session)}, 200


def staff_item(row, session, detail=False):
    user = session.get(User, row.user_id)
    org = session.get(Manufacturer, row.manufacturer_id) if row.manufacturer_id else None
    result = {**image(row), 'id': row.id, 'revision': row.revision,
        'requested_at': utc(row.requested_at), 'updated_at': utc(row.updated_at),
        'user': dict(id=user.id, uid=user.uid, name=user.name),
        'manufacturer_name': org.name if org else None}
    result['approved_by_name'] = session.get(User, row.approved_by).name if row.approved_by else None
    if detail:
        result['history'] = [dict(id=e.id, actor_id=e.actor_id,
            actor=session.get(User, e.actor_id).name, action=e.action, at=utc(e.at),
            revision=e.revision, before=e.before, after=e.after, reason=e.reason)
            for e in session.scalars(select(ManufacturerAccessEvent).where(
                ManufacturerAccessEvent.access_id == row.id).order_by(ManufacturerAccessEvent.id))]
    return result


@access_api.post('/manufacturer-accounts/search')
@staff_only
def search_accounts():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) - {'query', 'status', 'offset'}:
        return {'message': 'Invalid search.', 'code': 'fields'}, 400
    query, state, offset = body.get('query', ''), body.get('status', ''), body.get('offset', 0)
    if not isinstance(query, str) or len(query) > 200 or state not in ('', *STATES) or type(offset) is not int or not 0 <= offset <= 100000:
        return {'message': 'Invalid search.', 'code': 'fields'}, 400
    with Session(db.engine) as session:
        statement = select(ManufacturerAccess).join(User, User.id == ManufacturerAccess.user_id)
        if state:
            statement = statement.where(ManufacturerAccess.status == state)
        if query:
            term = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            statement = statement.where(or_(*[field.ilike(term, escape='\\') for field in (
                ManufacturerAccess.company_name, ManufacturerAccess.business_email, User._name, User._uid)]))
        total = session.scalar(select(func.count()).select_from(statement.subquery()))
        unfiltered_total = session.scalar(select(func.count()).select_from(ManufacturerAccess))
        return {'total': total, 'unfiltered_total': unfiltered_total, 'offset': offset, 'limit': 25, 'items': [staff_item(row, session)
            for row in session.scalars(statement.order_by(ManufacturerAccess.updated_at.desc(), ManufacturerAccess.id).offset(offset).limit(25))]}


@access_api.get('/manufacturer-accounts/organizations')
@staff_only
def organizations():
    return {'items': [dict(id=m.id, name=m.name) for m in db.session.scalars(select(Manufacturer).order_by(Manufacturer.name))]}


@access_api.get('/manufacturer-accounts/<int:identifier>')
@staff_only
def account_detail(identifier):
    with Session(db.engine) as session:
        row = session.get(ManufacturerAccess, identifier)
        if not row:
            return {'message': 'Request not found.', 'code': 'not_found'}, 404
        return staff_item(row, session, True)


@access_api.post('/manufacturer-accounts/<int:identifier>/decision')
@staff_only
def decide(identifier):
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) != {'revision', 'action', 'manufacturer_id', 'reason'}:
        return {'message': 'Invalid decision fields.', 'code': 'fields'}, 400
    if type(body['revision']) is not int or body['action'] not in ('approve', 'reject', 'revoke') or not isinstance(body['reason'], str) or not 1 <= len(body['reason'].strip()) <= 1000:
        return {'message': 'Choose a decision and enter a review reason.', 'code': 'fields'}, 400
    with transaction() as session:
        row = session.scalar(select(ManufacturerAccess).where(ManufacturerAccess.id == identifier).with_for_update())
        if not row:
            return {'message': 'Request not found.', 'code': 'not_found'}, 404
        if row.user_id == g.current_user.id:
            return {'message': 'Another authorized staff account must review your request.', 'code': 'self_review'}, 403
        if row.revision != body['revision']:
            return {'message': 'Reload this request before deciding.', 'code': 'conflict'}, 409
        action = body['action']
        if row.status != ('approved' if action == 'revoke' else 'pending'):
            return {'message': 'This decision does not match the current status.', 'code': 'conflict'}, 409
        org_id = body['manufacturer_id']
        if action == 'approve':
            if type(org_id) is not int or not session.get(Manufacturer, org_id):
                return {'message': 'Select an existing manufacturer.', 'code': 'organization'}, 400
        elif org_id is not None:
            return {'message': 'Only approval may select an organization.', 'code': 'fields'}, 400
        before = image(row)
        row.status = {'approve': 'approved', 'reject': 'rejected', 'revoke': 'revoked'}[action]
        row.reviewed_by, row.reviewed_at = g.current_user.id, now()
        if action == 'approve':
            row.manufacturer_id, row.approved_by, row.approved_at = org_id, g.current_user.id, now()
        row.revision += 1
        record(session, row, action, before, body['reason'].strip())
        session.flush()
        return staff_item(row, session, True)
