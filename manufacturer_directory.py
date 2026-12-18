"""Canonical directory adapters, validation and atomic upserts; no source IO or DDL.

Callers own transactions. Existing private graph, import ledger and record audit
are reused. Public serializers deliberately live separately in the read API.
"""
import csv
import io
import json
import re
import unicodedata
from urllib.parse import urlsplit
from sqlalchemy import select
from catalog import normalize_number, valid_number
from manufacturer_import import digest
from model.sfi_manufacturer import Manufacturer, Enrollment
from model.sfi_spec import SfiSpec, SfiCatalogEntry
from model.sfi_record_management import RecordState
from record_management import audit, image, EditError, archived
from directory_policy import allowed_provenance

STATUSES = ('approved', 'pending', 'on-hold', 'removed', 'unknown', 'suspended')
PROFILE_FIELDS = {'display_name', 'website', 'contact_name', 'email', 'phone', 'address'}
ROW_FIELDS = {'manufacturer_id', 'name', 'status', 'profile', 'specifications', 'existing_manufacturer_id', 'provenance'}
CSV_FIELDS = {'manufacturer_id', 'name', 'status', 'specification', 'relationship_status', 'provenance',
              'existing_manufacturer_id', *PROFILE_FIELDS}
MAX_ROWS = 2000


def normalized(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def stable_id(value):
    if not isinstance(value, str):
        raise EditError('Manufacturer identifier must be text.')
    value = normalized(value)
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{2,63}', value):
        raise EditError('Manufacturer identifier must contain 3..64 ASCII letters, digits, underscores or hyphens.')
    return value


def clean(value, label, maximum=200, required=False):
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise EditError(f'Invalid {label}.')
    value = ' '.join(unicodedata.normalize('NFKC', value).split())
    if required and not value:
        raise EditError(f'{label} is required.')
    return value


def profile(raw, name):
    if not isinstance(raw, dict) or set(raw) - PROFILE_FIELDS:
        raise EditError('Only explicitly designated public profile fields are accepted.')
    result = {key: clean(value, key, 1000 if key == 'address' else 255)
              for key, value in raw.items()}
    result['display_name'] = clean(result.get('display_name', name), 'display_name', 200, True)
    website = result.get('website')
    if website:
        try:
            url = urlsplit(website)
            if url.scheme not in ('https', 'http') or not url.hostname or url.username or url.password or url.port not in (None, 80, 443):
                raise ValueError()
        except ValueError:
            raise EditError('Invalid public website URL.') from None
    if result.get('email') and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', result['email']):
        raise EditError('Invalid public email.')
    return result


def adapt_json(value):
    if not isinstance(value, dict) or set(value) != {'schema_version', 'manufacturers'} or type(value['schema_version']) is not int or value['schema_version'] != 1:
        raise EditError('Expected schema_version 1 and manufacturers array.')
    rows = value['manufacturers']
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
        raise EditError('Provide 1..2000 manufacturer rows.')
    return rows


def adapt_csv(value):
    """Flat rows grouped by stable ID; identical repeated manufacturer fields only.

    Multiple rows per manufacturer represent distinct relationships. Repeated
    relationships are errors; JSON provides explicit duplicate-manufacturer tests.
    """
    reader = csv.DictReader(io.StringIO(value.lstrip('\ufeff')))
    if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames) or set(reader.fieldnames) - CSV_FIELDS or not {'manufacturer_id', 'name'} <= set(reader.fieldnames):
        raise EditError('Invalid CSV columns.')
    grouped = {}
    for index, row in enumerate(reader, 2):
        if index > MAX_ROWS + 1 or None in row or any(v is None for v in row.values()):
            raise EditError('Invalid CSV row or row limit exceeded.')
        key = stable_id(row['manufacturer_id'])
        base = dict(manufacturer_id=key, name=row['name'], status=row.get('status') or 'unknown',
                    provenance=row.get('provenance') or 'unclassified',
                    profile={k: row[k] for k in PROFILE_FIELDS if row.get(k)}, specifications=[])
        if row.get('existing_manufacturer_id'):
            try:
                base['existing_manufacturer_id'] = int(row['existing_manufacturer_id'])
            except ValueError:
                raise EditError(f'Invalid existing identifier at CSV line {index}.') from None
        existing = grouped.setdefault(key, base)
        if {k: v for k, v in existing.items() if k != 'specifications'} != {k: v for k, v in base.items() if k != 'specifications'}:
            raise EditError(f'Conflicting manufacturer values at CSV line {index}.')
        if row.get('specification'):
            existing['specifications'].append(dict(specification=row['specification'], status=row.get('relationship_status') or 'unknown'))
        elif row.get('relationship_status'):
            raise EditError(f'Relationship status without specification at CSV line {index}.')
    return adapt_json(dict(schema_version=1, manufacturers=list(grouped.values())))


def specification_map(session, include_archived=False):
    overlays = {r.spec_number: json.loads(r.payload) for r in session.scalars(select(SfiCatalogEntry))}
    result = {}
    for row in session.scalars(select(SfiSpec).order_by(SfiSpec.id)):
        number = normalize_number(row.spec_number)
        if valid_number(number) and (include_archived or not overlays.get(number, {}).get('archived', False)):
            result.setdefault(number, row.id)
    return result


def directory_image(session, obj):
    kind = 'manufacturers' if isinstance(obj, Manufacturer) else 'enrollments'
    state = session.get(RecordState, (kind, str(obj.id)))
    return dict(id=obj.id, revision=state.revision if state else 0,
                provenance=obj.directory_provenance if kind == 'manufacturers' else None,
                status=obj.directory_status, visible=obj.directory_visible,
                profile=obj.directory_profile if kind == 'manufacturers' else None,
                manufacturer_id=obj.directory_id if kind == 'manufacturers' else obj.manufacturer_id,
                specification=obj.specification if kind == 'enrollments' else None)


def validate(session, rows, statuses=STATUSES):
    """No writes. Errors contain row numbers/codes, never source values."""
    errors, plan, seen, names = [], [], set(), set()
    specs = specification_map(session)
    manufacturers = session.scalars(select(Manufacturer).order_by(Manufacturer.id).with_for_update()).all()
    by_id = {m.directory_id: m for m in manufacturers if m.directory_id}
    targets = set()
    for index, raw in enumerate(rows, 1):
        try:
            if not isinstance(raw, dict) or set(raw) - ROW_FIELDS:
                raise EditError('Invalid manufacturer fields.')
            key = stable_id(raw.get('manufacturer_id'))
            if key in seen:
                raise EditError('Duplicate manufacturer identifier.', 'duplicate')
            seen.add(key)
            name = clean(raw.get('name'), 'name', 200, True)
            if normalized(name) in names:
                raise EditError('Duplicate manufacturer name requires administrative review.', 'ambiguous')
            names.add(normalized(name))
            status = raw.get('status', 'unknown')
            if status not in statuses:
                raise EditError('Invalid manufacturer status.', 'status')
            obj = by_id.get(key)
            existing = raw.get('existing_manufacturer_id')
            if existing is not None:
                if type(existing) is not int or existing < 1:
                    raise EditError('Invalid existing manufacturer identifier.')
                matched = next((m for m in manufacturers if m.id == existing), None)
                if not matched or matched.directory_id not in (None, key) or (obj and obj.id != existing):
                    raise EditError('Existing manufacturer match conflicts.', 'ambiguous')
                obj = matched
            matches = [m for m in manufacturers if normalized(m.name) == normalized(name) and (not obj or m.id != obj.id)]
            if matches:
                raise EditError('Name match requires explicit administrative review and existing_manufacturer_id.', 'ambiguous')
            if obj and obj.id in targets:
                raise EditError('Multiple rows target the same existing manufacturer.', 'duplicate')
            if obj:
                targets.add(obj.id)
                if archived(session, 'manufacturers', obj):
                    raise EditError('Restore archived manufacturer before directory edits.', 'archived')
            provenance = raw.get('provenance', obj.directory_provenance if obj else 'unclassified')
            if provenance not in allowed_provenance(session):
                raise EditError('Provenance is unavailable in this runtime.', 'provenance')
            if obj and obj.directory_provenance == 'synthetic' and provenance != 'synthetic':
                raise EditError('Synthetic provenance cannot be reclassified as customer data.', 'provenance')
            links, seen_links = [], set()
            raw_links = raw.get('specifications', [])
            if not isinstance(raw_links, list) or len(raw_links) > 500:
                raise EditError('Invalid specifications array.')
            for link in raw_links:
                if not isinstance(link, dict) or set(link) - {'specification', 'status'} or not isinstance(link.get('specification'), str):
                    raise EditError('Invalid specification relationship fields.')
                number = normalize_number(link['specification'])
                if number not in specs:
                    raise EditError('Unknown or unavailable specification.', 'unknown_specification')
                if number in seen_links:
                    raise EditError('Duplicate specification relationship.', 'duplicate')
                seen_links.add(number)
                link_status = link.get('status', 'unknown')
                if link_status not in statuses:
                    raise EditError('Invalid relationship status.', 'status')
                legacy = session.scalars(select(Enrollment).where(Enrollment.manufacturer_id == obj.id)).all() if obj else []
                matches = [e for e in legacy if normalize_number(e.specification) == number]
                if len(matches) > 1:
                    raise EditError('Ambiguous legacy specification relationships require review.', 'ambiguous')
                enrollment = matches[0] if matches else None
                if enrollment and archived(session, 'enrollments', enrollment):
                    raise EditError('Restore archived enrollment before directory edits.', 'archived')
                links.append(dict(specification=number, status=link_status, catalog_spec_id=specs[number],
                                  existing_id=enrollment.id if enrollment else None,
                                  before=directory_image(session, enrollment) if enrollment else None))
            plan.append(dict(manufacturer_id=key, name=name, status=status, provenance=provenance, profile=profile(raw.get('profile', {}), name),
                             existing_id=obj.id if obj else None, before=directory_image(session, obj) if obj else None,
                             specifications=links))
        except EditError as error:
            errors.append(dict(row=index, code=error.code, message=str(error)))
    return dict(valid=not errors, rows=len(rows), errors=errors, plan=plan,
                snapshot=digest(plan), inserted=sum(not r['existing_id'] for r in plan),
                matched=sum(bool(r['existing_id']) for r in plan))


def apply(session, report, actor_id, reason, import_id=None):
    if not report['valid']:
        raise EditError('Resolve validation errors before importing.')
    counts = dict(inserted=0, updated=0, relationships_inserted=0, relationships_updated=0, unchanged=0)
    for row in report['plan']:
        obj = session.get(Manufacturer, row['existing_id']) if row['existing_id'] else None
        before = image(session, 'manufacturers', obj) if obj else {}
        created = obj is None
        if created:
            obj = Manufacturer(name=row['name'], identity=digest(row['name'].casefold()))
            session.add(obj)
        if row['provenance'] not in allowed_provenance(session):
            raise EditError('Provenance is unavailable in this runtime.', 'provenance')
        changed = created or (obj.directory_id, obj.directory_status, obj.directory_profile, obj.directory_provenance) != (row['manufacturer_id'], row['status'], row['profile'], row['provenance'])
        if changed:
            obj.directory_id, obj.directory_status, obj.directory_profile = row['manufacturer_id'], row['status'], row['profile']
            obj.directory_provenance = row['provenance']
            obj.directory_visible = False
            session.flush()
            audit(session, 'manufacturers', obj, before, 'directory_import' if import_id else 'directory_update', reason, actor_id, import_id=import_id)
            counts['inserted' if created else 'updated'] += 1
        else:
            counts['unchanged'] += 1
        relationships_changed = False
        for link in row['specifications']:
            enrollment = session.get(Enrollment, link['existing_id']) if link['existing_id'] else None
            before = image(session, 'enrollments', enrollment) if enrollment else {}
            created = enrollment is None
            if created:
                enrollment = Enrollment(manufacturer_id=obj.id, specification=link['specification'], catalog_spec_id=link['catalog_spec_id'])
                session.add(enrollment)
            if created or enrollment.directory_status != link['status'] or enrollment.catalog_spec_id != link['catalog_spec_id']:
                relationships_changed = True
                enrollment.directory_status = link['status']
                enrollment.catalog_spec_id = link['catalog_spec_id']
                enrollment.directory_visible = False
                session.flush()
                audit(session, 'enrollments', enrollment, before, 'directory_import' if import_id else 'directory_update', reason, actor_id, import_id=import_id)
                counts['relationships_inserted' if created else 'relationships_updated'] += 1
        if relationships_changed and not changed:
            audit(session, 'manufacturers', obj, image(session, 'manufacturers', obj),
                  'directory_import' if import_id else 'directory_update', reason, actor_id, import_id=import_id)
    return counts


def publish(session, key, visible, revision, actor_id, reason, specification=None):
    obj = session.scalar(select(Manufacturer).where(Manufacturer.directory_id == stable_id(key)).with_for_update())
    if not obj:
        raise EditError('Manufacturer not found.', 'not_found', 404)
    if visible and obj.directory_provenance not in allowed_provenance(session):
        raise EditError('This provenance cannot be published in this runtime.', 'provenance')
    kind = 'manufacturers'
    if specification is not None:
        number = normalize_number(specification)
        matches = [e for e in session.scalars(select(Enrollment).where(Enrollment.manufacturer_id == obj.id)) if normalize_number(e.specification) == number]
        if len(matches) != 1:
            raise EditError('Relationship not found or ambiguous.', 'not_found', 404)
        obj, kind = matches[0], 'enrollments'
        if visible and (number not in specification_map(session) or obj.catalog_spec_id != specification_map(session)[number]):
            raise EditError('Specification is unavailable.')
    current = directory_image(session, obj)
    if type(revision) is not int or current['revision'] != revision:
        raise EditError('Record changed; reload before publication.', 'conflict', 409)
    if type(visible) is not bool:
        raise EditError('visible must be boolean.')
    if visible and (obj.directory_status != 'approved' or archived(session, kind, obj)):
        raise EditError('Only approved, active records are eligible for publication.')
    before = image(session, kind, obj)
    obj.directory_visible = visible
    audit(session, kind, obj, before, 'directory_publish' if visible else 'directory_withdraw', reason, actor_id)
    return directory_image(session, obj)
