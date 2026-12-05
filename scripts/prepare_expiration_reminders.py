#!/usr/bin/env python3
"""Preserve Phase 2D business tables and source bytes in a private Phase 2E copy."""
import os,sys,json,sqlite3,shutil,hashlib,argparse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED','1');os.environ.setdefault('SFI_DATABASE_URI','sqlite://')
from manufacturer_import import private_path
from scripts.prepare_record_management import fingerprints
from scripts.migrate_expiration_reminders import migrate


def prepare(source,directory):
    os.umask(0o077);source=private_path(source,directory=True);directory=private_path(directory,directory=True)
    if source==directory or any(directory.iterdir()):raise ValueError('Use a new empty private destination.')
    database=directory/'manufacturer-preview.db'
    with sqlite3.connect('file:'+str(source/'manufacturer-preview.db')+'?mode=ro',uri=True) as src,sqlite3.connect(database) as dst:
        before=fingerprints(src);src.backup(dst)
    shutil.copytree(source/'imports',directory/'imports')
    if (source/'staff-credentials.json').is_file():
        shutil.copyfile(source/'staff-credentials.json',directory/'staff-credentials.json')
    cfg=json.loads((source/'local-configuration.json').read_text())
    if cfg.get('record_management_enabled') is not True:raise ValueError('Use the approved Phase 2D source.')
    cfg.update(expiration_reminders_enabled=True,import_directory=str(directory/'imports'))
    (directory/'local-configuration.json').write_text(json.dumps(cfg,indent=2))
    migrate(database)
    with sqlite3.connect('file:'+str(database)+'?mode=ro',uri=True) as c:
        after=fingerprints(c);assert all(after[t]==v for t,v in before.items())
        assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
    manifest=dict(preserved=True,tables=before,source=str(source),uploads={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (source/'imports').iterdir() if p.is_file()})
    (directory/'preservation-baseline.json').write_text(json.dumps(manifest,indent=2))
    for p in directory.rglob('*'):p.chmod(0o700 if p.is_dir() else 0o600)
    print(json.dumps(dict(preserved=True,preexisting_tables=len(before),business_records_seeded=0,live_delivery=False)))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',type=Path,required=True);p.add_argument('--directory',type=Path,required=True)
    a=p.parse_args();prepare(a.source,a.directory)
