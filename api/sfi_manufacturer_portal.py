"""Read-only, organization-scoped projections. Never loads source documents or notes."""
from functools import wraps
from datetime import datetime
from zoneinfo import ZoneInfo
from flask import Blueprint, current_app, g, request
from sqlalchemy import select, or_
from __init__ import db
from api.authorize import auth_required
from api.sfi_manufacturers import local_only, confidential, status, two_months
from api.sfi_manufacturer_access import access_for
from model.sfi_manufacturer import (Manufacturer, Enrollment, ProductModel,
    Classification, Variation, TestReport, TestEvidence, ProductTest)

portal_api = Blueprint('sfi_manufacturer_portal', __name__, url_prefix='/api/sfi/private/manufacturer-portal')


@portal_api.before_request
def guard():
    denied = local_only()
    if denied:
        return denied
    if current_app.config.get('SFI_MANUFACTURER_ACCOUNTS') is not True:
        return {'message': 'Not found'}, 404
    if request.args:
        return {'message': 'Unsupported filter. Use the authorized search.', 'code': 'fields'}, 400
    if request.method == 'POST' and (request.headers.get('Origin') not in (
        'http://localhost:4500', 'http://127.0.0.1:4500') or request.headers.get('X-Requested-With') != 'XMLHttpRequest'):
        return {'message': 'Use the authorized interface.', 'code': 'origin'}, 403


portal_api.after_request(confidential)


def approved(fn):
    @auth_required()
    @wraps(fn)
    def authorized(*args, **kwargs):
        # Read current DB status every time; JWTs/session roles carry no organization grant.
        association = access_for(g.current_user.id)
        if not association or association.status != 'approved':
            return {'message': 'Approved manufacturer access is required.', 'code': 'access_required'}, 403
        if current_app.config.get('SFI_RECORD_MANAGEMENT') is True:
            from model.sfi_record_management import RecordState
            record=db.session.get(RecordState,('manufacturers',str(association.manufacturer_id)))
            if record and record.archived:
                return {'message':'This organization is archived. Contact SFI.','code':'access_required'},403
        g.manufacturer_id = association.manufacturer_id
        return fn(*args, **kwargs)
    return authorized


def projection(query=''):
    mid = g.manufacturer_id
    manufacturer = db.session.scalar(select(Manufacturer).where(Manufacturer.id == mid))
    programs = db.session.scalars(select(Enrollment).where(Enrollment.manufacturer_id == mid).order_by(Enrollment.id)).all()
    product_query = select(ProductModel).join(Enrollment).where(Enrollment.manufacturer_id == mid)
    if query:
        term = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        product_query = product_query.where(or_(ProductModel.name.ilike(term, escape='\\'), ProductModel.description.ilike(term, escape='\\')))
    products = db.session.scalars(product_query.order_by(ProductModel.id)).all()
    product_ids = [p.id for p in products]
    reports = db.session.scalars(select(TestReport).where(TestReport.manufacturer_id == mid).order_by(TestReport.id)).all()
    tests = db.session.scalars(select(TestEvidence).join(TestReport).where(TestReport.manufacturer_id == mid).order_by(TestEvidence.id)).all()
    enabled=current_app.config.get('SFI_RECORD_MANAGEMENT') is True
    if enabled:
        from record_management import active_predicate
        programs=db.session.scalars(select(Enrollment).where(Enrollment.manufacturer_id==mid,active_predicate('enrollments',Enrollment.id)).order_by(Enrollment.id)).all()
        product_query=product_query.where(active_predicate('products',ProductModel.id),active_predicate('enrollments',Enrollment.id))
        products=db.session.scalars(product_query.order_by(ProductModel.id)).all();product_ids=[p.id for p in products]
        reports=db.session.scalars(select(TestReport).where(TestReport.manufacturer_id==mid,active_predicate('reports',TestReport.id)).order_by(TestReport.id)).all()
        tests=db.session.scalars(select(TestEvidence).where(TestEvidence.report_id.in_([r.id for r in reports]),active_predicate('tests',TestEvidence.id)).order_by(TestEvidence.id)).all()
    # Both ends must belong to the organization, even if a malformed legacy cross-link exists.
    links = db.session.scalars(select(ProductTest).join(ProductModel, ProductTest.product_id == ProductModel.id)
        .join(Enrollment, ProductModel.enrollment_id == Enrollment.id)
        .join(TestEvidence, ProductTest.test_id == TestEvidence.id)
        .join(TestReport, TestEvidence.report_id == TestReport.id)
        .where(Enrollment.manufacturer_id == mid, TestReport.manufacturer_id == mid,
               ProductTest.state == 'source_stated', ProductTest.product_id.in_(product_ids))).all()
    if enabled:
        from model.sfi_record_management import RecordState
        hidden={s.record_key for s in db.session.scalars(select(RecordState).where(RecordState.record_type=='associations',RecordState.archived.is_(True)))}
        visible_tests={t.id for t in tests}
        links=[l for l in links if l.test_id in visible_tests and f'{l.product_id}:{l.test_id}' not in hidden]
    timezone = current_app.config.get('SFI_MANUFACTURER_TIMEZONE', 'America/Los_Angeles')
    today = datetime.now(ZoneInfo(timezone)).date()
    tests_by_id, reports_by_id = {t.id: t for t in tests}, {r.id: r for r in reports}
    names = {p.id: p.name for p in products}
    models_by_report = {}
    for link in links:
        models_by_report.setdefault(tests_by_id[link.test_id].report_id, set()).add(link.product_id)
    test_data = []
    date_reviews={}
    if enabled:
        from model.sfi_record_management import RecordState
        date_reviews={s.record_key:bool(s.details.get('dates_reviewed')) for s in db.session.scalars(
            select(RecordState).where(RecordState.record_type=='tests',RecordState.manufacturer_id==mid))}
    for t in tests:
        report_models = sorted(models_by_report.get(t.report_id, set()))
        reviewed_dates=t.date_state=='confirmed' or date_reviews.get(str(t.id),False)
        test_data.append(dict(id=t.id, report_id=t.report_id, report_number=reports_by_id[t.report_id].number,
            test_type=t.test_type, current_date=t.current_date.isoformat() if t.current_date else None,
            expiration_date=t.expiration_date.isoformat() if t.expiration_date else None,
            current_date_raw=t.current_date_raw, expiration_raw=t.expiration_raw,
            current_date_display=(t.current_date.isoformat() if t.current_date else '') if reviewed_dates else t.current_date_raw,
            expiration_display=(t.expiration_date.isoformat() if t.expiration_date else '') if reviewed_dates else t.expiration_raw,
            status=status(t.expiration_date, today), result=t.result,
            shared=len(report_models) > 1,
            shared_models=[dict(id=i, name=names[i]) for i in report_models]))
    return dict(company=dict(id=manufacturer.id, name=manufacturer.name), as_of=today.isoformat(), timezone=timezone,
        programs=[dict(id=e.id, specification=e.specification, status=e.status) for e in programs],
        products=[dict(id=p.id, name=p.name, description=p.description, program_id=p.enrollment_id,
            classifications=db.session.scalars(select(Classification.source_value).where(Classification.product_id == p.id)).all(),
            variations=db.session.scalars(select(Variation.source_value).where(Variation.product_id == p.id)).all(),
            test_ids=[a.test_id for a in links if a.product_id == p.id]) for p in products],
        reports=[dict(id=r.id, number=r.number, shared_models=[dict(id=i, name=names[i])
            for i in sorted(models_by_report.get(r.id, set()))]) for r in reports], tests=test_data,
        expirations=[t for t in test_data if t['expiration_date'] and today.isoformat() <= t['expiration_date'] <= two_months(today, 2).isoformat()],
        overview=dict(products=len(products), reports=len(reports),
            expiring_soon=sum(t['status'] in ('Expiring soon', 'Expires today') for t in test_data),
            elapsed=sum(t['status'] == 'Elapsed' for t in test_data)), read_only=True)


@portal_api.get('')
@approved
def dashboard():
    return projection()


@portal_api.post('/search')
@approved
def search():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) != {'query'} or not isinstance(body['query'], str) or len(body['query']) > 200:
        return {'message': 'Enter a search of up to 200 characters.', 'code': 'fields'}, 400
    return projection(body['query'].strip())


@portal_api.get('/manufacturers/<int:identifier>')
@approved
def company(identifier):
    if identifier != g.manufacturer_id:
        return {'message': 'Record not found.', 'code': 'not_found'}, 404
    value = projection()
    return {'company': value['company'], 'programs': value['programs']}


@portal_api.get('/products/<int:identifier>')
@approved
def product(identifier):
    row = db.session.scalar(select(ProductModel.id).join(Enrollment).where(
        ProductModel.id == identifier, Enrollment.manufacturer_id == g.manufacturer_id))
    if row is None:
        return {'message': 'Record not found.', 'code': 'not_found'}, 404
    return next(p for p in projection()['products'] if p['id'] == identifier)


@portal_api.get('/reports/<int:identifier>')
@approved
def report(identifier):
    row = db.session.scalar(select(TestReport.id).where(TestReport.id == identifier,
        TestReport.manufacturer_id == g.manufacturer_id))
    if row is None:
        return {'message': 'Record not found.', 'code': 'not_found'}, 404
    value = projection()
    return {'report': next(r for r in value['reports'] if r['id'] == identifier),
            'tests': [t for t in value['tests'] if t['report_id'] == identifier]}


@portal_api.get('/expirations')
@approved
def expirations():
    value = projection()
    return {k: value[k] for k in ('as_of', 'timezone', 'overview', 'expirations')}
