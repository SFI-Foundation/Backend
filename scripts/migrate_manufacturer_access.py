#!/usr/bin/env python3
"""Back up a private SQLite database, then add account access tables without seeding."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED', '1')
os.environ.setdefault('SFI_DATABASE_URI', 'sqlite://')
from manufacturer_import import private_path, private_engine
from model.user import User  # Register the existing foreign key target.
from model.sfi_manufacturer_access import upgrade


def migrate(path):
    os.umask(0o077)
    path = private_path(path)
    if not path.is_file():
        raise ValueError('An existing private database is required.')
    backup = path.with_name(path.name + '.' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '.bak')
    with sqlite3.connect('file:' + str(path) + '?mode=ro', uri=True) as source, sqlite3.connect(backup) as target:
        source.backup(target)
    backup.chmod(0o600)
    engine = private_engine('sqlite:///' + str(path))
    try:
        upgrade(engine)
    finally:
        engine.dispose()
    print('Private backup complete; additive manufacturer account migration applied without seeding.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    migrate(parser.parse_args().database)
