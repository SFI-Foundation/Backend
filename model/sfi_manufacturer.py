"""Confidential manufacturer retesting records. Loaded only by explicit local tools.

Separate from UserGear/racer recertification. No seed data or startup DDL.
"""
from datetime import datetime, timezone
from __init__ import db


def now():
    return datetime.now(timezone.utc)


class Stamped:
    imported_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)
    modified_at = db.Column(db.DateTime(timezone=True), default=now, onupdate=now, nullable=False)


class Manufacturer(Stamped, db.Model):
    __tablename__ = 'sfi_manufacturers'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.Text, nullable=False)
    identity = db.Column(db.String(64), unique=True, nullable=False)


class Enrollment(Stamped, db.Model):
    __tablename__ = 'sfi_manufacturer_enrollments'
    id = db.Column(db.Integer, primary_key=True)
    manufacturer_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturers.id'), nullable=False)
    specification = db.Column(db.String(32), nullable=False)
    catalog_spec_id = db.Column(db.Integer, db.ForeignKey('sfi_specs.id'))
    status = db.Column(db.String(32), default='unconfirmed', nullable=False)
    __table_args__ = (db.UniqueConstraint('manufacturer_id', 'specification'),)


class ProductModel(Stamped, db.Model):
    __tablename__ = 'sfi_manufacturer_products'
    id = db.Column(db.Integer, primary_key=True)
    enrollment_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_enrollments.id'), nullable=False)
    identity = db.Column(db.String(64), nullable=False)
    name = db.Column(db.Text, nullable=False)
    description = db.Column(db.Text, nullable=False)
    identity_status = db.Column(db.String(32), default='unconfirmed', nullable=False)
    __table_args__ = (db.UniqueConstraint('enrollment_id', 'identity'),)


class Classification(Stamped, db.Model):
    __tablename__ = 'sfi_manufacturer_classifications'
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_products.id'), nullable=False)
    source_value = db.Column(db.Text, nullable=False)
    state = db.Column(db.String(32), default='source_stated', nullable=False)
    __table_args__ = (db.UniqueConstraint('product_id', 'source_value'),)


class Variation(Stamped, db.Model):
    __tablename__ = 'sfi_manufacturer_variations'
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_products.id'), nullable=False)
    kind = db.Column(db.String(32), nullable=False)
    source_value = db.Column(db.Text, nullable=False)
    __table_args__ = (db.UniqueConstraint('product_id', 'kind', 'source_value'),)


class TestReport(Stamped, db.Model):
    __tablename__ = 'sfi_manufacturer_reports'
    id = db.Column(db.Integer, primary_key=True)
    manufacturer_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturers.id'), nullable=False)
    identity = db.Column(db.String(64), nullable=False)
    number = db.Column(db.Text)
    laboratory = db.Column(db.Text)  # Never inferred from report prefix.
    __table_args__ = (db.UniqueConstraint('manufacturer_id', 'identity'),)


class TestEvidence(Stamped, db.Model):
    __tablename__ = 'sfi_manufacturer_tests'
    id = db.Column(db.Integer, primary_key=True)
    report_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_reports.id'), nullable=False)
    identity = db.Column(db.String(64), nullable=False)
    test_type = db.Column(db.Text)
    description = db.Column(db.Text, nullable=False)
    current_date_raw = db.Column(db.Text)
    expiration_raw = db.Column(db.Text)
    current_date = db.Column(db.Date)
    expiration_date = db.Column(db.Date)
    date_state = db.Column(db.String(32), nullable=False)
    result = db.Column(db.String(32), default='unconfirmed', nullable=False)
    __table_args__ = (db.UniqueConstraint('report_id', 'identity'),)


class ProductTest(Stamped, db.Model):
    __tablename__ = 'sfi_manufacturer_product_tests'
    product_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_products.id'), primary_key=True)
    test_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_tests.id'), primary_key=True)
    state = db.Column(db.String(32), nullable=False)  # source_stated / needs_review
    basis = db.Column(db.Text, nullable=False)
    required_state = db.Column(db.String(32), default='unconfirmed', nullable=False)


class SourceDocument(Stamped, db.Model):
    __tablename__ = 'sfi_manufacturer_sources'
    id = db.Column(db.Integer, primary_key=True)
    sha256 = db.Column(db.String(64), unique=True, nullable=False)
    filename = db.Column(db.Text, nullable=False)
    manufacturer_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturers.id'), nullable=False)
    extraction = db.Column(db.Text, nullable=False)  # private raw table/paragraph snapshot


class SourceRow(Stamped, db.Model):
    __tablename__ = 'sfi_manufacturer_source_rows'
    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_sources.id'), nullable=False)
    table_index = db.Column(db.Integer, nullable=False)
    row_index = db.Column(db.Integer, nullable=False)
    cells = db.Column(db.JSON, nullable=False)
    test_id = db.Column(db.Integer, db.ForeignKey('sfi_manufacturer_tests.id'))
    review = db.Column(db.JSON, nullable=False, default=list)
    __table_args__ = (db.UniqueConstraint('document_id', 'table_index', 'row_index'),)


TABLES = [Manufacturer, Enrollment, ProductModel, Classification, Variation,
          TestReport, TestEvidence, ProductTest, SourceDocument, SourceRow]


def upgrade(engine):
    """Explicit additive migration, using the existing SQLAlchemy metadata."""
    with engine.begin() as connection:
        for cls in TABLES:
            cls.__table__.create(connection, checkfirst=True)
