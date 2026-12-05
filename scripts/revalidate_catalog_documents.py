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
from catalog import normalize_number, official_url, retain_document_history
from catalog_import import current_document
from catalog_links import validate_links


def private(path):
    path = Path(path).expanduser().resolve()
    if any((p/'.git').is_file() or (p/'.git/HEAD').is_file() for p in (path,*path.parents)):
        raise ValueError('Database, backups and detailed reports must stay outside Git.')
    return path


def revalidate(database, previous_validation, report, apply=False, only_unavailable=False,
               include_legacy=False, cache_directory=None):
    os.umask(0o077)
    database, report = private(database), private(report)
    if not database.is_file():raise ValueError('An existing prepared private database is required.')
    prior=json.loads(Path(previous_validation).read_text())
    old={e['canonical_id']:e for e in prior['entries']}
    with sqlite3.connect('file:'+str(database)+'?mode=ro',uri=True) as c:
        snapshots=dict(c.execute('SELECT spec_number,payload FROM sfi_catalog_entries'))
        legacy=list(c.execute('SELECT spec_number,spec_pdf FROM sfi_specs')) if include_legacy else []
    candidates={}
    for number, path in legacy:
        if path:
            candidates.setdefault(normalize_number(number), []).append(
                'https://www.sfifoundation.com/wp-content/pdfs/' + path.lstrip('/'))
    entries=[]
    numbers=set(snapshots) | {normalize_number(n) for n,_ in legacy}
    for number in sorted(numbers):
        entry=json.loads(snapshots.get(number,'{}'));entry['spec_number']=number
        if only_unavailable and entry.get('document',{}).get('status')=='verified_current' and official_url(entry['document'].get('url')):
            continue
        if candidates.get(number):entry['_candidate_urls']=candidates[number]
        if not official_url((entry.get('document') or {}).get('url')) and official_url(old.get(number,{}).get('url')):
            entry['document']={'status':'not_checked','url':old[number]['url']}
        entries.append(entry)
    if not entries:raise ValueError('No prepared catalog metadata; nothing revalidated.')
    if cache_directory:
        from catalog_review import ReviewFetcher
        fetcher=ReviewFetcher(private(cache_directory))
        result=validate_links(entries, fetcher=fetcher)
        result['http_evidence']=fetcher.evidence
    else:
        result=validate_links(entries)
    for entry in entries:
        doc=entry['document']
        if doc['status']=='verified_current':
            if not official_url(doc.get('url')) or len(doc.get('sha256',''))!=64 or not current_document({**doc,'status':doc.get('document_identity_status')},entry):
                raise ValueError('Validator did not provide complete current-document evidence.')
    result['before_states']=dict(Counter(json.loads(snapshots.get(n,'{}')).get('document',{}).get('status','not_checked') for n in numbers))
    result['applied']=False
    if apply:
        backup=database.with_name(database.name+'.pdf-review-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.bak')
        with sqlite3.connect(database,timeout=30) as c:
            c.execute('BEGIN IMMEDIATE')
            current=dict(c.execute('SELECT spec_number,payload FROM sfi_catalog_entries'))
            if current!=snapshots:raise ValueError('Catalog changed during validation; no results applied.')
            if include_legacy and list(c.execute('SELECT spec_number,spec_pdf FROM sfi_specs'))!=legacy:
                raise ValueError('Canonical mappings changed during validation; no results applied.')
            with sqlite3.connect('file:'+str(database)+'?mode=ro',uri=True) as source,sqlite3.connect(backup) as target:
                source.backup(target)
                if target.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Backup integrity failed.')
            for entry in entries:
                number=entry['spec_number'];payload=json.loads(snapshots.get(number,'{}'));doc=entry['document']
                history=retain_document_history(payload,doc)
                historical={k:v for k,v in old.get(number,{}).items() if k!='canonical_id'}
                if historical and historical not in history:history.append(historical)
                payload['document_history']=history;payload['document']=doc
                c.execute('INSERT INTO sfi_catalog_entries(spec_number,payload) VALUES(?,?) ON CONFLICT(spec_number) DO UPDATE SET payload=excluded.payload',
                          (number,json.dumps(payload,sort_keys=True,ensure_ascii=False)))
            c.commit()
        result.update(applied=True,backup=str(backup))
    states={n:json.loads(snapshots.get(n,'{}')).get('document',{}).get('status','not_checked') for n in numbers}
    states.update({e['spec_number']:e['document']['status'] for e in entries})
    result['after_states']=dict(Counter(states.values()))
    result['selected_entries']=len(entries)
    report.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    report.write_text(json.dumps(result,indent=2)+'\n')
    return dict(applied=result['applied'],before=result['before_states'],after=result['after_states'],checked_urls=result['checked'],backup=result.get('backup'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('database','previous-validation','report'):parser.add_argument('--'+name,required=True)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--only-unavailable',action='store_true',help='Keep every existing approval unchanged.')
    parser.add_argument('--include-legacy',action='store_true',help='Review canonical identities lacking metadata; never infer their revisions.')
    parser.add_argument('--cache-directory',help='Private one-hour HTTP evidence cache; paced requests and bounded retries.')
    print(json.dumps(revalidate(**vars(parser.parse_args()))))
