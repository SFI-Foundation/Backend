#!/usr/bin/env python3
"""Prepare an isolated private copy for automated browser tests; never seed live accounts."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED', '1')
os.environ.setdefault('SFI_DATABASE_URI', 'sqlite://')
from manufacturer_import import private_path
from scripts.manufacturer_local import create_app


def prepare(source, directory):
    os.umask(0o077)
    source = private_path(source, directory=True)
    directory = private_path(directory, directory=True)
    if any(directory.iterdir()) or directory == source:
        raise ValueError('A new empty private test directory is required.')
    with sqlite3.connect('file:' + str(source / 'manufacturer-preview.db') + '?mode=ro', uri=True) as original, sqlite3.connect(directory / 'manufacturer-preview.db') as copied:
        original.backup(copied)
    shutil.copytree(source / 'imports', directory / 'imports')
    configuration = json.loads((source / 'local-configuration.json').read_text())
    if configuration.get('accounts_enabled') is not True:
        raise ValueError('Use the prepared Phase 2C private source.')
    configuration['import_directory'] = str(directory / 'imports')
    staff = json.loads((source / 'staff-credentials.json').read_text())
    with sqlite3.connect(directory / 'manufacturer-preview.db') as connection:
        manufacturers = [r[0] for r in connection.execute('SELECT id FROM sfi_manufacturers ORDER BY id')]
    if len(manufacturers) < 2:
        raise ValueError('Isolation verification needs at least two organizations in this copied database.')
    accounts = {name: dict(uid='access-qa-' + name + '-' + secrets.token_hex(4),
        password=secrets.token_urlsafe(24), name='Isolated QA ' + name) for name in ('alice', 'bob', 'carol', 'dave')}
    (directory / 'browser-config.json').write_text(json.dumps(dict(isolated_access_test=True,
        directory=str(directory), api='http://localhost:8615', staff=staff, accounts=accounts, manufacturers=manufacturers)))
    (directory / 'local-configuration.json').write_text(json.dumps(configuration))
    for path in directory.rglob('*'):
        path.chmod(0o700 if path.is_dir() else 0o600)
    return create_app('sqlite:///' + str(directory / 'manufacturer-preview.db'), configuration)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--directory', required=True, type=Path)
    args = parser.parse_args()
    prepare(args.source, args.directory).run(host='127.0.0.1', port=8615, debug=False, use_reloader=False)
