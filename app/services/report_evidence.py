"""Validate and preserve the evidence submitted with a detection report."""

import json

from app.services.evidence_inputs import (
    MAX_MALDI_TXT_BYTES,
    MAX_MALDI_TXT_LABEL,
    normalize_16s_sequence,
)
from app.services.upload_guard import MAX_IMAGE_BYTES, validate_image_upload

REPORT_SAVE_PATH = "/api/save_detection_report"
REPORT_SAVE_MAX_BYTES = 2 * MAX_IMAGE_BYTES + MAX_MALDI_TXT_BYTES + 1024 * 1024
_MAX_RESULT_JSON_CHARS = 64 * 1024
_MAX_CANDIDATES = 25
_IMAGE_MIMETYPES = {
    "png": "image/png", "jpg": "image/jpeg", "bmp": "image/bmp", "webp": "image/webp",
}


def _original_name(filename, fallback):
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if char.isprintable()).strip()
    return name if 0 < len(name) <= 255 else fallback


def _read_image(file, label):
    data = file.read(MAX_IMAGE_BYTES + 1)
    ok, error, safe_name = validate_image_upload(file.filename, data)
    if not ok:
        raise ValueError(f"{label}无效：{error}")
    return data, safe_name


def _validated_candidates(raw, label, *, text_fields=(), ratio_fields=(), count_fields=(), allow_object=False):
    def invalid():
        return ValueError(f"{label}匹配结果格式无效")

    if len(raw) > _MAX_RESULT_JSON_CHARS:
        raise invalid()
    try:
        rows = json.loads(raw) if raw.strip() else []
    except (ValueError, RecursionError) as exc:
        raise invalid() from exc
    if rows is None:
        return []
    if allow_object and isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or len(rows) > _MAX_CANDIDATES:
        raise invalid()

    cleaned = []
    for row in rows:
        if not isinstance(row, dict):
            raise invalid()
        candidate = {}
        for key in ("strain_name", "scientific_name", *text_fields):
            value = row.get(key)
            if value is not None:
                if not isinstance(value, str) or len(value) > 512 or (value and not value.isprintable()):
                    raise invalid()
                candidate[key] = value
        for key in ratio_fields:
            value = row.get(key)
            if value is not None:
                if type(value) not in (int, float) or not 0 <= value <= 1.000001:
                    raise invalid()
                candidate[key] = min(value, 1)
        for key in ("strain_id", "reference_id", *count_fields):
            value = row.get(key)
            if value is not None:
                if type(value) is not int or not 0 <= value <= 2147483647:
                    raise invalid()
                candidate[key] = value
        if not candidate:
            raise invalid()
        cleaned.append(candidate)
    return cleaned


def read_report_evidence(form, files):
    """Return validated archive fields and the optional legacy spectrum chart."""
    archive = {}
    image = files.get("image")
    if image and image.filename:
        data, safe_name = _read_image(image, "样本图片")
        archive.update(
            image_data=data,
            image_name=_original_name(image.filename, safe_name),
            image_mimetype=_IMAGE_MIMETYPES[safe_name.rsplit(".", 1)[-1]],
            tof_data=None,
            tof_name=None,
            maldi_candidates=[],
            sequence_16s=None,
            result_16s=[],
            detection_result=None,
        )
    tof = files.get("maldi_txt")
    if tof and tof.filename:
        if not tof.filename.lower().endswith(".txt"):
            raise ValueError("MALDI-TOF 原始文件只支持 TXT 格式")
        tof_data = tof.read(MAX_MALDI_TXT_BYTES + 1)
        if not tof_data or len(tof_data) > MAX_MALDI_TXT_BYTES:
            raise ValueError(f"请选择非空且不超过 {MAX_MALDI_TXT_LABEL} 的 MALDI-TOF TXT 文件")
        archive.update(
            tof_data=tof_data,
            tof_name=_original_name(tof.filename, "maldi_tof.txt"),
            maldi_candidates=[],
        )
    if "maldi_candidates" in form:
        archive["maldi_candidates"] = _validated_candidates(
            form["maldi_candidates"], "MALDI-TOF", text_fields=("sample_id",),
            ratio_fields=("score", "cosine_sim", "query_coverage", "ref_coverage"),
            count_fields=("matched_count",),
        )

    if "sequence_16s" in form:
        sequence = form["sequence_16s"].strip()
        archive["sequence_16s"] = normalize_16s_sequence(sequence) if sequence else None
        archive["result_16s"] = []
    if "result_16s" in form:
        results = _validated_candidates(
            form["result_16s"], "16S", ratio_fields=("similarity",),
            count_fields=("match_length", "query_length", "ref_length"), allow_object=True,
        )
        sequence = archive.get("sequence_16s")
        if results and (not sequence or any(row.get("query_length", len(sequence)) != len(sequence) for row in results)):
            raise ValueError("16S 比对结果与本次查询序列不一致，请重新比对")
        archive["result_16s"] = results

    if "detection_result" in form:
        conclusion = form["detection_result"].strip()
        if len(conclusion) > 10000:
            raise ValueError("检测结论不能超过 10000 个字符")
        archive["detection_result"] = conclusion or None

    chart = files.get("maldi_image")
    chart_data = _read_image(chart, "MALDI质谱图")[0] if chart and chart.filename else None
    return archive, chart_data
