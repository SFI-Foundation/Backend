#!/usr/bin/env python3
"""Recheck every prepared catalog entry without reimporting or approving archives.

Prior evidence supplies official candidate URLs and history only. Every current
approval comes from the existing live identity/revision validator. SQLite repair
is explicit, backed up, and refuses concurrent catalog changes.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED', '1')
os.environ.setdefault('SFI_DATABASE_URI', 'sqlite://')
from catalog import official_url, retain_document_history
from catalog_import import current_document
from catalog_links import validate_links


def private(path):
    path = Path(path).expanduser().resolve()
    if any((p/'.git').is_file() or (p/'.git/HEAD').is_file() for p in (path,*path.parents)):
        raise ValueError('Database, backups and detailed reports must stay outside Git.')
    return path


def revalidate(database, previous_validation, report, apply=False):
    os.umask(0o077)
    database, report = private(database), private(report)
    if not database.is_file():raise ValueError('An existing prepared private database is required.')
    prior=json.loads(Path(previous_validation).read_text())
    old={e['canonical_id']:e for e in prior['entries']}
    with sqlite3.connect('file:'+str(database)+'?mode=ro',uri=True) as c:
        snapshots=dict(c.execute('SELECT spec_number,payload FROM sfi_catalog_entries'))
    entries=[]
    for number,raw in snapshots.items():
        entry=json.loads(raw);entry['spec_number']=number
        if not official_url((entry.get('document') or {}).get('url')) and official_url(old.get(number,{}).get('url')):
            entry['document']={'status':'not_checked','url':old[number]['url']}
        entries.append(entry)
    if not entries:raise ValueError('No prepared catalog metadata; nothing revalidated.')
    result=validate_links(entries)
    for entry in entries:
        doc=entry['document']
        if doc['status']=='verified_current':
            if not official_url(doc.get('url')) or len(doc.get('sha256',''))!=64 or not current_document({**doc,'status':doc.get('document_identity_status')},entry):
                raise ValueError('Validator did not provide complete current-document evidence.')
    result['before_states']=dict(Counter(json.loads(raw).get('document',{}).get('status','not_checked') for raw in snapshots.values()))
    result['applied']=False
    if apply:
        backup=database.with_name(database.name+'.pdf-review-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.bak')
        with sqlite3.connect(database,timeout=30) as c:
            c.execute('BEGIN IMMEDIATE')
            current=dict(c.execute('SELECT spec_number,payload FROM sfi_catalog_entries'))
            if current!=snapshots:raise ValueError('Catalog changed during validation; no results applied.')
            with sqlite3.connect('file:'+str(database)+'?mode=ro',uri=True) as source,sqlite3.connect(backup) as target:
                source.backup(target)
                if target.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Backup integrity failed.')
            for entry in entries:
                number=entry['spec_number'];payload=json.loads(snapshots[number]);doc=entry['document']
                history=retain_document_history(payload,doc)
                historical={k:v for k,v in old.get(number,{}).items() if k!='canonical_id'}
                if historical and historical not in history:history.append(historical)
                payload['document_history']=history;payload['document']=doc
                c.execute('UPDATE sfi_catalog_entries SET payload=? WHERE spec_number=?',(json.dumps(payload,sort_keys=True,ensure_ascii=False),number))
            c.commit()
        result.update(applied=True,backup=str(backup))
    result['after_states']=dict(Counter(e['document']['status'] for e in entries))
    report.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    report.write_text(json.dumps(result,indent=2)+'\n')
    return dict(applied=result['applied'],before=result['before_states'],after=result['after_states'],checked_urls=result['checked'],backup=result.get('backup'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('database','previous-validation','report'):parser.add_argument('--'+name,required=True)
    parser.add_argument('--apply',action='store_true')
    print(json.dumps(revalidate(**vars(parser.parse_args()))))
