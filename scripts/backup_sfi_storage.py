#!/usr/bin/env python3
"""Explicit private database/storage backups. Never initializes or reseeds data."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storage_paths import StoragePaths, backup_sqlite, private_path


def backup_database(uri, directory, instance_path=None):
    from sqlalchemy.engine import make_url
    url = make_url(uri)
    directory = private_path(directory, directory=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    if url.get_backend_name() == 'sqlite':
        target = directory / (stamp + '.sqlite')
        if not backup_sqlite(uri, target, instance_path):
            raise ValueError('An existing file-backed SQLite database is required')
        return target
    if url.get_backend_name() != 'mysql' or not all((url.host, url.username, url.password, url.database)):
        raise ValueError('An explicit SQLite or authenticated MySQL database is required')
    target = directory / (stamp + '.sql')
    values = {'host': url.host, 'port': str(url.port or 3306), 'user': url.username, 'password': url.password}
    if any(any(c in value for c in '\r\n\x00') for value in values.values()):
        raise ValueError('Invalid database connection settings')
    with tempfile.TemporaryDirectory(prefix='mysql-backup-', dir=directory) as temp:
        options = Path(temp) / 'client.cnf'
        quote = lambda value: '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'
        options.write_text('[client]\n' + ''.join(k + '=' + quote(v) + '\n' for k, v in values.items()))
        options.chmod(0o600)
        with target.open('xb') as output:
            target.chmod(0o600)
            result = subprocess.run(['mysqldump', '--defaults-extra-file=' + str(options),
                                     '--single-transaction', '--skip-lock-tables', '--no-tablespaces', url.database],
                                    stdout=output, stderr=subprocess.PIPE)
        if result.returncode:
            target.unlink()
            raise ValueError('MySQL backup failed; credentials and server output are suppressed')
    return target


def snapshot_files(paths, destination):
    from scripts.migrate_sfi_storage import directory_alias, sha256, sqlite_fingerprint, verified_copy
    destination = private_path(destination, directory=True)
    if destination == paths.root or not destination.is_relative_to(paths.backups):
        raise ValueError('Storage snapshots belong in the private backups directory')
    manifest = {}
    sources = sorted(paths.root.rglob('*'))
    excluded = lambda path: path.is_relative_to(paths.backups) or path.is_relative_to(paths.run)
    aliases = []
    for source in sources:
        if excluded(source):
            continue
        if source.is_symlink():
            resolved = source.resolve()
            if not resolved.is_relative_to(paths.root) or excluded(resolved):
                raise ValueError('Storage snapshots refuse links outside the snapshotted data')
            if source.is_dir():
                aliases.append(source)
                continue
        if not source.is_file():
            continue
        # A coherent SQLite backup includes committed WAL data; copying its
        # live sidecars separately could corrupt the restored snapshot.
        if source.name.endswith(('-wal', '-shm', '-journal')):
            database = source.with_name(source.name.rsplit('-', 1)[0])
            if database.is_file():
                with database.open('rb') as original:
                    if original.read(16) == b'SQLite format 3\x00':
                        continue
        relative = source.relative_to(paths.root)
        target = destination / relative
        with source.open('rb') as original:
            is_sqlite = original.read(16) == b'SQLite format 3\x00'
        if is_sqlite:
            before = sqlite_fingerprint(source)
            backup_sqlite('sqlite:///' + str(source), target)
            if before != sqlite_fingerprint(target) or before != sqlite_fingerprint(source):
                raise ValueError('Database changed during storage snapshot; quiesce writers and retry')
            manifest[str(relative)] = sha256(target)
        else:
            manifest[str(relative)] = verified_copy(source, target, paths.root, destination)
    for source in aliases:
        relative = source.relative_to(paths.root)
        link = directory_alias(source, destination / relative,
                               destination / source.resolve().relative_to(paths.root), paths.root)
        manifest[str(relative)] = {'kind': 'directory-alias', 'target': link}
    private_path(destination / 'files.sha256.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--database', help='Explicit local URI; prefer --database-env for secrets')
    source.add_argument('--database-env', help='Name of a secret-manager supplied URI variable')
    parser.add_argument('--include-files', action='store_true', help='Quiesce uploads before a coordinated file/database snapshot')
    args = parser.parse_args()
    uri = args.database or os.environ.get(args.database_env, '')
    if not uri:
        parser.error('The explicit database environment variable must be configured')
    paths = StoragePaths.resolve().ensure()
    folder = paths.backups / datetime.now(timezone.utc).strftime('snapshot-%Y%m%dT%H%M%S%fZ')
    folder = private_path(folder, directory=True)
    database = backup_database(uri, folder)
    files = snapshot_files(paths, folder) if args.include_files else {}
    print(json.dumps({'database_backup': 'verified', 'file_count': len(files), 'backup_name': folder.name}))


if __name__ == '__main__':
    main()
