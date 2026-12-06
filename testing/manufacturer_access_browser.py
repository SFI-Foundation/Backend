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


def synthetic_source(directory):
    """Build fixtures in temporary storage; never read a real account or source DB."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests'))
    from test_expiration_reminders import ExpirationTests
    from __init__ import db
    from model.sfi_spec import SfiSpec
    fixture = ExpirationTests()
    fixture.setUp()
    try:
        with fixture.app.app_context():
            if not SfiSpec.query.filter_by(spec_number='1.1').first():
                db.session.add(SfiSpec(spec_number='1.1', product_name='Synthetic test program', category='Synthetic QA'))
                db.session.commit()
            db.session.remove()
            db.engine.dispose()
        original = Path(fixture.uri.removeprefix('sqlite:///'))
        with sqlite3.connect(original) as source, sqlite3.connect(directory / 'manufacturer-preview.db') as target:
            source.backup(target)
        shutil.copytree(Path(fixture.config['import_directory']), directory / 'imports')
        return dict(fixture.config)
    finally:
        fixture.doCleanups()


def prepare(source, directory):
    os.umask(0o077)
    source = private_path(source, directory=True) if source is not None else None
    directory = private_path(directory, directory=True)
    if any(directory.iterdir()) or directory == source:
        raise ValueError('A new empty private test directory is required.')
    if source is None:
        configuration = synthetic_source(directory)
    else:
        with sqlite3.connect('file:' + str(source / 'manufacturer-preview.db') + '?mode=ro', uri=True) as original, sqlite3.connect(directory / 'manufacturer-preview.db') as copied:
            original.backup(copied)
        shutil.copytree(source / 'imports', directory / 'imports')
        configuration = json.loads((source / 'local-configuration.json').read_text())
    if configuration.get('accounts_enabled') is not True:
        raise ValueError('Use the prepared Phase 2C private source.')
    configuration['import_directory'] = str(directory / 'imports')
    # The former live staff credential file is intentionally gone. A synthetic
    # identity is created ONLY in this new disposable database, never its source.
    from __init__ import db
    from model.user import User
    from model.group import SfiGroup
    staff = dict(uid='access-qa-staff-' + secrets.token_hex(6), password=secrets.token_urlsafe(32))
    configuration.update(secret_key=secrets.token_urlsafe(48), staff_uids=[staff['uid']], administrator_uid=staff['uid'])
    application = create_app('sqlite:///' + str(directory / 'manufacturer-preview.db'), configuration)
    with application.app_context():
        user = User(name='Synthetic readiness staff', uid=staff['uid'], password=staff['password'], role='Admin')
        group = SfiGroup.by_name('administrators')
        if group is None:
            group = SfiGroup(name='administrators', can_manage_users=True, can_manage_groups=True,
                can_approve_gear=True, can_view_all_gear=True)
            db.session.add(group)
        group.members.append(user)
        db.session.add(user)
        db.session.commit()
        db.session.remove()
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
    return application


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--source', type=Path)
    inputs.add_argument('--synthetic', action='store_true', help='Use only newly generated synthetic fixtures')
    parser.add_argument('--directory', required=True, type=Path)
    args = parser.parse_args()
    prepare(args.source, args.directory).run(host='127.0.0.1', port=8615, debug=False, use_reloader=False)
