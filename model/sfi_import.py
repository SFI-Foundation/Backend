"""Private, durable import reviews. Additive DDL is explicit, never public startup."""
from __init__ import db
from model.sfi_manufacturer import now


class ImportStage(db.Model):
    __tablename__ = 'sfi_import_stages'
    id = db.Column(db.String(36), primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    filename = db.Column(db.Text, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False, index=True)
    storage_name = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(24), nullable=False, default='uploaded', index=True)
    revision = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)
    modified_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)
    processing_started = db.Column(db.DateTime(timezone=True))
    processing_token = db.Column(db.String(36))
    error = db.Column(db.Text)
    extraction = db.Column(db.Text)
    original_plan = db.Column(db.Text)
    review_plan = db.Column(db.Text)
    source_rows = db.Column(db.Text)
    snapshot = db.Column(db.String(64))
    comparison = db.Column(db.Text)
    confirmed_at = db.Column(db.DateTime(timezone=True))
    confirmed_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    source_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_sources.id'))
    result = db.Column(db.Text)
    # Exact before-image of affected records, with the separately retained reviewed plan.
    before_confirmation = db.Column(db.Text)


class ImportReviewEvent(db.Model):
    __tablename__ = 'sfi_import_review_events'
    id = db.Column(db.Integer, primary_key=True)
    stage_id = db.Column(db.String(36), db.ForeignKey('sfi_import_stages.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)
    revision = db.Column(db.Integer, nullable=False)
    action = db.Column(db.String(32), nullable=False)
    changes = db.Column(db.Text, nullable=False, default='{}')


class ImportTestSource(db.Model):
    __tablename__ = 'sfi_import_test_sources'
    stage_id = db.Column(db.String(36), db.ForeignKey('sfi_import_stages.id'), primary_key=True)
    test_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_tests.id'), primary_key=True)
    source_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_sources.id'), nullable=False)
    table_index = db.Column(db.Integer, primary_key=True)
    row_index = db.Column(db.Integer, primary_key=True)


def upgrade(engine):
    with engine.begin() as connection:
        ImportStage.__table__.create(connection, checkfirst=True)
        ImportReviewEvent.__table__.create(connection, checkfirst=True)
        ImportTestSource.__table__.create(connection, checkfirst=True)
