"""Offline staff operator: SQLite path or the application's configured MySQL URI.

Credentials are read from existing environment/configuration, never argv/output.
No HTTP administrative service, startup DDL or seeding is enabled.
"""
import argparse
import json
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from __init__ import app as configured_app, db
from scripts.phase1_local import create_app
from storage_paths import private_path, StoragePaths, database_uri
from sqlalchemy import select
from sqlalchemy.engine import make_url
from model.user import User
from api.auth_utils import is_admin
from api.sfi_imports import transaction
from manufacturer_directory import adapt_json, adapt_csv, validate, publish, stable_id, directory_image, clean
from directory_workflow import stage_import, confirm_import, summary
from model.sfi_manufacturer import Manufacturer, Enrollment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--database', type=Path, help='Existing private SQLite file')
    target.add_argument('--configured-database', action='store_true', help='Use existing SFI_DATABASE_URI or DB_* configuration')
    parser.add_argument('--configuration', type=Path, required=True)
    parser.add_argument('--actor-uid', required=True)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--format', choices=('json', 'csv'), default='json')
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--stage', action='store_true')
    actions.add_argument('--confirm')
    actions.add_argument('--inspect')
    actions.add_argument('--publish')
    actions.add_argument('--withdraw')
    parser.add_argument('--specification')
    parser.add_argument('--revision', type=int)
    parser.add_argument('--reason')
    args = parser.parse_args()
    try:
        root = StoragePaths.resolve().root
        paths = [args.configuration.resolve()]
        if args.database:
            paths.append(args.database.resolve())
        if args.source:
            paths.append(args.source.resolve())
        if any(not p.is_relative_to(root) or not p.is_file() for p in paths):
            raise ValueError('Existing protected files required')
        config = json.loads(private_path(args.configuration).read_text())
        if config.get('enabled') is not True:
            raise ValueError('Explicit operator enablement required')
        if any(key in config and type(config[key]) is not bool for key in ('production', 'synthetic_directory')):
            raise ValueError('Runtime flags must be booleans')
        if not isinstance(config.get('staff_uids'), list) or any(not isinstance(uid, str) or not uid for uid in config['staff_uids']):
            raise ValueError('Explicit staff UID list required')
        uri = database_uri('sqlite:///' + str(private_path(args.database))) if args.database else database_uri(configured_app.config['SQLALCHEMY_DATABASE_URI'], configured_app.instance_path)
        url = make_url(uri)
        if url.get_backend_name() not in ('sqlite', 'mysql'):
            raise ValueError('Unsupported database')
        if url.get_backend_name() == 'sqlite' and (not url.database or not Path(url.database).is_relative_to(root) or not Path(url.database).is_file()):
            raise ValueError('Existing protected SQLite file required')
        production = configured_app.config.get('IS_PRODUCTION') is True or config.get('production') is True
        if production and (url.get_backend_name() != 'mysql' or not all((url.username, url.password, url.host, url.database))):
            raise ValueError('Production requires authenticated MySQL')
        synthetic = config.get('synthetic_directory') is True
        if production and synthetic:
            raise ValueError('Synthetic configuration forbidden in production')
        app = create_app(uri)
        app.config.update(IS_PRODUCTION=production, SFI_SYNTHETIC_DIRECTORY_PREVIEW=synthetic,
                          DISABLED_LOGIN_UIDS=tuple(config.get('disabled_login_uids', ())))
        with app.app_context():
            db.engine.hide_parameters = True
            actor = db.session.scalar(select(User).where(User._uid == args.actor_uid))
            if not actor or not actor.is_active or actor.role == 'Manufacturer' or actor.uid not in config.get('staff_uids', ()) or not is_admin(actor):
                raise ValueError('Authorized active SFI staff required')
            actor_id = actor.id
            db.session.remove()
            with transaction() as session:
                session.info['directory_policy'] = dict(production=production, synthetic=synthetic and not production)
                if args.confirm:
                    if args.source or args.revision is None:
                        raise ValueError('Confirmation requires revision, not source')
                    stage, repeated = confirm_import(session, args.confirm, args.revision, actor_id, clean(args.reason, 'reason', 2000, True))
                    result = dict(id=stage.id, revision=stage.revision, status=stage.status, report=json.loads(stage.result), idempotent=repeated)
                elif args.publish or args.withdraw:
                    if args.source:
                        raise ValueError('Publication does not accept a source')
                    result = publish(session, args.publish or args.withdraw, bool(args.publish), args.revision,
                                     actor_id, clean(args.reason, 'reason', 2000, True), args.specification)
                    result = {k: v for k, v in result.items() if k in ('id', 'revision', 'status', 'visible', 'provenance')}
                elif args.inspect:
                    obj = session.scalar(select(Manufacturer).where(Manufacturer.directory_id == stable_id(args.inspect)))
                    if not obj:
                        raise ValueError('Manufacturer not found')
                    fields = ('revision', 'status', 'visible', 'provenance', 'specification')
                    result = {k: v for k, v in directory_image(session, obj).items() if k in fields}
                    result['specifications'] = [{k: v for k, v in directory_image(session, e).items() if k in fields}
                        for e in session.scalars(select(Enrollment).where(Enrollment.manufacturer_id == obj.id).order_by(Enrollment.specification))]
                else:
                    if not args.source or args.source.stat().st_size > 900000:
                        raise ValueError('Source required, maximum 900 KB')
                    raw = args.source.read_text(encoding='utf-8-sig')
                    rows = adapt_json(json.loads(raw)) if args.format == 'json' else adapt_csv(raw)
                    if args.stage:
                        stage = stage_import(session, rows, actor_id)
                        result = dict(id=stage.id, revision=stage.revision, status=stage.status, report=json.loads(stage.result))
                    else:
                        result = summary(validate(session, rows))
            print(json.dumps(result, indent=2))
            return 0 if result.get('valid', result.get('report', {}).get('valid', True)) else 1
    except Exception:
        print('Directory command failed. Check protected configuration, staff authorization, provenance and migration.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
