from sqlalchemy import inspect
from sqlalchemy.dialects.mysql import LONGBLOB, MEDIUMBLOB
from sqlalchemy.orm import deferred

from app.extensions import db

class Sample(db.Model):
    __tablename__ = "sample"

    id = db.Column(db.Integer, primary_key=True)
    sample_code = db.Column(db.String(50), unique=True)
    collect_date = db.Column(db.DateTime)
    collector = db.Column(db.String(50))
    collect_location = db.Column(db.String(100))
    final_strain_name = db.Column(db.String(100))
    final_confidence = db.Column(db.Float)
    last_detect_time = db.Column(db.DateTime)
    last_detect_count = db.Column(db.Integer, default=0)
    mass_spectrum = db.Column(db.LargeBinary)

    tasks = db.relationship("DetectTask",backref="sample",lazy="dynamic",cascade="all, delete-orphan",
                            foreign_keys="DetectTask.sample_id")
    report_evidence = db.relationship(
        "SampleReportEvidence", uselist=False, cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self):
        return f"<Sample {self.sample_code}>"


class SampleReportEvidence(db.Model):
    __tablename__ = "sample_report_evidence"

    sample_id = db.Column(db.Integer, db.ForeignKey(
        "sample.id", name="fk_sample_report_evidence_sample", ondelete="CASCADE",
    ), primary_key=True)
    image_data = deferred(db.Column(db.LargeBinary().with_variant(LONGBLOB(), "mysql", "mariadb")))
    image_name = db.Column(db.String(255))
    image_mimetype = db.Column(db.String(40))
    tof_data = deferred(db.Column(db.LargeBinary().with_variant(MEDIUMBLOB(), "mysql", "mariadb")))
    tof_name = db.Column(db.String(255))
    maldi_candidates = db.Column(db.JSON)
    sequence_16s = db.Column(db.Text)
    result_16s = db.Column(db.JSON)
    detection_result = db.Column(db.Text)


def report_evidence_table_exists():
    # Installed MySQL instances are upgraded by their database administrator.
    return inspect(db.session.connection()).has_table(SampleReportEvidence.__tablename__)
