"""Bounded local Word decoding into the Phase 2A extraction shape. No network IO."""
import io
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tempfile
import sys
import zipfile
from defusedxml import ElementTree as ET
from manufacturer_import import parse_html

MAX_UPLOAD = 8 * 1024 * 1024
MAX_EXPANDED = 32 * 1024 * 1024
MAX_XML = 8 * 1024 * 1024
MAX_ROWS = 1000
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
OLE = bytes.fromhex('d0cf11e0a1b11ae1')


class DocumentError(ValueError):
    """Messages are fixed interface text, never exception or converter output."""


def package(data):
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        members = archive.infolist()
        if not members or len(members) > 256 or sum(x.file_size for x in members) > MAX_EXPANDED:
            raise DocumentError('The document archive exceeds processing limits.')
        seen = set()
        for item in members:
            p = PurePosixPath(item.filename)
            if (p.is_absolute() or '..' in p.parts or '\\' in item.filename or ':' in item.filename
                or item.filename in seen or item.flag_bits & 1 or (item.external_attr >> 16) & 0o170000 == 0o120000
                or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or item.file_size > MAX_XML or item.file_size / max(item.compress_size, 1) > 200):
                raise DocumentError('Unsafe or oversized document archive.')
            if 'vbaproject' in item.filename.lower() or item.filename.lower().startswith('word/embeddings/'):
                raise DocumentError('Macro-enabled and embedded-object documents are not supported.')
            seen.add(item.filename)
        if not {'[Content_Types].xml', '_rels/.rels', 'word/document.xml'} <= seen:
            raise DocumentError('This is not a Word .docx document.')
        for item in members:
            if item.filename.endswith(('.xml', '.rels')):
                content = archive.read(item)
                if len(content) > MAX_XML:
                    raise DocumentError('The XML document exceeds processing limits.')
                element = ET.fromstring(content)
                if item.filename.endswith('.rels') and any(x.get('TargetMode', '').lower() == 'external' for x in element.iter()):
                    raise DocumentError('Documents with external links or relationships are not supported.')
        types = archive.read('[Content_Types].xml')
        if b'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml' not in types:
            raise DocumentError('This is not a standard, unencrypted Word .docx document.')
        return archive
    except DocumentError:
        raise
    except Exception:
        raise DocumentError('The Word document is corrupted or its XML is unsafe.') from None


def validate(data, filename):
    suffix = Path(filename).suffix.lower()
    if not data or len(data) > MAX_UPLOAD:
        raise DocumentError('Choose a nonempty Word document up to 8 MB.')
    if suffix == '.docx':
        package(data).close()
    elif suffix == '.doc':
        if not data.startswith(OLE):
            raise DocumentError('The file content does not match legacy Word .doc format.')
        try:
            import olefile
            with olefile.OleFileIO(io.BytesIO(data), raise_defects=olefile.DEFECT_INCORRECT) as ole:
                if not ole.exists('WordDocument'):
                    raise DocumentError('The legacy file is not a Word document.')
                header = ole.openstream('WordDocument').read(32)
                if len(header) < 12 or header[:2] != b'\xec\xa5' or int.from_bytes(header[10:12], 'little') & 0x8100:
                    raise DocumentError('Encrypted or unsupported legacy Word documents cannot be processed.')
        except DocumentError:
            raise
        except Exception:
            raise DocumentError('The legacy Word document is corrupted.') from None
    else:
        raise DocumentError('Only legacy Word .doc and modern Word .docx files are supported.')
    return suffix


def bounded(extracted):
    if (not extracted.get('tables') or sum(len(t) for t in extracted['tables']) > MAX_ROWS
        or len(str(extracted)) > 2 * 1024 * 1024):
        raise DocumentError('No supported tables were found, or the document exceeds 1,000 rows.')
    for table in extracted['tables']:
        pending = {}
        for row in table:
            if len(row) > 32 or any(len(c['text']) > 10000 or not 1 <= c['rowspan'] <= MAX_ROWS or not 1 <= c['colspan'] <= 32 for c in row):
                raise DocumentError('The document contains oversized cells or unsupported table spans.')
            occupied = set(pending)
            pending = {c:n-1 for c,n in pending.items() if n>1}
            column = 0
            for cell in row:
                while column in occupied: column += 1
                columns = set(range(column,column+cell['colspan']))
                if column+cell['colspan']>32 or columns & occupied:
                    raise DocumentError('The table grid exceeds 32 columns or has conflicting merges.')
                occupied.update(columns)
                if cell['rowspan']>1:
                    pending.update({c:cell['rowspan']-1 for c in columns})
                column += cell['colspan']
    return extracted


def extract_docx(data):
    archive = package(data)
    try:
        body = ET.fromstring(archive.read('word/document.xml')).find(W+'body')
        if body is None:
            raise DocumentError('No Word document body was found.')
        def text(node):
            return '\n'.join(''.join(x.text or '' if x.tag == W+'t' else '\n' if x.tag == W+'br' else '\t' if x.tag == W+'tab' else '' for x in p.iter()).strip() for p in node.findall(W+'p')).strip()
        paragraphs = [text_node for p in body.findall(W+'p') if (text_node := text_holder(p))]
        tables = []
        for table in body.findall(W+'tbl'):
            if table.findall('.//'+W+'tc/'+W+'tbl'):
                raise DocumentError('Nested tables require a flat Word table before import.')
            rows, active = [], {}
            if len(table.findall(W+'tr'))>MAX_ROWS: raise DocumentError('The document exceeds 1,000 rows.')
            for tr in table.findall(W+'tr'):
                cells, column, continuing = [], 0, {}
                for tc in tr.findall(W+'tc'):
                    props = tc.find(W+'tcPr')
                    span = props.find(W+'gridSpan') if props is not None else None
                    width = int(span.get(W+'val', '1')) if span is not None else 1
                    merge = props.find(W+'vMerge') if props is not None else None
                    if not 1 <= width <= 32:
                        raise DocumentError('Unsupported horizontal table span.')
                    if merge is not None and merge.get(W+'val') != 'restart':
                        if column not in active or active[column][1] != width:
                            raise DocumentError('The document contains an incomplete vertical table merge.')
                        origin = active[column][0]; origin['rowspan'] += 1
                        continuing[column] = active[column]
                    else:
                        cell = dict(text=text(tc), rowspan=1, colspan=width)
                        cells.append(cell)
                        if merge is not None:
                            continuing[column] = (cell, width)
                    column += width
                active = continuing
                rows.append(cells)
            tables.append(rows)
        return bounded(dict(paragraphs=paragraphs, tables=tables))
    except DocumentError:
        raise
    except Exception:
        raise DocumentError('The Word document contains malformed tables.') from None
    finally:
        archive.close()


def text_holder(p):
    return ''.join(x.text or '' if x.tag == W+'t' else '\n' if x.tag == W+'br' else '\t' if x.tag == W+'tab' else '' for x in p.iter()).strip()


def extract_word(path, filename, private_directory, converter='wvWare', config=None):
    data = Path(path).read_bytes()
    suffix = validate(data, filename)
    if suffix == '.docx':
        return extract_docx(data)
    binary = shutil.which(str(converter))
    if not binary:
        raise DocumentError('The local legacy Word converter is unavailable. Use .docx or configure wvWare.')
    # The converter receives no user-controlled file names, shell, URLs, or working directory.
    with tempfile.TemporaryDirectory(prefix='conversion-', dir=private_directory) as folder:
        source = Path(folder)/'source.doc';source.write_bytes(data);source.chmod(0o600)
        output = Path(folder)/'output.html'
        command = [binary, '-1'] + (['-x', str(config)] if config else []) + [str(source)]
        try:
            with output.open('wb') as stream:
                completed = subprocess.run([sys.executable, '-c', 'import resource,os,sys;os.umask(0o077);resource.setrlimit(resource.RLIMIT_CPU,(20,20));resource.setrlimit(resource.RLIMIT_AS,(536870912,536870912));resource.setrlimit(resource.RLIMIT_FSIZE,(4194304,4194304));resource.setrlimit(resource.RLIMIT_NOFILE,(64,64));os.execv(sys.argv[1],sys.argv[1:])', *command], cwd=folder, stdin=subprocess.DEVNULL, stdout=stream,
                    stderr=subprocess.DEVNULL, timeout=25, start_new_session=True,
                    env={k:v for k,v in os.environ.items() if k in ('PATH','LD_LIBRARY_PATH','LANG','LC_ALL')})
            if completed.returncode or output.stat().st_size > 4 * 1024 * 1024:
                raise DocumentError('Local Word conversion failed. The document may be damaged or unsupported.')
            return bounded(parse_html(output.read_bytes()))
        except subprocess.TimeoutExpired:
            raise DocumentError('Legacy Word conversion exceeded the 25-second processing limit.') from None
        except DocumentError:
            raise
        except Exception:
            raise DocumentError('Local Word conversion failed. Try a valid .docx copy.') from None
