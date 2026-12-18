"""Read-only public directory with explicit response allowlists and fail-closed reads."""
from functools import wraps
from flask import Blueprint, request, current_app
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from __init__ import db
from model.sfi_manufacturer import Manufacturer, Enrollment
from model.sfi_spec import SfiSpec
from record_management import active_predicate
from manufacturer_directory import stable_id, normalized, specification_map, PROFILE_FIELDS
from record_management import EditError
from catalog import normalize_number
from directory_policy import allowed_provenance

directory_api = Blueprint('sfi_manufacturer_directory', __name__, url_prefix='/api/sfi')


@directory_api.after_request
def headers(response):
    # Withdrawal must take effect on the next request, including detail 404s.
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


def available(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if current_app.config.get('SFI_MANUFACTURER_DIRECTORY') is not True:
            return {'error': 'Directory unavailable', 'code': 'directory_unavailable'}, 503
        try:
            return fn(*args, **kwargs)
        except SQLAlchemyError:
            db.session.rollback()
            return {'error': 'Directory unavailable', 'code': 'directory_unavailable'}, 503
        except EditError:
            raise
        except (ValueError, TypeError, KeyError, AttributeError):
            return {'error': 'Directory unavailable', 'code': 'directory_unavailable'}, 503
    return wrapped


def public_manufacturers():
    return select(Manufacturer).where(Manufacturer.directory_id.is_not(None),
        Manufacturer.directory_provenance.in_(allowed_provenance()),
        Manufacturer.directory_status == 'approved', Manufacturer.directory_visible.is_(True),
        active_predicate('manufacturers', Manufacturer.id))


def public_links(mid=None):
    statement = select(Enrollment).where(Enrollment.directory_status == 'approved',
        Enrollment.directory_visible.is_(True), active_predicate('enrollments', Enrollment.id),
        active_predicate('manufacturers', Enrollment.manufacturer_id))
    if mid is not None:
        statement = statement.where(Enrollment.manufacturer_id == mid)
    specs = specification_map(db.session)
    # MySQL collations may compare strings case-insensitively; publication states
    # must still match the exact approved token at this final boundary.
    return [e for e in db.session.scalars(statement) if e.directory_status == 'approved'
            and specs.get(normalize_number(e.specification)) == e.catalog_spec_id]


def manufacturer_json(obj):
    # Never use to_dict(), ORM row inspection, private name/contact or audit details.
    profile = obj.directory_profile or {}
    return dict(manufacturer_id=obj.directory_id, display_name=profile.get('display_name', ''),
                verification_status='approved',
                **{key: profile[key] for key in sorted(PROFILE_FIELDS - {'display_name'})
                   if isinstance(profile.get(key), str) and profile[key]})


def pagination():
    try:
        page, limit = int(request.args.get('page', '1')), int(request.args.get('limit', '50'))
        if not 1 <= page <= 100000 or not 1 <= limit <= 200:
            raise ValueError()
        return page, limit
    except ValueError:
        raise EditError('page must be 1..100000 and limit must be 1..200.', 'pagination', 400) from None


def page_response(items):
    page, limit = pagination()
    return dict(items=items[(page - 1) * limit:page * limit], total=len(items), page=page, limit=limit)


@directory_api.errorhandler(EditError)
def validation(error):
    return {'error': str(error), 'code': error.code}, error.status


def listing(number=None):
    pagination()
    query = request.args.get('q', '')
    if len(query) > 200:
        raise EditError('q must contain at most 200 characters.', 'query', 400)
    query = normalized(query)
    number = number if number is not None else request.args.get('specification')
    mids = None
    if number is not None:
        from catalog import normalize_number, valid_number
        if len(number) > 64 or not valid_number(normalize_number(number)):
            raise EditError('Invalid specification identifier.', 'identifier', 400)
        number = normalize_number(number)
        if number not in specification_map(db.session):
            return page_response([])
        mids = {e.manufacturer_id for e in public_links() if normalize_number(e.specification) == number}
    rows = db.session.scalars(public_manufacturers()).all()
    items = [manufacturer_json(m) for m in rows if m.directory_status == 'approved'
             and m.directory_provenance in allowed_provenance()
             and (mids is None or m.id in mids)]
    items = [m for m in items if query in normalized(m['display_name'])]
    items.sort(key=lambda m: (normalized(m['display_name']), m['manufacturer_id']))
    return page_response(items)


@directory_api.get('/manufacturers')
@available
def manufacturers():
    return listing()


def find(key):
    try:
        key = stable_id(key)
    except EditError:
        raise EditError('Manufacturer not found.', 'not_found', 404) from None
    obj = db.session.scalar(public_manufacturers().where(Manufacturer.directory_id == key))
    if not obj or obj.directory_status != 'approved' or obj.directory_provenance not in allowed_provenance():
        raise EditError('Manufacturer not found.', 'not_found', 404)
    return obj


@directory_api.get('/manufacturers/<key>')
@available
def manufacturer(key):
    return manufacturer_json(find(key))


@directory_api.get('/manufacturers/<key>/specifications')
@available
def specifications(key):
    obj = find(key)
    links = public_links(obj.id)
    rows = {s.id: s for s in db.session.scalars(select(SfiSpec).where(SfiSpec.id.in_([e.catalog_spec_id for e in links])))}
    items = [dict(id=e.catalog_spec_id, spec_number=normalize_number(e.specification),
                  product_name=rows[e.catalog_spec_id].product_name, verification_status='approved') for e in links]
    items.sort(key=lambda item: (item['spec_number'], item['id']))
    return page_response(items)


@directory_api.get('/specs/<int:id>/manufacturers')
@available
def by_specification(id):
    from catalog import normalize_number
    if not 1 <= id <= 2147483647:
        return {'error': 'Specification not found', 'code': 'not_found'}, 404
    obj = db.session.get(SfiSpec, id)
    if not obj or normalize_number(obj.spec_number) not in specification_map(db.session):
        return {'error': 'Specification not found', 'code': 'not_found'}, 404
    return listing(normalize_number(obj.spec_number))
