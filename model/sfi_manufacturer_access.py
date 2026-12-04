"""Verified organization access, independent of roles and self-reported preferences."""
from sqlalchemy import inspect
from __init__ import db
from model.sfi_manufacturer import now


class ManufacturerAccess(db.Model):
    __tablename__ = 'sfi_manufacturer_access'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, unique=True)
    manufacturer_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturers.id'), index=True)
    status = db.Column(db.String(16), nullable=False, default='pending', index=True)
    company_name = db.Column(db.String(200), nullable=False)
    business_email = db.Column(db.String(254), nullable=False)
    position = db.Column(db.String(120), nullable=False)
    verification = db.Column(db.Text, nullable=False, default='')
    revision = db.Column(db.Integer, nullable=False, default=1)
    requested_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    approved_at = db.Column(db.DateTime(timezone=True))
    approved_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    reviewed_at = db.Column(db.DateTime(timezone=True))
    reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    __table_args__ = (
        db.CheckConstraint("status IN ('pending','approved','rejected','revoked')", name='manufacturer_access_status'),
        db.CheckConstraint('revision > 0', name='manufacturer_access_revision'),
        db.CheckConstraint("status NOT IN ('approved','revoked') OR (manufacturer_id IS NOT NULL AND approved_at IS NOT NULL AND approved_by IS NOT NULL)", name='manufacturer_access_approval'),
        db.CheckConstraint("status = 'pending' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)", name='manufacturer_access_review'),
        db.CheckConstraint("status IN ('approved','revoked') OR manufacturer_id IS NULL", name='manufacturer_access_unassigned'),
    )


class ManufacturerAccessEvent(db.Model):
    __tablename__ = 'sfi_manufacturer_access_events'
    id = db.Column(db.Integer, primary_key=True)
    access_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_access.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    action = db.Column(db.String(24), nullable=False)
    at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    revision = db.Column(db.Integer, nullable=False)
    before = db.Column(db.JSON, nullable=False)
    after = db.Column(db.JSON, nullable=False)
    reason = db.Column(db.String(1000), nullable=False, default='')


def upgrade(engine):
    """Explicit, additive, repeatable. Never seed accounts or organizations."""
    with engine.begin() as connection:
        for name in ('users', 'sfi_manufacturers'):
            if not inspect(connection).has_table(name):
                raise ValueError('Existing account and manufacturer tables are required.')
        for cls in (ManufacturerAccess, ManufacturerAccessEvent):
            cls.__table__.create(connection, checkfirst=True)
