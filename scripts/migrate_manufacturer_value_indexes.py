"""MySQL 8.0.16+ full-value uniqueness repair; no value edits or truncation.

SQLite retains its exact full-TEXT unique constraints. MySQL uses deterministic
SHA-256 functional unique indexes over the complete binary source value. A hash
collision rejects an insert; import matching still compares full bytes, never
merges by hash. Writers must be stopped and a protected backup taken first.
"""
from sqlalchemy import inspect, text
from model.sfi_manufacturer import Classification, Variation


def upgrade(engine):
    if engine.dialect.name != 'mysql':
        return
    with engine.begin() as connection:
        for cls in (Classification, Variation):
            if not inspect(connection).has_table(cls.__tablename__):
                raise ValueError('Run the manufacturer schema migration first')
            existing = set(connection.scalars(text('SELECT DISTINCT INDEX_NAME FROM information_schema.statistics WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:table'), {'table': cls.__tablename__}))
            for index in cls.__table__.indexes:
                if index.name not in existing:
                    index.create(connection)
