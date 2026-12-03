#!/usr/bin/env python3
"""Prepare a NEW private localhost sandbox and password-protected staff account.

Credentials and the database are written only outside Git, with 0600 permissions.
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
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from scripts.phase1_local import prepare
from scripts.migrate_sfi_catalog import upgrade as catalog_upgrade
from manufacturer_import import private_engine, private_path
from model.sfi_manufacturer import upgrade
from __init__ import db
from model.user import User


def prepare_private(folder):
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
    password=secrets.token_urlsafe(32)
    with Session(engine) as session, session.begin():
        session.add(User(name='Local SFI Staff',uid='sfi-local-staff',password=password,role='Admin'))
    configuration.write_text(json.dumps({'enabled':True,'secret_key':secrets.token_urlsafe(48),'staff_uids':['sfi-local-staff']},indent=2)+'\n')
    credentials.write_text(json.dumps({'uid':'sfi-local-staff','password':password},indent=2)+'\n')
    for path in (database,configuration,credentials):
        private_path(path)
    print('Private local sandbox prepared. Credentials saved privately beside database.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--directory',required=True,type=Path)
    a=p.parse_args()
    prepare_private(a.directory)
