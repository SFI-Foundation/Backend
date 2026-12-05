"""Targeted login retirement without deleting accounts or changing audit references."""
from flask import current_app, has_app_context


def login_enabled(user):
    if user is None:
        return False
    disabled = current_app.config.get('DISABLED_LOGIN_UIDS', ()) if has_app_context() else ()
    return user.uid not in disabled
