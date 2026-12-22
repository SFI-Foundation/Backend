"""Private source facts for the existing report/record-state and reminder graph.

No approval is inferred from uploads, directory publication or calculated dates.
All dates here are source facts; notification dates are calculated separately.
"""
from datetime import date
import re
from record_management import EditError

KINDS = ('testing', 'retesting', 'certification_expiration')
CERTIFICATION_STATES = ('unverified', 'pending', 'approved', 'expired', 'renewed')
LIFECYCLES = ('active', 'held', 'removed')


def validate_facts(value):
    if not isinstance(value, dict) or set(value) != {'status', 'lifecycle', 'deadlines', 'basis'}:
        raise EditError('Provide certification status, lifecycle, deadlines and verification basis.')
    if value['status'] not in CERTIFICATION_STATES or value['lifecycle'] not in LIFECYCLES:
        raise EditError('Invalid certification state.')
    basis = value['basis']
    if not isinstance(basis, str) or not basis.strip() or len(basis) > 2000:
        raise EditError('Provide a source or staff verification basis.')
    rows = value['deadlines']
    if not isinstance(rows, list) or len(rows) > len(KINDS):
        raise EditError('Provide at most one source date per deadline kind.')
    clean = []; seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'kind', 'date', 'verification', 'source'}:
            raise EditError('Invalid source deadline fields.')
        kind = row['kind']; raw = row['date']; verification = row['verification']; source = row['source']
        if kind not in KINDS or kind in seen or verification not in ('missing', 'unverified', 'confirmed'):
            raise EditError('Invalid or duplicate source deadline.')
        if not isinstance(source, str) or len(source) > 2000:
            raise EditError('Invalid deadline source provenance.')
        if raw is not None:
            try:
                if not isinstance(raw, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw):
                    raise ValueError()
                date.fromisoformat(raw)
            except ValueError:
                raise EditError('Use an explicit valid YYYY-MM-DD source date or null.') from None
        if (verification == 'missing') != (raw is None) or verification == 'confirmed' and not source.strip():
            raise EditError('Confirmed dates require provenance; unknown dates must remain missing.')
        seen.add(kind); clean.append(dict(kind=kind, date=raw, verification=verification, source=source.strip()))
    return dict(status=value['status'], lifecycle=value['lifecycle'], deadlines=clean, basis=basis.strip())


def deadline_status(value, confirmed, reference):
    if value is None:
        return 'missing'
    if not confirmed:
        return 'needs_review'
    try:
        day = date.fromisoformat(value)
    except (ValueError, TypeError):
        return 'needs_review'
    return 'elapsed' if day < reference else 'today' if day == reference else 'upcoming'


def project_facts(facts, reference):
    facts = facts or dict(status='unverified', lifecycle='active', deadlines=[], basis='')
    return dict(status=facts['status'], lifecycle=facts['lifecycle'],
                deadlines=[dict(kind=r['kind'], date=r['date'], verification=r['verification'],
                                status=deadline_status(r['date'], r['verification'] == 'confirmed', reference))
                           for r in facts['deadlines']])
