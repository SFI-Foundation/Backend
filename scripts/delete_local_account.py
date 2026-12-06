#!/usr/bin/env python3
"""Delete a disabled, unreferenced local login after an explicit private backup.

Historical/business references always block this command. It never rewrites actors,
disables foreign keys, invokes ORM cascades, seeds users, or changes staff grants.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED', '1')
os.environ.setdefault('SFI_DATABASE_URI', 'sqlite://')
from manufacturer_import import private_path

OWNED = {
    ('sfi_account_settings', 'user_id'), ('sfi_profiles', 'user_id'),
    ('sfi_onboarding_preferences', 'user_id'), ('sfi_user_groups', 'user_id'),
    ('user_personas', 'user_id'), ('user_sections', 'user_id'),
    ('sfi_notification_preferences', 'user_id'),
}


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def snapshot(connection):
    return {r[0]: connection.execute('SELECT * FROM ' + quoted(r[0])).fetchall()
            for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def delete_account(database, configuration, backup, uid):
    os.umask(0o077)
    if os.environ.get('IS_PRODUCTION', 'false').lower() != 'false':
        raise ValueError('Account deletion is restricted to local development')
    database, configuration, backup = [private_path(p) for p in (database, configuration, backup)]
    if (not all(p.is_file() for p in (database, configuration, backup)) or database == backup
            or database.parent != configuration.parent):
        raise ValueError('Existing separate private backup and colocated configuration are required')
    cfg = json.loads(configuration.read_text())
    if (cfg.get('enabled') is not True or not uid or uid == cfg.get('administrator_uid')
            or uid not in cfg.get('disabled_login_uids', []) or uid in cfg.get('staff_uids', [])):
        raise ValueError('Only an explicitly disabled, non-staff, non-administrator identity can be deleted')
    with sqlite3.connect(database) as connection:
        connection.execute('PRAGMA foreign_keys=ON')
        connection.execute('PRAGMA secure_delete=ON')
        connection.execute('BEGIN IMMEDIATE')
        if connection.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or connection.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('Database integrity must be verified before deletion')
        administrator = connection.execute('SELECT id,_role FROM users WHERE _uid=?', (cfg.get('administrator_uid'),)).fetchone()
        if not administrator or administrator[1] != 'Admin' or cfg.get('staff_uids') != [cfg['administrator_uid']]:
            raise ValueError('The verified administrator must remain the sole allowlisted staff identity')
        row = connection.execute('SELECT id FROM users WHERE _uid=?', (uid,)).fetchone()
        removed = {}
        if row:
            identifier = row[0]
            # SQLite's next generated ID stays above the protected administrator.
            # Otherwise an old numeric Flask session would need an ID migration.
            if identifier >= administrator[0]:
                raise ValueError('A session identifier migration is required before deleting this account ID')
            before = snapshot(connection)
            with sqlite3.connect(backup.as_uri() + '?mode=ro', uri=True) as saved:
                if snapshot(saved) != before:
                    raise ValueError('The private backup must match the current database')
            expected = {table: list(rows) for table, rows in before.items()}
            for table in before:
                for fk in connection.execute('PRAGMA foreign_key_list(' + quoted(table) + ')'):
                    if fk[2] != 'users':
                        continue
                    if fk[4] != 'id' or fk[1] != 0:
                        raise ValueError('Unrecognized account reference requires explicit migration')
                    column = fk[3]
                    count = connection.execute('SELECT count(*) FROM ' + quoted(table) +
                        ' WHERE ' + quoted(column) + '=?', (identifier,)).fetchone()[0]
                    if count and (table, column) not in OWNED:
                        raise ValueError('Historical or business dependencies require an attribution-preserving migration')
                    if (table, column) in OWNED:
                        columns = [r[1] for r in connection.execute('PRAGMA table_info(' + quoted(table) + ')')]
                        index = columns.index(column)
                        expected[table] = [r for r in expected[table] if r[index] != identifier]
                        removed[table] = count
            for (table, column) in OWNED:
                if table in before:
                    connection.execute('DELETE FROM ' + quoted(table) + ' WHERE ' + quoted(column) + '=?', (identifier,))
            columns = [r[1] for r in connection.execute('PRAGMA table_info(users)')]
            expected['users'] = [r for r in expected['users'] if r[columns.index('id')] != identifier]
            connection.execute('DELETE FROM users WHERE id=?', (identifier,))
            if snapshot(connection) != expected or connection.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Unexpected changes detected; account deletion rolled back')
    # No plaintext credential sidecar belongs to a deleted identity. Retrying an
    # already-completed deletion safely finishes this local filesystem cleanup.
    credentials = configuration.parent / 'staff-credentials.json'
    if credentials.is_file() and json.loads(credentials.read_text()).get('uid') == uid:
        credentials.unlink()
    return dict(deleted=bool(row), account_absent=True, owned_rows_removed=removed,
                historical_records_changed=0, foreign_key_issues=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('database', 'configuration', 'backup'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--uid', required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(delete_account(args.database, args.configuration, args.backup, args.uid)))
    except Exception:
        parser.exit(1, 'Account deletion refused or incomplete; verify private backup, dependencies and configuration.\n')
