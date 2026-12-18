#!/usr/bin/env python3
"""Opt-in localhost catalog sandbox. No existing users, jobs or main.py startup."""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask, g, jsonify
from flask_login import LoginManager
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from __init__ import add_cors_headers, db, validate_cors_origin
from api.authorize import auth_required
from api.auth_utils import is_admin
from api.sfi_spec import sfi_spec_api
from api.sfi_profile import sfi_profile_api
from api.sfi_settings import sfi_settings_api
from catalog import CatalogNotInitialized, canonical_specs
from model.group import SfiGroup  # noqa: F401 -- register account group relationships
from model.persona import Persona, UserPersona  # noqa: F401 -- register ORM relationship targets
from model.sfi_spec import SfiSpec, SfiSpecChunk
from model.user import User
from model.user_gear import UserGear  # noqa: F401 -- register account gear relationships
from storage_paths import BACKEND_ROOT, configure_storage


def create_app(database, *, directory_enabled=False):
    app = Flask('sfi-phase1-local', root_path=str(BACKEND_ROOT), instance_path=str(BACKEND_ROOT / 'instance'))
    configure_storage(app)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=database,
        SECRET_KEY=os.urandom(32),
        JWT_TOKEN_NAME='phase1-local-token',
    )
    db.init_app(app)
    login = LoginManager(app)
    login.user_loader(
        lambda uid: None
    )

    app.before_request(validate_cors_origin)

    app.after_request(add_cors_headers)
    app.register_blueprint(sfi_spec_api)
    if directory_enabled:
        from api.sfi_manufacturer_directory import directory_api
        app.config['SFI_MANUFACTURER_DIRECTORY'] = True
        app.register_blueprint(directory_api)
    # The shared public layout checks these real authenticated routes. Guests
    # must receive 401, not a misleading missing-service (404) error banner.
    app.register_blueprint(sfi_profile_api)
    app.register_blueprint(sfi_settings_api)

    @app.get('/api/sfi/health')
    def health():
        # A connection alone can be healthy while search fails because the
        # selected catalog is empty, unmigrated or contains invalid metadata.
        status = 200
        payload = {'status': 'ok', 'mode': 'isolated-local-catalog'}
        if app.config.get('SFI_SYNTHETIC_DIRECTORY_PREVIEW') is True:
            payload.update(mode='isolated-fictional-directory', synthetic=True)
        try:
            canonical_specs()
        except (CatalogNotInitialized, SQLAlchemyError, ValueError, TypeError, AttributeError, KeyError):
            db.session.rollback()
            status = 503
            payload.update(status='unavailable', code='catalog_unavailable')
        response = jsonify(payload)
        response.status_code = status
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/api/id')
    @auth_required()
    def me():
        return jsonify(
            id=g.current_user.id,
            uid=g.current_user.uid,
            name=g.current_user.name,
            role=g.current_user.role,
            isAdmin=is_admin(g.current_user),
        )

    app.add_url_rule('/api/sfi/me', view_func=me)
    return app


def prepare(database):
    engine = create_engine(database)
    if (
        engine.url.get_backend_name() != 'sqlite'
        or not engine.url.database
        or Path(engine.url.database).exists()
    ):
        raise ValueError(
            'Preparation requires a NEW SQLite file; existing databases are never initialized'
        )
    with engine.begin() as connection:
        SfiSpec.__table__.create(connection)
        SfiSpecChunk.__table__.create(connection)
    source = Path(__file__).resolve().parents[1] / 'sfi_specs.json'
    with Session(engine) as session:
        for entry in json.loads(source.read_text()):
            for index, number in enumerate(entry['spec_numbers']):

                def at(field, entry=entry, index=index):
                    values = entry.get(field, [])
                    return values[index] if index < len(values) else ''

                session.add(
                    SfiSpec(
                        spec_number=number,
                        product_name=entry['product_name'],
                        category=entry['category'],
                        subcategory=entry.get('subcategory', ''),
                        effective_date=entry.get('effective_date', ''),
                        spec_pdf=at('spec_pdfs'),
                        manufacturer_pdf=at('manufacturer_pdfs'),
                        products_pdf=at('products_pdfs'),
                    )
                )
        session.commit()
    engine.dispose()
    print('New catalog sandbox prepared; run migrate_sfi_catalog.py next.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True)
    parser.add_argument(
        '--prepare',
        action='store_true',
        help='Create only a new catalog sandbox and seed public legacy catalog',
    )
    parser.add_argument('--port', type=int, default=8605)
    parser.add_argument('--reload', action='store_true', help='Local stat reloader; debugger stays disabled')
    args = parser.parse_args()
    if args.prepare:
        prepare(args.database)
    else:
        create_app(args.database).run(
            host='127.0.0.1', port=args.port, debug=False,
            use_reloader=args.reload, use_debugger=False, reloader_type='stat',
            extra_files=[str(Path(__file__).resolve().parents[1] / 'sfi_search_terms.json')],
        )


if __name__ == '__main__':
    main()
