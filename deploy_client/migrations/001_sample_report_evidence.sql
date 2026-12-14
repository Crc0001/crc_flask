-- Run as the database administrator on an existing HwishAI database before restarting the updated application.
-- Additive and safe to rerun. Existing sample records and spectra are retained.
CREATE TABLE IF NOT EXISTS sample_report_evidence (
    sample_id         INT NOT NULL,
    image_data        LONGBLOB     DEFAULT NULL,
    image_name        VARCHAR(255) DEFAULT NULL,
    image_mimetype    VARCHAR(40)  DEFAULT NULL,
    tof_data          MEDIUMBLOB   DEFAULT NULL,
    tof_name          VARCHAR(255) DEFAULT NULL,
    maldi_candidates  JSON,
    sequence_16s      TEXT,
    result_16s        JSON,
    detection_result  TEXT,
    PRIMARY KEY (sample_id),
    CONSTRAINT fk_sample_report_evidence_sample
        FOREIGN KEY (sample_id) REFERENCES sample (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
