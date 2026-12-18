"""Explicit additive migration using the existing SQLAlchemy migration convention.

Run with writers stopped; MySQL DDL auto-commits. Reentrant after interruption.
No data backfill or publication, and no startup DDL.
"""
import argparse
import os
from pathlib import Path
import sys
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PYTHON_DOTENV_DISABLED', '1')
from sqlalchemy import create_engine, inspect, Index, MetaData, Table, Column, String
from sqlalchemy.schema import CreateColumn
from model.sfi_manufacturer import Manufacturer, Enrollment
from model.sfi_record_management import upgrade as records_upgrade
from model.user import User  # noqa: F401 -- register audit.actor_id without main.py startup
from model.sfi_spec import SfiSpec  # noqa: F401 -- existing enrollment catalog FK target
from storage_paths import private_path, database_uri, backup_sqlite


def upgrade(engine):
    with engine.begin() as connection:
        for cls in (Manufacturer, Enrollment):
            table = cls.__table__
            if not inspect(connection).has_table(table.name):
                raise ValueError('Run existing manufacturer migrations first')
            columns = {c['name'] for c in inspect(connection).get_columns(table.name)}
            for column in table.columns:
                if column.name.startswith('directory_') and column.name not in columns:
                    # The nullable stable ID gets a portable named unique index below.
                    ddl = str(CreateColumn(column).compile(dialect=connection.dialect))
                    connection.exec_driver_sql(f'ALTER TABLE {table.name} ADD COLUMN {ddl}')
        indexes = inspect(connection).get_indexes(Manufacturer.__tablename__)
        indexes += inspect(connection).get_unique_constraints(Manufacturer.__tablename__)
        if not any(i.get('unique', True) and i['column_names'] == ['directory_id'] for i in indexes):
            # DDL must never attach transient indexes to shared ORM metadata.
            local = Table(Manufacturer.__tablename__, MetaData(), Column('directory_id', String(64)))
            Index('uq_sfi_manufacturer_directory_id', local.c.directory_id, unique=True).create(connection)
    records_upgrade(engine)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--database', help='Explicit SQLite URI; use configured database for credentials')
    target.add_argument('--configured-database', action='store_true')
    parser.add_argument('--mysql-backup-confirmed', action='store_true')
    parser.add_argument('--repair-value-indexes', action='store_true')
    parser.add_argument('--provision-manufacturer-tables', action='store_true', help='Explicitly create missing existing manufacturer/import tables; requires existing users/catalog')
    args = parser.parse_args()
    from __init__ import app
    engine = create_engine(database_uri(args.database if args.database else app.config['SQLALCHEMY_DATABASE_URI'], app.instance_path), hide_parameters=True)
    if engine.dialect.name == 'sqlite':
        path = private_path(engine.url.database)
        if not path.is_file():
            parser.error('Existing private database required')
        backup = private_path(path.with_name(path.name + '.' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '.bak'))
        backup_sqlite(engine.url, backup)
    elif engine.dialect.name != 'mysql' or not args.mysql_backup_confirmed:
        parser.error('MySQL requires stopped writers and --mysql-backup-confirmed')
    if args.provision_manufacturer_tables:
        from model.sfi_manufacturer import upgrade as manufacturer_upgrade
        from model.sfi_import import upgrade as import_upgrade
        manufacturer_upgrade(engine)
        import_upgrade(engine)
    upgrade(engine)
    if args.repair_value_indexes:
        from scripts.migrate_manufacturer_value_indexes import upgrade as values_upgrade
        values_upgrade(engine)
    engine.dispose()
    print('Directory schema ready; existing records preserved and withheld by default.')


if __name__ == '__main__':
    main()
