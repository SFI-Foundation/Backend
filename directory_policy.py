"""Stored provenance is independent of names, IDs, approval and publication."""
from flask import current_app, has_app_context


def runtime(session=None):
    if session is not None and 'directory_policy' in session.info:
        return session.info['directory_policy']
    if has_app_context():
        production = current_app.config.get('IS_PRODUCTION') is True
        synthetic = not production and (current_app.config.get('TESTING') is True or
            current_app.config.get('SFI_SYNTHETIC_DIRECTORY_PREVIEW') is True)
        return dict(production=production, synthetic=synthetic)
    return dict(production=False, synthetic=False)


def allowed_provenance(session=None):
    return ('customer', 'synthetic') if runtime(session)['synthetic'] else ('customer',)
