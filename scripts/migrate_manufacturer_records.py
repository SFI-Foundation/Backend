#!/usr/bin/env python3
"""Explicit additive migration for an existing private local SQLite sandbox."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED','1')
os.environ.setdefault('SFI_DATABASE_URI','sqlite://')
from sqlalchemy import create_engine
from manufacturer_import import private_engine, private_path
from model.sfi_spec import SfiSpec
from model.sfi_manufacturer import upgrade

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--database',type=Path,required=True)
    args=p.parse_args();os.umask(0o077)
    database=private_path(args.database)
    if not database.is_file():p.error('Existing private SQLite sandbox required')
    backup=private_path(database.with_suffix('.'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.bak'))
    with sqlite3.connect(database) as source, sqlite3.connect(backup) as target:source.backup(target)
    engine=private_engine('sqlite:///'+str(database))
    upgrade(engine)
    private_path(backup)
    print('Manufacturer schema ready; private backup created; legacy tables preserved.')
