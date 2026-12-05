"""Copy an existing, verified local administrator into an isolated SQLite preview.

No passwords are generated, reset, returned or logged. The caller must back up an
existing destination first. This helper never runs during application startup.
"""
import sqlite3
from pathlib import Path

from scripts.admin_credentials import identity_key


def copy_administrator(source, destination, uid):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination or not source.is_file() or not destination.is_file():
        raise ValueError('Separate existing local databases are required')
    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as original:
        original.row_factory = sqlite3.Row
        original.execute('BEGIN')
        matches = [dict(r) for r in original.execute('SELECT * FROM users')
                   if identity_key(r['_uid']) == identity_key(uid)]
        if len(matches) != 1 or matches[0]['_uid'] != uid:
            raise ValueError('An exact, unambiguous existing administrator is required')
        account = matches[0]
        groups = [dict(r) for r in original.execute(
            'SELECT g.* FROM sfi_groups g JOIN sfi_user_groups m ON m.group_id=g.id '
            'WHERE m.user_id=?', (account['id'],))]
        if account['_role'] != 'Admin' and not any(g['name'] == 'administrators' for g in groups):
            raise ValueError('The source account must already have administrator permission')
    with sqlite3.connect(destination) as target:
        target.row_factory = sqlite3.Row
        target.execute('PRAGMA foreign_keys=ON')
        target.execute('BEGIN IMMEDIATE')
        if any(identity_key(r['_uid']) == identity_key(uid) for r in target.execute('SELECT _uid FROM users')):
            raise ValueError('Destination identity already exists; use explicit account recovery')
        values = {k: v for k, v in account.items() if k != 'id'}
        # Column names come from the trusted local schema, never user input.
        def insert(table, data):
            columns = ','.join('"' + k.replace('"', '""') + '"' for k in data)
            return target.execute('INSERT INTO ' + table + ' (' + columns + ') VALUES (' +
                                  ','.join('?' for _ in data) + ')', tuple(data.values())).lastrowid
        user_id = insert('users', values)
        for group in groups:
            existing = target.execute('SELECT * FROM sfi_groups WHERE name=?', (group['name'],)).fetchone()
            if existing:
                if any(existing[k] != group[k] for k in group if k not in ('id', 'created_at')):
                    raise ValueError('Group definitions differ; explicit permission review required')
                group_id = existing['id']
            else:
                group_id = insert('sfi_groups', {k: v for k, v in group.items() if k != 'id'})
            target.execute('INSERT INTO sfi_user_groups (user_id,group_id) VALUES (?,?)', (user_id, group_id))
        return user_id
