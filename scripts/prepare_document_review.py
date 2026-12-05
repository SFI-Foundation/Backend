#!/usr/bin/env python3
"""Explicitly create a disposable private Phase 2B database copy. Never reseed."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED','1');os.environ.setdefault('SFI_DATABASE_URI','sqlite://')
from manufacturer_import import private_path,private_engine
from model.sfi_import import upgrade
from model.user import User  # register existing user FK metadata

def prepare(source,directory,converter='wvWare',converter_config=None,converter_library_path=None):
    os.umask(0o077)
    source=private_path(source,directory=True);directory=private_path(directory,directory=True)
    database=directory/'manufacturer-preview.db';configuration=directory/'local-configuration.json'
    if database.exists() or configuration.exists():raise ValueError('Destination must be new; existing state is preserved')
    with sqlite3.connect('file:'+str(source/'manufacturer-preview.db')+'?mode=ro',uri=True) as original,sqlite3.connect(database) as target:original.backup(target)
    database.chmod(0o600)
    engine=private_engine('sqlite:///'+str(database));upgrade(engine);engine.dispose()
    config=json.loads((source/'local-configuration.json').read_text());config.update(imports_enabled=True,import_directory=str(directory/'imports'),word_converter=converter,word_converter_config=converter_config,word_converter_library_path=converter_library_path)
    private_path(directory/'imports',directory=True)
    configuration.write_text(json.dumps(config,indent=2)+'\n');configuration.chmod(0o600)
    if (source/'staff-credentials.json').is_file():
        shutil.copyfile(source/'staff-credentials.json',directory/'staff-credentials.json')
        (directory/'staff-credentials.json').chmod(0o600)
    print('Disposable private review copy prepared; actual manufacturer database is unchanged.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',required=True,type=Path);p.add_argument('--directory',required=True,type=Path)
    p.add_argument('--converter',default='wvWare');p.add_argument('--converter-config');p.add_argument('--converter-library-path');a=p.parse_args();prepare(a.source,a.directory,a.converter,a.converter_config,a.converter_library_path)
