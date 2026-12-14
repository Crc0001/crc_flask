from datetime import datetime, timezone

from app.extensions import db


class CultureBatch(db.Model):
    """A source material group; unknown culture metadata remains NULL."""
    __tablename__ = "knowledge_culture_batch"

    id = db.Column(db.Integer, primary_key=True)
    import_key = db.Column(db.String(64), nullable=False, unique=True)
    collection = db.Column(db.String(128), nullable=False, index=True)
    source_code = db.Column(db.String(64), nullable=False, index=True)
    name = db.Column(db.String(255), nullable=False)
    scientific_name = db.Column(db.String(255), nullable=False, index=True)
    original_scientific_name = db.Column(db.String(255))
    reference_name = db.Column(db.String(255), index=True)
    identity_status = db.Column(db.String(32), nullable=False)
    strain_id = db.Column(db.Integer, db.ForeignKey("strain.id"))
    operator = db.Column(db.String(128))
    inoculated_at = db.Column(db.DateTime)
    culture_conditions = db.Column(db.JSON)
    source_file = db.Column(db.String(255), nullable=False)
    source_sha256 = db.Column(db.String(64), nullable=False)
    source_rows = db.Column(db.JSON, nullable=False)
    review_notes = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    observations = db.relationship("BatchObservation", back_populates="batch",
                                   cascade="all, delete-orphan", order_by="BatchObservation.id")
    images = db.relationship("BatchImage", back_populates="batch", cascade="all, delete-orphan")


class BatchObservation(db.Model):
    __tablename__ = "knowledge_batch_observation"
    __table_args__ = (db.UniqueConstraint("batch_id", "section", "test_code"),)

    id = db.Column(db.Integer, primary_key=True)
    batch_id = db.Column(db.Integer, db.ForeignKey("knowledge_culture_batch.id"), nullable=False, index=True)
    section = db.Column(db.String(32), nullable=False)
    test_code = db.Column(db.String(64), nullable=False)
    label = db.Column(db.String(128), nullable=False)
    raw_value = db.Column(db.Text, nullable=False)
    result = db.Column(db.String(32))
    numeric_value = db.Column(db.Float)
    unit = db.Column(db.String(32))
    original_interpretation = db.Column(db.String(64))
    review_status = db.Column(db.String(32), nullable=False)
    conditions = db.Column(db.JSON)
    source_sheet = db.Column(db.String(128), nullable=False)
    source_cell = db.Column(db.String(32), nullable=False)

    batch = db.relationship("CultureBatch", back_populates="observations")


class BatchImage(db.Model):
    __tablename__ = "knowledge_batch_image"
    __table_args__ = (db.UniqueConstraint("batch_id", "source_relative_path"),)

    id = db.Column(db.Integer, primary_key=True)
    batch_id = db.Column(db.Integer, db.ForeignKey("knowledge_culture_batch.id"), nullable=False, index=True)
    category = db.Column(db.String(32), nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    source_relative_path = db.Column(db.String(512), nullable=False)
    sha256 = db.Column(db.String(64), nullable=False, index=True)
    storage_path = db.Column(db.String(255), nullable=False)
    thumbnail_path = db.Column(db.String(255), nullable=False)
    captured_at = db.Column(db.DateTime)
    captured_at_source = db.Column(db.String(32))
    width = db.Column(db.Integer, nullable=False)
    height = db.Column(db.Integer, nullable=False)
    is_representative = db.Column(db.Boolean, default=False, nullable=False)

    batch = db.relationship("CultureBatch", back_populates="images")
