"""Offline legacy Word import. All document-derived output stays private.

wvWare is invoked without a shell and with graphics disabled. Never log its
output: conversion errors can contain document text. No network calls.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from datetime import datetime
from bs4 import BeautifulSoup
from sqlalchemy import select, create_engine, event
from model.sfi_spec import SfiSpec
from model.sfi_manufacturer import (Manufacturer, Enrollment, ProductModel,
    Classification, Variation, TestReport, TestEvidence, ProductTest, SourceDocument, SourceRow)


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(value).hexdigest()


def private_path(path, directory=False):
    path = Path(path).expanduser().resolve()
    if any((parent / '.git').is_file() or (parent / '.git' / 'HEAD').is_file() for parent in (path, *path.parents)):
        raise ValueError('Private storage must be outside Git worktrees')
    if directory:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    else:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path if directory else path.parent, 0o700)
    if path.exists():
        os.chmod(path, 0o700 if directory else 0o600)
    return path


def private_engine(database):
    engine = create_engine(database, hide_parameters=True)
    if engine.url.get_backend_name() == 'sqlite':
        @event.listens_for(engine, 'connect')
        def foreign_keys(connection, _):
            connection.execute('PRAGMA foreign_keys=ON')
    return engine


def extract_document(path, converter='wvWare', config=None):
    command = [str(converter), '-1']
    if config:
        command += ['-x', str(config)]
    command.append(str(Path(path).resolve()))
    process = subprocess.run(command, capture_output=True, timeout=60, cwd=Path(path).resolve().parent)
    if process.returncode or b'<table' not in process.stdout.lower():
        raise ValueError('Local Word conversion failed or no supported tables found')
    return parse_html(process.stdout)


def parse_html(html):
    # lxml repairs the legacy converter's unclosed paragraph tags.
    soup = BeautifulSoup(html, 'lxml')
    paragraphs = [p.get_text(' ', strip=True).replace('\xa0', ' ') for p in soup.select('p') if not p.find_parent('table')]
    tables = []
    for table in soup.select('table'):
        rows = []
        for tr in table.find_all('tr', recursive=False) or table.select('tr'):
            cells = []
            for cell in tr.find_all(['td', 'th'], recursive=False):
                # Preserve line breaks and spans; do not forward-fill empty cells.
                text = cell.get_text('\n', strip=True).replace('\xa0', ' ')
                text = '\n'.join(line.strip() for line in text.splitlines() if line.strip())
                cells.append(dict(text=text, rowspan=int(cell.get('rowspan', 1)), colspan=int(cell.get('colspan', 1))))
            rows.append(cells)
        tables.append(rows)
    return dict(paragraphs=[p for p in paragraphs if p], tables=tables)


def resolve_merged_rows(rows):
    """Expand only explicit Word spans, recording where inherited values came from.

    An ordinary blank cell stays blank. Raw physical rows remain in the source
    document snapshot; resolved source rows retain merge provenance.
    """
    pending = {}
    result = []
    for ri, cells in enumerate(rows):
        grid = {}
        for column, (remaining, cell, origin) in list(pending.items()):
            grid[column] = {**cell, 'inherited_from': origin}
            if remaining == 1:
                del pending[column]
            else:
                pending[column] = (remaining - 1, cell, origin)
        column = 0
        for ci, cell in enumerate(cells):
            while column in grid:
                column += 1
            for offset in range(cell['colspan']):
                grid[column + offset] = dict(cell)
                if cell['rowspan'] > 1:
                    pending[column + offset] = (cell['rowspan'] - 1, cell, [ri, ci])
            column += cell['colspan']
        if any('inherited_from' in cell for cell in grid.values()):
            result.append([grid.get(c, {'text':'', 'rowspan':1, 'colspan':1}) for c in range(max(grid) + 1)])
        else:
            result.append(cells)
    return result


def source_identity(filename):
    match = re.fullmatch(r'(.+?)\s+SFI\s+(\d+\.\d+[A-Z]?)\s+Test Reports on File\.doc', filename, re.I)
    if not match:
        raise ValueError('Filename must identify manufacturer and specification; review source naming locally')
    return match[1].strip(), match[2].upper()


def date_value(raw):
    if not raw:
        return None, 'missing'
    # Legacy records use M/D/YY. Retain raw and flag century interpretation.
    for pattern in ('%m/%d/%Y', '%m/%d/%y', '%Y-%m-%d'):
        try:
            value = datetime.strptime(raw.strip(), pattern).date()
            return value, 'two_digit_year_unconfirmed' if pattern == '%m/%d/%y' else 'source_stated'
        except ValueError:
            pass
    return None, 'ambiguous'


def get_or_add(session, cls, keys, **values):
    obj = session.scalar(select(cls).filter_by(**keys))
    if obj is None:
        obj = cls(**keys, **values)
        session.add(obj)
        session.flush()
    return obj


def test_type(text):
    first = text.splitlines()[0]
    if re.search(r'\btest\b|thermal|flammability|heat|shrink', first, re.I):
        return first.rstrip(':')
    if re.match(r'TPP\s*=', first, re.I):
        return 'TPP (source value: ' + first + ')'
    return None


def product_description(text):
    lines = text.splitlines()
    if len(lines) > 1 and re.search(r'\btest\b|TPP\s*=', lines[0], re.I):
        return '\n'.join(lines[1:])
    return text


def import_document(session, filename, sha256, extracted):
    """Caller owns the transaction. A whole batch can commit or roll back together."""
    previous = session.scalar(select(SourceDocument).filter_by(sha256=sha256))
    if previous:
        return {'skipped': True, 'source_id': previous.id}
    name, specification = source_identity(filename)
    manufacturer = get_or_add(session, Manufacturer, {'identity': digest(name.casefold())}, name=name)
    catalog = session.scalar(select(SfiSpec).filter_by(spec_number=specification).order_by(SfiSpec.id).limit(1))
    enrollment = get_or_add(session, Enrollment, {'manufacturer_id': manufacturer.id, 'specification': specification}, catalog_spec_id=catalog.id if catalog else None)
    doc = SourceDocument(sha256=sha256, filename=filename, manufacturer_id=manufacturer.id, extraction=json.dumps(extracted, ensure_ascii=False))
    session.add(doc); session.flush()
    pending = []
    products = []
    data_rows = 0
    for ti, rows in enumerate(extracted['tables']):
        section = ''
        last_product = None
        for ri, cells in enumerate(resolve_merged_rows(rows)):
            texts = [c['text'] for c in cells]
            source = SourceRow(document_id=doc.id, table_index=ti, row_index=ri, cells=cells, review=[])
            session.add(source)
            if not texts or (ri == 0 and any('report' in t.lower() for t in texts)):
                continue
            if len(cells) == 1 and cells[0]['colspan'] > 1:
                section = texts[0]
                last_product = None
                continue
            if len(cells) < 4:
                source.review = ['Unsupported or merged row: manual review; no association inferred']
                continue
            data_rows += 1
            text, number, current, expiration = texts[:4]
            warnings = []
            current_date, current_state = date_value(current)
            expiration_date, expiration_state = date_value(expiration)
            if current_state != 'source_stated' or expiration_state != 'source_stated':
                warnings.append('Date interpretation: ' + current_state + ' / ' + expiration_state)
            if current_date and expiration_date and expiration_date <= current_date:
                warnings.append('Expiration on or before test date: confirm source dates')
            report = get_or_add(session, TestReport, {'manufacturer_id': manufacturer.id, 'identity': digest(number.strip() if number else [sha256, ti, ri])}, number=number or None)
            kind = test_type(text)
            if not kind:
                warnings.append('Test type missing or unconfirmed')
            if not number:
                warnings.append('Report number missing')
            evidence = get_or_add(session, TestEvidence, {'report_id': report.id, 'identity': digest([text, current, expiration])},
                test_type=kind, description=text, current_date_raw=current, expiration_raw=expiration,
                current_date=current_date, expiration_date=expiration_date,
                date_state='source_stated' if current_state == expiration_state == 'source_stated' else 'needs_review')
            source.test_id = evidence.id
            # A product row carries a product description after a test/TPP line.
            # Material-only rows never manufacture fictional product identities.
            is_product = bool(re.search(r'\b(?:flywheel|suit|clutch|model|product)\b', text, re.I)) and not re.search(r'covers|shrink', text, re.I)
            if is_product:
                description = product_description(text)
                product = get_or_add(session, ProductModel, {'enrollment_id': enrollment.id, 'identity': digest(description)},
                    name=description.splitlines()[0], description=description)
                if product.id not in [p.id for p in products]:
                    products.append(product)
                last_product = product
                get_or_add(session, ProductTest, {'product_id': product.id, 'test_id': evidence.id}, state='source_stated', basis='Same source table row')
                classification = texts[4] if len(texts) > 4 else section
                if classification:
                    get_or_add(session, Classification, {'product_id': product.id, 'source_value': classification})
                else:
                    warnings.append('Specification classification missing')
                warnings.append('Formal product model identifier requires confirmation')
                # Keep entire source material/variation lines, never synthesize attributes.
                for line in description.splitlines():
                    if re.search(r'aluminum|aluminium|steel|fabric|cotton|layer|material|variation|color|colour', line, re.I):
                        get_or_add(session, Variation, {'product_id': product.id, 'kind': 'material_or_variation', 'source_value': line})
            elif last_product and session.scalar(select(ProductTest).filter_by(product_id=last_product.id).join(TestEvidence, ProductTest.test_id==TestEvidence.id).filter(TestEvidence.report_id==report.id)):
                get_or_add(session, ProductTest, {'product_id': last_product.id, 'test_id': evidence.id}, state='source_stated', basis='Same report as preceding product within source section')
            else:
                pending.append((evidence, source))
                warnings.append('Product association unconfirmed; material or component test needs review')
            source.review = warnings
    # Exact source material overlap gives review candidates, never confirmed coverage.
    for evidence, source in pending:
        lines = [line.casefold() for line in evidence.description.splitlines()[1:] if len(line) > 8]
        for product in products:
            if any(line in product.description.casefold() for line in lines):
                get_or_add(session, ProductTest, {'product_id': product.id, 'test_id': evidence.id}, state='needs_review', basis='Matching material description only; coverage unconfirmed')
    session.flush()
    return {'skipped': False, 'source_id': doc.id, 'data_rows': data_rows}


def reconcile(session, source_ids):
    """Private row-level audit: raw source cells next to stored values and links."""
    result = []
    for source_id in source_ids:
        doc = session.get(SourceDocument, source_id)
        rows = session.scalars(select(SourceRow).filter_by(document_id=source_id).order_by(SourceRow.table_index, SourceRow.row_index)).all()
        audit = []
        for row in rows:
            entry = {'table': row.table_index, 'row': row.row_index, 'source_cells': row.cells, 'review': row.review}
            if row.test_id:
                test = session.get(TestEvidence, row.test_id); report = session.get(TestReport, test.report_id)
                stored = [test.description, report.number or '', test.current_date_raw or '', test.expiration_raw or '']
                entry.update(stored_values=stored, matches_source=stored==[c['text'] for c in row.cells[:4]],
                    product_links=[{'product_id': a.product_id, 'state':a.state, 'basis':a.basis} for a in session.scalars(select(ProductTest).filter_by(test_id=test.id))])
            audit.append(entry)
        result.append({'source_id':doc.id, 'filename':doc.filename, 'sha256':doc.sha256, 'rows':audit})
    return result
