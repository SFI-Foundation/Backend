#!/usr/bin/env python3
"""Offline, exact-match removal of an accidental uncommitted SQLite review.

This maintenance command has no HTTP route. Ordinary discard/history APIs keep
their existing retention behavior. Originals, the database and a removal receipt
are preserved outside Git before deleting the selected staging rows.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3


def private(path):
    path = Path(path).expanduser().resolve()
    if any((p / '.git').is_file() or (p / '.git' / 'HEAD').is_file() for p in (path, *path.parents)):
        raise ValueError('Maintenance data must stay outside Git worktrees.')
    return path


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def fingerprints(connection, stage_id):
    result = {}
    for (table,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        if table == 'sfi_import_stages':
            rows = connection.execute('SELECT * FROM sfi_import_stages WHERE id<>?', (stage_id,)).fetchall()
        elif table == 'sfi_import_review_events':
            rows = connection.execute('SELECT * FROM sfi_import_review_events WHERE stage_id<>?', (stage_id,)).fetchall()
        else:
            rows = connection.execute('SELECT * FROM ' + quoted(table)).fetchall()
        result[table] = hashlib.sha256(json.dumps(sorted(map(tuple, rows), key=repr), default=str).encode()).hexdigest()
    return result


def remove(database, imports, *, stage_id, filename, created_at, sha256, revision, reason, apply=False):
    database, imports = private(database), private(imports)
    if not database.is_file() or not imports.is_dir() or not reason.strip():
        raise ValueError('Existing private database/storage and a reason are required.')
    connection = sqlite3.connect(database, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    backup = None
    try:
        connection.execute('BEGIN IMMEDIATE')
        stage = connection.execute('SELECT * FROM sfi_import_stages WHERE id=?', (stage_id,)).fetchone()
        if not stage or any(stage[k] != v for k, v in dict(filename=filename, created_at=created_at, sha256=sha256, revision=revision).items()):
            raise ValueError('Exact import identity/revision did not match; nothing removed.')
        if stage['status'] not in ('uploaded', 'review', 'failed', 'cancelled') or any(stage[k] is not None for k in ('source_id', 'confirmed_at', 'confirmed_by', 'result', 'before_confirmation')):
            raise ValueError('Possible committed provenance; inspect audit history before any reversal.')
        events = connection.execute('SELECT * FROM sfi_import_review_events WHERE stage_id=? ORDER BY id', (stage_id,)).fetchall()
        allowed = {'uploaded', 'processing', 'extracted', 'extraction_failed', 'review_saved', 'comparisons_refreshed', 'cancelled'}
        if not events or any(e['action'] not in allowed for e in events):
            raise ValueError('Unexpected event provenance; nothing removed.')
        for (table,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            if table == 'sfi_import_review_events':
                continue
            for fk in connection.execute('PRAGMA foreign_key_list(' + quoted(table) + ')'):
                if fk[2] == 'sfi_import_stages' and connection.execute('SELECT COUNT(*) FROM ' + quoted(table) + ' WHERE ' + quoted(fk[3]) + '=?', (stage_id,)).fetchone()[0]:
                    raise ValueError('Import has committed/source/audit references; nothing removed.')
        name = stage['storage_name']
        original = imports / name
        if Path(name).name != name or original.is_symlink() or original.resolve().parent != imports or not original.is_file():
            raise ValueError('Staged original is missing or unsafe; nothing removed.')
        if hashlib.sha256(original.read_bytes()).hexdigest() != sha256:
            raise ValueError('Original fingerprint mismatch; nothing removed.')
        if connection.execute('SELECT COUNT(*) FROM sfi_import_stages WHERE storage_name=?', (name,)).fetchone()[0] != 1:
            raise ValueError('Storage is shared with another stage; nothing removed.')
        before = fingerprints(connection, stage_id)
        if not apply:
            return dict(verified_uncommitted=True, review_events=len(events), applied=False)

        os.umask(0o077)
        backup = database.parent / ('removed-import-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        backup.mkdir(mode=0o700)
        # A separate read-only connection backs up the last committed state while
        # this transaction prevents a concurrent confirmation or staff edit.
        with sqlite3.connect('file:' + str(database) + '?mode=ro', uri=True) as source, sqlite3.connect(backup / 'database.db') as target:
            source.backup(target)
            if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Backup integrity check failed.')
        preserved = backup / ('original' + Path(filename).suffix.lower())
        shutil.copyfile(original, preserved)
        preserved.chmod(0o600)
        if hashlib.sha256(preserved.read_bytes()).hexdigest() != sha256:
            raise ValueError('Preserved original fingerprint mismatch.')
        receipt = dict(stage=dict(stage), events=[dict(e) for e in events], reason=reason,
                       at=datetime.now(timezone.utc).isoformat(), unaffected_tables=before,
                       original_preserved=preserved.name, applied=False)
        (backup / 'receipt.json').write_text(json.dumps(receipt, indent=2))
        connection.execute('DELETE FROM sfi_import_review_events WHERE stage_id=?', (stage_id,))
        connection.execute('DELETE FROM sfi_import_stages WHERE id=?', (stage_id,))
        if fingerprints(connection, stage_id) != before or connection.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('Unrelated data changed; removal rolled back.')
        connection.commit()
        # Deleting the active spool is safe only after the database transaction
        # commits and the independently preserved original is verified.
        original.unlink()
        receipt['applied'] = True
        (backup / 'receipt.json').write_text(json.dumps(receipt, indent=2))
        return dict(verified_uncommitted=True, applied=True, removed_stages=1,
                    removed_review_events=len(events), original_preserved=True,
                    remaining_history=connection.execute('SELECT COUNT(*) FROM sfi_import_stages').fetchone()[0],
                    backup=str(backup))
    finally:
        connection.rollback()
        connection.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('database', 'imports', 'stage-id', 'filename', 'created-at', 'sha256', 'reason'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--revision', required=True, type=int)
    parser.add_argument('--apply', action='store_true', help='Remove the verified uncommitted stage after preserving a backup and original.')
    try:
        print(json.dumps(remove(**vars(parser.parse_args()))))
    except (ValueError, OSError, sqlite3.Error) as error:
        raise SystemExit(str(error)) from None
