#!/usr/bin/env python3
"""Copy the approved private database/uploads, back up, migrate and prove preservation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED','1');os.environ.setdefault('SFI_DATABASE_URI','sqlite://')
from manufacturer_import import private_path
from scripts.migrate_record_management import migrate


def fingerprints(connection):
    tables=[r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {table:hashlib.sha256(json.dumps(sorted(connection.execute('SELECT * FROM "'+table+'"').fetchall(),key=repr),ensure_ascii=False,default=str).encode()).hexdigest() for table in tables}


def prepare(source,directory):
    os.umask(0o077);source=private_path(source,directory=True);directory=private_path(directory,directory=True)
    if source==directory or any(directory.iterdir()):raise ValueError('A new empty private destination is required.')
    original=source/'manufacturer-preview.db';database=directory/'manufacturer-preview.db'
    with sqlite3.connect('file:'+str(original)+'?mode=ro',uri=True) as src,sqlite3.connect(database) as dst:
        baseline=fingerprints(src);src.backup(dst)
    shutil.copytree(source/'imports',directory/'imports')
    if (source/'staff-credentials.json').is_file():
        shutil.copyfile(source/'staff-credentials.json',directory/'staff-credentials.json')
    config=json.loads((source/'local-configuration.json').read_text())
    if not(config.get('accounts_enabled') is True and config.get('imports_enabled') is True):raise ValueError('Use the approved Phase 2C source.')
    config.update(record_management_enabled=True,import_directory=str(directory/'imports'))
    (directory/'local-configuration.json').write_text(json.dumps(config,indent=2))
    migrate(database)
    with sqlite3.connect('file:'+str(database)+'?mode=ro',uri=True) as c:
        current=fingerprints(c);assert all(current[t]==v for t,v in baseline.items())
        assert c.execute('pragma integrity_check').fetchone()[0]=='ok';assert not c.execute('pragma foreign_key_check').fetchall()
        assert c.execute('select count(*) from sfi_record_audit').fetchone()[0]==0
    manifest=dict(source=str(original),source_database_sha256=hashlib.sha256(original.read_bytes()).hexdigest(),tables=baseline,
        uploads={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in (source/'imports').iterdir() if f.is_file()},preserved=True)
    (directory/'preservation-baseline.json').write_text(json.dumps(manifest,indent=2))
    for path in directory.rglob('*'):path.chmod(0o700 if path.is_dir() else 0o600)
    print('Phase 2D private copy prepared; all pre-existing tables and upload bytes preserved. No records or accounts seeded.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--source',required=True,type=Path);parser.add_argument('--directory',required=True,type=Path)
    a=parser.parse_args();prepare(a.source,a.directory)
