#!/usr/bin/env python3
"""Explicit localhost-only private preview. Never imported by production main.py."""
import argparse
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED','1')
os.environ.setdefault('SFI_DATABASE_URI','sqlite://')
from scripts.phase1_local import create_app as catalog_app
from __init__ import db
from api.sfi_manufacturers import manufacturer_api
from model.user import User
from manufacturer_import import private_path
from storage_paths import StoragePaths, backend_path


def create_app(database, configuration):
    if os.environ.get('IS_PRODUCTION','false').lower() != 'false':
        raise ValueError('Private manufacturer preview is forbidden in production')
    app=catalog_app(database, directory_enabled=configuration.get('directory_enabled') is True)
    if configuration.get('enabled') is not True:
        raise ValueError('Explicit private local enablement required')
    disabled = configuration.get('disabled_login_uids', [])
    if not isinstance(disabled, list) or any(not isinstance(uid, str) or not uid for uid in disabled):
        raise ValueError('Disabled login identities must be an explicit list of UIDs')
    if set(disabled).intersection(configuration['staff_uids']):
        raise ValueError('Disabled identities cannot be authorized staff')
    app.config.update(SFI_PRIVATE_MANUFACTURERS=True,SFI_RUNTIME='local-development',IS_PRODUCTION=False,
        SECRET_KEY=configuration['secret_key'],JWT_TOKEN_NAME='sfi-private-local-token',
        DISABLED_LOGIN_UIDS=tuple(disabled),
        SFI_MANUFACTURER_STAFF_UIDS=configuration['staff_uids'],
        SFI_MANUFACTURER_TIMEZONE=configuration.get('timezone','America/Los_Angeles'),SQLALCHEMY_ECHO=False)
    if configuration.get('administrator_uid'):
        app.config['ADMIN_UID'] = configuration['administrator_uid']
    app.login_manager.user_loader(lambda uid: db.session.get(User,int(uid)))
    from sqlalchemy import event
    with app.app_context():
        if db.engine.dialect.name == 'sqlite':
            @event.listens_for(db.engine, 'connect')
            def foreign_keys(connection, _):
                connection.execute('PRAGMA foreign_keys=ON')
    app.register_blueprint(manufacturer_api)
    if configuration.get('directory_enabled') is True:
        from api.sfi_directory_admin import directory_admin_api
        app.config.update(SFI_MANUFACTURER_DIRECTORY=True, SFI_MANUFACTURER_DIRECTORY_ADMIN=True)
        with app.app_context():
            db.engine.hide_parameters = True
        app.register_blueprint(directory_admin_api)
        if configuration.get('synthetic_directory') is True:
            app.config['SFI_SYNTHETIC_DIRECTORY_PREVIEW'] = True
    if configuration.get('record_management_enabled') is True:
        if configuration.get('accounts_enabled') is not True or configuration.get('imports_enabled') is not True:
            raise ValueError('Record management requires the existing private account and import configuration')
        from api.sfi_record_management import management_api
        app.config['SFI_RECORD_MANAGEMENT'] = True
        app.register_blueprint(management_api)
    if configuration.get('imports_enabled') is True:
        import tempfile
        from flask import Request, current_app
        from api.sfi_imports import imports_api
        from manufacturer_documents import MAX_UPLOAD
        directory=private_path(backend_path(configuration.get('import_directory') or app.config['SFI_IMPORT_DIRECTORY']),directory=True)
        if not database.startswith('sqlite://'):
            raise ValueError('Local document reviews require the private SQLite sandbox')
        if database!='sqlite://':
            database_path=Path(database.removeprefix('sqlite:///')).resolve()
            storage_root=Path(app.config['SFI_STORAGE_ROOT'])
            same_private_root=directory.is_relative_to(storage_root) and database_path.is_relative_to(storage_root)
            if not same_private_root and directory.parent!=database_path.parent:
                raise ValueError('Database and imports must share a private storage root')
        class PrivateUploadRequest(Request):
            def _get_file_stream(self,*args,**kwargs):
                return tempfile.TemporaryFile(mode='w+b',dir=current_app.config['SFI_IMPORT_DIRECTORY'])
        app.request_class=PrivateUploadRequest
        app.config.update(SFI_DOCUMENT_IMPORTS=True,SFI_IMPORT_DIRECTORY=str(directory),MAX_CONTENT_LENGTH=MAX_UPLOAD+256*1024,
            SFI_WORD_CONVERTER=configuration.get('word_converter','wvWare'),SFI_WORD_CONVERTER_CONFIG=configuration.get('word_converter_config'),
            MAX_FORM_MEMORY_SIZE=128*1024,SFI_WORD_CONVERTER_LIBRARY_PATH=configuration.get('word_converter_library_path'))
        app.register_blueprint(imports_api)
        with app.app_context():
            db.engine.hide_parameters=True

    # Same password/JWT authentication handler used by the application.
    from api.user import UserAPI
    from flask_restful import Api
    Api(app).add_resource(UserAPI._Security,'/api/authenticate')
    if configuration.get('accounts_enabled') is True:
        from api.sfi_manufacturer_access import access_api
        from api.sfi_manufacturer_portal import portal_api
        app.config['SFI_MANUFACTURER_ACCOUNTS'] = True
        app.register_blueprint(access_api)
        app.register_blueprint(portal_api)
        from api.group import group_api
        from api.user_gear import user_gear_api
        app.register_blueprint(group_api)
        app.register_blueprint(user_gear_api)
        # Reuse normal registration without exposing the legacy user directory/CRUD.
        from flask_restful import Resource
        class Registration(Resource):
            def post(self):
                from flask import request
                body = request.get_json(silent=True)
                if (not isinstance(body, dict) or set(body) - {'name', 'uid', 'password', 'email'}
                    or not isinstance(body.get('password'), str) or len(body['password']) < 8):
                    return {'message': 'Provide name, user ID and a password of at least 8 characters.'}, 400
                result = UserAPI._CRUD().post()
                if isinstance(result, tuple) and result[1] >= 500:
                    return {'message': 'Registration could not be completed.'}, 400
                return result
        Api(app).add_resource(Registration, '/api/user')
    from flask import request
    if configuration.get('expiration_reminders_enabled') is True:
        if configuration.get('record_management_enabled') is not True:
            raise ValueError('Expiration reminders require private record management')
        from zoneinfo import ZoneInfo
        ZoneInfo(app.config['SFI_MANUFACTURER_TIMEZONE'])
        from model.sfi_expiration import TABLES
        from sqlalchemy import inspect
        with app.app_context():
            if any(not inspect(db.engine).has_table(c.__tablename__) for c in TABLES):
                raise ValueError('Run the explicit expiration-reminder migration before startup')
        from api.sfi_expiration import expiration_api
        app.config.update(SFI_EXPIRATION_REMINDERS=True, SFI_LIVE_NOTIFICATION_DELIVERY=False)
        app.register_blueprint(expiration_api)
    @app.before_request
    def loopback():
        if request.remote_addr not in ('127.0.0.1','::1') or request.host.split(':')[0] not in ('localhost','127.0.0.1'):
            return {'error':'Not found'},404
    return app


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    storage=StoragePaths.resolve()
    p.add_argument('--database',type=Path,default=storage.databases/'manufacturer-preview.db')
    p.add_argument('--configuration',type=Path,default=storage.config/'local-preview.json')
    p.add_argument('--port',type=int,default=8605)
    p.add_argument('--reload',action='store_true')
    a=p.parse_args()
    os.umask(0o077)
    database=private_path(backend_path(a.database));config=private_path(backend_path(a.configuration))
    if not database.is_file():
        p.error('Prepare a private database first')
    create_app('sqlite:///'+str(database),json.loads(config.read_text())).run(
        host='127.0.0.1',port=a.port,use_reloader=a.reload,reloader_type='stat',debug=False,use_debugger=False)
