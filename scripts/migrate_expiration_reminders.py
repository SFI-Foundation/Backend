#!/usr/bin/env python3
"""Back up existing private SQLite records, then add Phase 2E tables and policy defaults."""
import os
import sys
import argparse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED','1');os.environ.setdefault('SFI_DATABASE_URI','sqlite://')
from scripts.migrate_record_management import migrate as backup_migrate
from manufacturer_import import private_engine, private_path
from model.sfi_expiration import upgrade


def migrate(path):
    path=private_path(path)
    backup_migrate(path)  # Existing verified private backup before any additive DDL.
    engine=private_engine('sqlite:///'+str(path))
    try:upgrade(engine)
    finally:engine.dispose()
    print('Repeatable Phase 2E migration complete. No business records or notification deliveries created.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',required=True,type=Path)
    migrate(p.parse_args().database)
