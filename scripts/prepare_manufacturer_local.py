#!/usr/bin/env python3
"""Prepare a NEW private localhost sandbox using an existing administrator.

The database and configuration stay untracked in private storage, with 0600 permissions.
Does not enable synthetic role-switch login or change any existing database.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED','1')
os.environ.setdefault('SFI_DATABASE_URI','sqlite://')
from scripts.phase1_local import prepare
from scripts.migrate_sfi_catalog import upgrade as catalog_upgrade
from manufacturer_import import private_engine, private_path
from model.sfi_manufacturer import upgrade
from __init__ import db
from scripts.local_administrator import copy_administrator


def prepare_private(folder, administrator_database, administrator_uid):
    os.umask(0o077)
    folder=private_path(folder,directory=True)
    database=folder/'manufacturer-preview.db'
    configuration=folder/'local-configuration.json'
    credentials=folder/'staff-credentials.json'
    if any(p.exists() for p in (database,configuration,credentials)):
        raise ValueError('Preparation requires new paths; existing state preserved')
    uri='sqlite:///'+str(database)
    prepare(uri)
    engine=private_engine(uri)
    catalog_upgrade(engine)
    # Existing user/profile/settings/group metadata, no main.py startup seeds.
    db.metadata.create_all(engine)
    upgrade(engine)
    engine.dispose()
    copy_administrator(administrator_database, database, administrator_uid)
    configuration.write_text(json.dumps({'enabled':True,'secret_key':secrets.token_urlsafe(48),
        'administrator_uid':administrator_uid,'staff_uids':[administrator_uid],
        'disabled_login_uids':[]},indent=2)+'\n')
    for path in (database,configuration):
        private_path(path)
    print('Private local sandbox prepared using the existing administrator identity.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--directory',required=True,type=Path)
    p.add_argument('--administrator-database',required=True,type=Path)
    p.add_argument('--administrator-uid',required=True)
    a=p.parse_args()
    try:
        prepare_private(a.directory, a.administrator_database, a.administrator_uid)
    except Exception:
        p.exit(1, 'Preparation failed; inspect private paths and administrator permissions.\n')
