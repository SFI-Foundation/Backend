"""Additive administrative state and append-only application history; no seeding."""
from sqlalchemy import inspect
from __init__ import db
from model.sfi_manufacturer import now
# Register the import-stage foreign-key target even when this migration is run
# independently of the document importer or the complete test discovery.
from model.sfi_import import ImportStage  # noqa: F401


class RecordState(db.Model):
    __tablename__ = 'sfi_record_states'
    record_type = db.Column(db.String(24), primary_key=True)
    record_key = db.Column(db.String(48), primary_key=True)
    manufacturer_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturers.id'), nullable=False, index=True)
    revision = db.Column(db.Integer, nullable=False, default=1)
    archived = db.Column(db.Boolean, nullable=False, default=False)
    details = db.Column(db.JSON, nullable=False, default=dict)
    __table_args__ = (db.CheckConstraint('revision > 0', name='record_state_revision'),)


class RecordAudit(db.Model):
    __tablename__ = 'sfi_record_audit'
    id = db.Column(db.Integer, primary_key=True)
    manufacturer_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturers.id'), nullable=False, index=True)
    record_type = db.Column(db.String(24), nullable=False, index=True)
    record_key = db.Column(db.String(48), nullable=False)
    action = db.Column(db.String(24), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    at = db.Column(db.DateTime(timezone=True), nullable=False, default=now, index=True)
    revision = db.Column(db.Integer, nullable=False)
    before = db.Column(db.JSON, nullable=False)
    after = db.Column(db.JSON, nullable=False)
    reason = db.Column(db.Text, nullable=False)
    source_refs = db.Column(db.JSON, nullable=False, default=list)
    import_id = db.Column(db.String(36), db.ForeignKey('sfi_import_stages.id'))


def upgrade(engine):
    with engine.begin() as connection:
        for name in ('users', 'sfi_manufacturers', 'sfi_import_stages'):
            if not inspect(connection).has_table(name):
                raise ValueError('Existing Phase 2 account, manufacturer and import tables are required.')
        RecordState.__table__.create(connection, checkfirst=True)
        RecordAudit.__table__.create(connection, checkfirst=True)
