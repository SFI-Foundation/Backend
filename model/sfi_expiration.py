"""Persistent notification plans and immutable events. No external delivery provider."""
from sqlalchemy import inspect, select
from __init__ import db
from model.user import User  # register FK targets for standalone migrations
from model.sfi_manufacturer_access import ManufacturerAccess
from model.sfi_record_management import RecordState
from model.sfi_manufacturer import now


class ReminderPolicy(db.Model):
    __tablename__ = 'sfi_reminder_policy'
    id = db.Column(db.Integer, primary_key=True, autoincrement=False)
    revision = db.Column(db.Integer, nullable=False, default=1)
    configuration = db.Column(db.JSON, nullable=False)
    __table_args__ = (db.CheckConstraint('id = 1 AND revision > 0', name='reminder_policy_singleton'),)


class NotificationPreference(db.Model):
    __tablename__ = 'sfi_notification_preferences'
    manufacturer_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturers.id'), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), primary_key=True)
    enabled = db.Column(db.Boolean, nullable=False, default=False)
    revision = db.Column(db.Integer, nullable=False, default=1)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)


class NotificationRecipient(db.Model):
    __tablename__ = 'sfi_notification_recipients'
    manufacturer_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturers.id'), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), primary_key=True)
    email = db.Column(db.String(254), nullable=False)
    access_revision = db.Column(db.Integer, nullable=False)
    verified_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    verified_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    revision = db.Column(db.Integer, nullable=False, default=1)


class Notification(db.Model):
    __tablename__ = 'sfi_notifications'
    id = db.Column(db.Integer, primary_key=True)
    identity = db.Column(db.String(64), nullable=False, unique=True)
    manufacturer_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturers.id'), nullable=False, index=True)
    report_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_reports.id'), nullable=False, index=True)
    recipient_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    expiration_date = db.Column(db.Date, nullable=False)
    scheduled_date = db.Column(db.Date, nullable=False, index=True)
    interval = db.Column(db.String(48), nullable=False)
    state = db.Column(db.String(24), nullable=False, index=True)
    reason = db.Column(db.String(100), nullable=False)
    snapshot = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    delivered_at = db.Column(db.DateTime(timezone=True))
    receipt = db.Column(db.String(200))
    __table_args__ = (
        db.CheckConstraint("state IN ('pending_review','scheduled','delivery_disabled','cancelled','delivered','failed')", name='notification_state'),
        db.CheckConstraint("state != 'delivered' OR (delivered_at IS NOT NULL AND receipt IS NOT NULL)", name='notification_delivery_receipt'),
    )


class NotificationEvent(db.Model):
    __tablename__ = 'sfi_notification_events'
    id = db.Column(db.Integer, primary_key=True)
    notification_id = db.Column(db.Integer, db.ForeignKey('sfi_notifications.id'), index=True)
    manufacturer_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturers.id'), index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    action = db.Column(db.String(40), nullable=False)
    before = db.Column(db.JSON, nullable=False)
    after = db.Column(db.JSON, nullable=False)
    reason = db.Column(db.String(1000), nullable=False)


TABLES = (ReminderPolicy, NotificationPreference, NotificationRecipient, Notification, NotificationEvent)


def upgrade(engine):
    from expiration_tracking import default_policy
    with engine.begin() as c:
        for name in ('sfi_manufacturer_tests', 'sfi_record_states', 'sfi_manufacturer_access', 'users'):
            if not inspect(c).has_table(name):
                raise ValueError('Prepare the existing Phase 2D schema first.')
        for cls in TABLES:
            cls.__table__.create(c, checkfirst=True)
        if c.execute(select(ReminderPolicy.__table__.c.id).where(ReminderPolicy.__table__.c.id == 1)).first() is None:
            c.execute(ReminderPolicy.__table__.insert().values(id=1, revision=1, configuration=default_policy()))
