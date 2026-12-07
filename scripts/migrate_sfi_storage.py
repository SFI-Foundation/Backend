#!/usr/bin/env python3
"""Copy and verify legacy private storage, without database writes or schema changes.

Dry-run is the default. Source data is retained for rollback. All detailed
manifests, names, provenance and configuration remain in ignored private storage.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storage_paths import BACKEND_ROOT, StoragePaths, backend_path, private_path


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as file:
        for block in iter(lambda: file.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def sqlite_fingerprint(path):
    with path.open('rb') as file:
        if file.read(16) != b'SQLite format 3\x00':
            return None
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as connection:
        connection.execute('BEGIN')
        tables = {}
        for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            rows = []
            quoted = '"' + name.replace('"', '""') + '"'
            for row in connection.execute('SELECT * FROM ' + quoted):
                value = [{'bytes': x.hex()} if isinstance(x, bytes) else x for x in row]
                rows.append(hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest())
            tables[name] = {'count': len(rows), 'sha256': hashlib.sha256(''.join(sorted(rows)).encode()).hexdigest()}
        schema = connection.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name').fetchall()
        return {'tables': tables, 'schema_sha256': hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest(),
                'integrity': connection.execute('PRAGMA integrity_check').fetchone()[0],
                'foreign_key_violations': len(connection.execute('PRAGMA foreign_key_check').fetchall())}


def destination_for(relative, active='phase2f'):
    parts = relative.parts
    if parts == (active, 'manufacturer-preview.db'):
        return Path('databases/manufacturer-preview.db')
    if parts == (active, 'local-configuration.json'):
        return Path('config/local-preview.json')
    if len(parts) > 2 and parts[:2] == (active, 'imports'):
        return Path('imports', *parts[2:])
    if parts[0] == 'tools':
        return relative
    if len(parts) == 1 and relative.suffix.lower() in ('.doc', '.docx', '.pdf', '.zip'):
        return Path('sources') / relative
    if 'backups' in parts or relative.suffix == '.bak':
        return Path('backups/legacy') / relative
    return Path('archives') / relative


def rewritten_config(value, source, destination, active):
    if isinstance(value, dict):
        return {k: rewritten_config(v, source, destination, active) for k, v in value.items()}
    if isinstance(value, list):
        return [rewritten_config(v, source, destination, active) for v in value]
    if isinstance(value, str) and value.startswith(str(source) + '/'):
        relative = Path(value).relative_to(source)
        if relative.parts == (active, 'imports'):
            return str(destination / 'imports')
        return str(destination / destination_for(relative, active))
    return value


def verified_copy(source, target, source_root=None, destination_root=None):
    if source.is_symlink() and (source_root is None or not source.resolve().is_relative_to(source_root)):
        raise ValueError('Migration refuses symbolic links outside the verified source')
    if destination_root is not None and not target.resolve().is_relative_to(destination_root):
        raise ValueError('Destination escapes private storage')
    digest = sha256(source)
    if target.exists():
        if sha256(target) != digest:
            raise ValueError('Destination conflict; no existing file is overwritten')
    else:
        # The migration validates the ignored root once before copying. Keep
        # checking resolved containment, without spawning Git for every archive.
        if destination_root is None:
            private_path(target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            target.parent.chmod(0o700)
        shutil.copy2(source, target)
        target.chmod(0o700 if source.stat().st_mode & 0o111 else 0o600)
    if sha256(source) != digest or sha256(target) != digest:
        raise ValueError('Copy checksum verification failed or source changed')
    return digest


def directory_alias(source, target, resolved_target, source_root):
    if not source.resolve().is_relative_to(source_root):
        raise ValueError('Directory alias escapes the verified source')
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    link = os.path.relpath(resolved_target, target.parent)
    if target.is_symlink():
        if os.readlink(target) != link:
            raise ValueError('Directory alias conflicts with existing storage')
    elif target.exists():
        raise ValueError('Directory alias conflicts with existing storage')
    else:
        target.symlink_to(link, target_is_directory=True)
    return link


def migrate(source, destination=None, active='phase2f', apply=False):
    source = backend_path(source)
    if not source.is_dir():
        raise ValueError('An existing legacy source directory is required')
    paths = StoragePaths(backend_path(destination)) if destination else StoragePaths.resolve()
    if paths.root == source or paths.root.is_relative_to(source) or source.is_relative_to(paths.root):
        raise ValueError('Source and destination must be separate')
    receipt = paths.config / 'storage-migration.json'
    if receipt.exists():
        prior = json.loads(receipt.read_text())
        if prior.get('source') != str(source) or prior.get('active') != active or prior.get('status') != 'complete':
            raise ValueError('Migration receipt does not match the requested source')
        # A completed migration is never replayed over newer live data.
        return {'status': 'already-migrated', 'files': prior.get('file_count', len(prior['files'])), 'overwritten': 0}
    files = sorted(p for p in source.rglob('*') if p.is_file())
    aliases = sorted(p for p in source.rglob('*') if p.is_symlink() and p.is_dir())
    summary = {'status': 'dry-run', 'files': len(files), 'bytes': sum(p.stat().st_size for p in files)}
    if not apply:
        return summary
    paths.ensure()
    backup = paths.backups / datetime.now(timezone.utc).strftime('legacy-migration-%Y%m%dT%H%M%S%fZ')
    entries = {}
    # Complete and verify the rollback copy before writing the first migrated file.
    for file in files:
        relative = file.relative_to(source)
        digest = verified_copy(file, backup / relative, source, paths.root)
        entries[str(relative)] = {'sha256': digest, 'destination': str(destination_for(relative, active))}
    for alias in aliases:
        relative = alias.relative_to(source)
        original_target = alias.resolve().relative_to(source)
        link = directory_alias(alias, backup / relative, backup / original_target, source)
        entries[str(relative)] = {'kind': 'directory-alias', 'original_link': os.readlink(alias),
                                  'backup_link': link, 'destination': str(destination_for(relative, active))}
    private_path(backup / 'manifest.json').write_text(json.dumps(entries, indent=2) + '\n')
    differences = 0
    for file in files:
        relative = file.relative_to(source)
        target = paths.root / destination_for(relative, active)
        entry = entries[str(relative)]
        if str(relative) == active + '/local-configuration.json':
            value = rewritten_config(json.loads(file.read_text()), source, paths.root, active)
            content = json.dumps(value, indent=2) + '\n'
            if target.exists() and target.read_text() != content:
                raise ValueError('Private configuration conflict; existing configuration preserved')
            private_path(target).write_text(content)
            entry['destination_sha256'] = sha256(target)
            entry['change'] = 'storage paths only; original configuration preserved in backup'
        else:
            verified_copy(backup / relative, target, backup, paths.root)
            entry['destination_sha256'] = sha256(target)
        original_db = sqlite_fingerprint(backup / relative)
        if original_db is not None:
            migrated_db = sqlite_fingerprint(target)
            differences += original_db != migrated_db
            entry['database'] = original_db
            if original_db['integrity'] != 'ok' or original_db != migrated_db:
                raise ValueError('Database integrity or row/schema fingerprint mismatch')
    for alias in aliases:
        relative = alias.relative_to(source)
        link = directory_alias(alias, paths.root / destination_for(relative, active),
                               paths.root / destination_for(alias.resolve().relative_to(source), active), source)
        entries[str(relative)]['destination_link'] = link
    result = {'status': 'complete', 'source': str(source), 'destination': str(paths.root), 'active': active,
              'backup': str(backup), 'files': entries, 'database_differences': differences,
              'file_count': len(files), 'directory_aliases': len(aliases), 'source_retained': True, 'schema_changes': 0}
    private_path(receipt).write_text(json.dumps(result, indent=2) + '\n')
    return {**summary, 'status': 'complete', 'database_differences': differences, 'schema_changes': 0}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--destination', type=Path)
    parser.add_argument('--active', default='phase2f', choices=['phase2', 'phase2b', 'phase2c', 'phase2d', 'phase2e', 'phase2f'])
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        print(json.dumps(migrate(args.source, args.destination, args.active, args.apply)))
    except (ValueError, OSError, sqlite3.Error):
        parser.exit(1, 'Storage migration stopped; existing sources remain intact. Check private paths and conflicts.\n')


if __name__ == '__main__':
    main()
