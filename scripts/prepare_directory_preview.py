"""Explicitly prepare a NEW isolated fictional directory preview, never customer data."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED', '1')
os.environ.setdefault('SFI_DATABASE_URI', 'sqlite://')
from scripts.phase1_local import prepare
from scripts.manufacturer_local import create_app
from scripts.migrate_sfi_catalog import upgrade as catalog_upgrade
from scripts.migrate_manufacturer_directory import upgrade
from storage_paths import private_path, StoragePaths
from __init__ import app as configured_app, db
from model.user import User
from sqlalchemy import create_engine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--synthetic', action='store_true', required=True)
    args = parser.parse_args()
    if configured_app.config.get('IS_PRODUCTION') is True:
        parser.error('Synthetic fixture preparation is forbidden in production')
    folder = args.directory.resolve()
    root = StoragePaths.resolve().root
    if not folder.is_relative_to(root) or folder.exists():
        parser.error('Use a new isolated directory inside configured instance/sfi storage.')
    folder = private_path(folder, directory=True)
    database = folder / 'directory-preview.db'
    configuration = folder / 'directory-preview.json'
    credentials = folder / 'fictional-staff-credentials.json'
    config = dict(enabled=True, directory_enabled=True, synthetic_directory=True,
                  secret_key=secrets.token_urlsafe(48), staff_uids=['fictional-directory-staff'])
    password = secrets.token_urlsafe(32)
    uri = 'sqlite:///' + str(database)
    prepare(uri)
    engine = create_engine(uri)
    catalog_upgrade(engine)
    engine.dispose()
    app = create_app(uri, config)
    with app.app_context():
        db.create_all()
        upgrade(db.engine)
        db.session.add(User(name='FICTIONAL TEST ONLY Directory Staff', uid='fictional-directory-staff',
                            password=password, role='Admin'))
        db.session.commit()
    client = app.test_client()
    result = client.post('/api/authenticate', json={'uid': 'fictional-directory-staff', 'password': password})
    if result.status_code != 200:
        raise ValueError('Fictional staff authentication failed')
    headers = {'Origin': 'http://localhost:4500', 'X-Requested-With': 'XMLHttpRequest'}
    prefix = '/api/sfi/private/directory'
    fixture = Path(__file__).resolve().parents[1] / 'tests/fixtures/manufacturer-directory.json'
    data = json.loads(fixture.read_text())
    # Also retain canonical synthetic source under private storage for CLI verification.
    private_path(folder / 'fictional-source.json').write_text(json.dumps(data, indent=2) + '\n')
    def call(method, path, payload=None):
        response = getattr(client, method)(prefix + path, json=payload, headers=headers)
        if response.status_code >= 400:
            raise ValueError('Fictional directory preparation failed')
        return response.get_json()
    call('post', '/validate', {'data': data})
    stage = call('post', '/imports', {'data': data})
    call('post', '/imports/' + stage['id'] + '/confirm', {'revision': stage['revision'], 'reason': 'Explicit isolated fictional demonstration'})
    for row in data['manufacturers']:
        if row['status'] != 'approved':
            continue
        key = row['manufacturer_id']
        current = call('get', '/manufacturers/' + key)
        call('post', '/manufacturers/' + key + '/publication',
             {'visible': True, 'revision': current['revision'], 'reason': 'Fictional demonstration only; no real certification'})
        for link in current['specifications']:
            if link['status'] == 'approved':
                call('post', '/manufacturers/' + key + '/publication',
                     {'visible': True, 'revision': link['revision'], 'specification': link['specification'],
                      'reason': 'Fictional demonstration relationship only'})
    private_path(configuration).write_text(json.dumps(config, indent=2) + '\n')
    private_path(credentials).write_text(json.dumps({'uid': 'fictional-directory-staff', 'password': password}, indent=2) + '\n')
    private_path(database)
    print('New isolated FICTIONAL directory preview prepared. Private credentials/config retained locally.')


if __name__ == '__main__':
    main()
