#!/usr/bin/env python3
"""Import local legacy .doc tables atomically; emit counts only to the console."""
import argparse
import json
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED', '1')
os.environ.setdefault('SFI_DATABASE_URI', 'sqlite://')
from sqlalchemy import create_engine, select, func, inspect
from sqlalchemy.orm import Session
from manufacturer_import import private_engine, private_path, extract_document, digest, import_document, reconcile
from model.sfi_manufacturer import upgrade, TABLES


def run(args):
    os.umask(0o077)
    folder = private_path(args.sources, directory=True)
    database = private_path(args.database)
    report = private_path(args.report)
    engine = private_engine('sqlite:///' + str(database))
    if inspect(engine).has_table('sfi_record_states'):
        engine.dispose()
        raise ValueError('Managed records must use the authorized staff import-review workflow so changes and history remain atomic.')
    upgrade(engine)
    files = sorted([*folder.glob('*.doc'), *folder.glob('*.docx')])
    if not files:
        raise ValueError('No legacy Word documents found')
    # Convert all inputs before writing. A failure rolls back the entire batch.
    extracted = [(f, digest(f.read_bytes()), extract_document(f,args.converter,args.converter_config)) for f in files]
    with Session(engine) as session, session.begin():
        results = [import_document(session, f.name, sha, data) for f,sha,data in extracted]
        audit = reconcile(session, [r['source_id'] for r in results])
        if any(not row.get('matches_source', True) for d in audit for row in d['rows']):
            raise ValueError('Reconciliation mismatch; transaction rolled back')
    with Session(engine) as session:
        totals = {cls.__tablename__:session.scalar(select(func.count()).select_from(cls)) for cls in TABLES}
    report.write_text(json.dumps({'documents':audit, 'totals':totals},indent=2,ensure_ascii=False)+'\n')
    private_path(database); private_path(report)
    print(json.dumps({'documents':len(files),'skipped':sum(r['skipped'] for r in results),'totals':totals,'reconciled':True}))


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--sources',required=True,type=Path)
    p.add_argument('--database',required=True,type=Path,help='Private SQLite path in ignored instance/sfi or explicit private QA storage')
    p.add_argument('--report',required=True,type=Path)
    p.add_argument('--converter',default='wvWare')
    p.add_argument('--converter-config')
    args=p.parse_args()
    try:
        run(args)
    except Exception:
        # No source values, file names, SQL parameters, or converter output in logs.
        print('Import failed; no partial batch committed. Check local inputs and converter configuration.',file=sys.stderr)
        sys.exit(1)
