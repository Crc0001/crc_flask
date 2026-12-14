"""Import HSM research material and supplemental MALDI-TOF images.

The collection identifies a delivery, not a culture date. Repeated imports are checked
against workbook and image hashes. --curate-existing trims archive copies using
--selection and applies the confirmed --na-meaning; source files stay intact.
--tof-photos adds numbered spectra to existing batches without changing experiments.
--batch-details-xlsx supplements collection locations and 16S evidence from HS2026.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from datetime import datetime

import openpyxl
from PIL import Image, ImageOps
from flask import Flask
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Config
from app.extensions import db
from app.models import BacdiveRecord, BatchImage, BatchObservation, CultureBatch, Strain


CATEGORIES = {"CBA": "CBA", "TSA": "TSA", "革兰氏染色": "gram"}
BIO_CODES = ["gram", "glucose", "sucrose", "lactose", "indole", "catalase"]
MORPH_CODES = ["size", "shape", "edge", "color", "elevation", "surface", "optics", "texture"]
TABLES = [CultureBatch.__table__, BatchObservation.__table__, BatchImage.__table__]


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_rows(sheet, start, code_col):
    result = {}
    for row in sheet.iter_rows(min_row=start):
        code = str(row[code_col - 1].value or "").strip()
        if not code:
            continue
        if not re.fullmatch(r"HSM\d{3}", code) or code in result:
            raise ValueError(f"编号错误或重复：{sheet.title}!{row[code_col - 1].coordinate}")
        result[code] = row
    return result


def prepare(xlsx, photo_root, collection, selection=None, na_meaning=None):
    book_sha = digest(xlsx)
    workbook = openpyxl.load_workbook(xlsx, data_only=False)
    bio, morph, disinfect = (workbook[name] for name in ("生化", "形态", "消毒剂敏感性"))
    bio_rows = read_rows(bio, 3, 2)
    morph_rows = read_rows(morph, 2, 1)
    disinfect_rows = read_rows(disinfect, 18, 2)
    folders = {}
    for folder in sorted(photo_root.iterdir()):
        if folder.is_dir():
            code = folder.name.split()[0]
            if code in folders or not re.fullmatch(r"HSM\d{3}", code):
                raise ValueError("图片目录编号错误或重复：" + folder.name)
            folders[code] = folder
    if not bio_rows or not (bio_rows.keys() == morph_rows.keys() == disinfect_rows.keys() == folders.keys()):
        raise ValueError("三张表与图片目录的编号集合不一致，拒绝部分导入")
    old = [dict(row) for row in db.session.execute(select(Strain.id, Strain.name, Strain.scientific_name,
                                                         Strain.strain_code).where(Strain.is_active.is_(True))).mappings()]
    prepared = []
    for code in sorted(bio_rows):
        b, m, d = bio_rows[code], morph_rows[code], disinfect_rows[code]
        name = str(b[2].value).strip()
        scientific = re.findall(r"（([A-Za-z][^）]+)）", str(m[1].value))
        if not scientific:
            raise ValueError("形态表缺少拉丁学名：" + code)
        original_name = scientific[-1]
        scientific = re.sub(r"\s*\(Bacillus\)", "", original_name).strip()
        notes = ["原始材料未提供培养人、接种时间与培养条件；按 HSM 材料组建档，实际培养批次边界待补充。"]
        status, reference = "unmatched", None
        if re.search(r"\bsp\.$", scientific):
            status = "genus_only"
            notes.append("仅有属级学名，未自动关联任何具体种或 BacDive 菌株。")
        elif scientific.endswith("subsp."):
            status = "unresolved"
            notes.append("学名中的 subsp. 缺少亚种名，保留原文待核对。")
        else:
            reference = db.session.scalar(select(BacdiveRecord.species_name).where(
                BacdiveRecord.species_name == scientific).limit(1))
            if reference:
                status = "exact"
            else:
                notes.append("暂无完全同名 BacDive 参考；未自动替换为相似学名或同义名。")
        candidates = [row for row in old if (row["scientific_name"] or "").casefold() == scientific.casefold()]
        observations = []
        for col, test in enumerate(BIO_CODES, 3):
            cell = b[col]
            raw = str(cell.value or "").strip()
            result = {"阳": "positive", "+": "positive", "阴": "negative", "-": "negative"}.get(raw, "unresolved")
            observations.append(dict(section="biochemical", test_code=test, label=str(bio.cell(2, col + 1).value),
                                     raw_value=raw, result=result,
                                     review_status="needs_review" if result == "unresolved" else "recorded",
                                     source_sheet=bio.title, source_cell=cell.coordinate))
            if result == "unresolved":
                notes.append(f"{bio.title}!{cell.coordinate} 结果“{raw}”保留原文，未强制转为阳性。")
        for col, test in enumerate(MORPH_CODES, 2):
            cell = m[col]
            observations.append(dict(section="morphology", test_code=test, label=str(morph.cell(1, col + 1).value),
                                     raw_value=str(cell.value or ""), review_status="recorded",
                                     source_sheet=morph.title, source_cell=cell.coordinate))
        for col, test, concentration, rule_row in [(5, "ethanol", "75% (v/v)", 4),
                                                    (7, "bzk", "1% (v/v)", 5),
                                                    (9, "hydrogen_peroxide", "3% (v/v)", 6)]:
            cell = d[col]
            raw, interpretation = str(cell.value or "").strip(), str(d[col + 1].value or "").strip()
            measured = re.fullmatch(r"(\d+(?:\.\d+)?)\s*mm", raw)
            if raw.upper() != "NA" and measured is None:
                raise ValueError(f"未识别的抑菌圈原始值：{disinfect.title}!{cell.coordinate}={raw}")
            observations.append(dict(section="disinfectant", test_code=test,
                                     label=str(disinfect.cell(16, col + 1).value), raw_value=raw,
                                     result="measured" if measured else (na_meaning or "not_tested"),
                                     numeric_value=float(measured.group(1)) if measured else None,
                                     unit="mm" if measured else None, original_interpretation=interpretation,
                                     review_status="rule_unverified" if measured or na_meaning == "no_inhibition_zone" else "needs_review",
                                     source_sheet=disinfect.title, source_cell=cell.coordinate,
                                     conditions={"concentration": concentration, "method": str(d[4].value),
                                                 "protocol_original": str(disinfect["A2"].value),
                                                 "rule_original": {str(disinfect.cell(3, c).value): str(disinfect.cell(rule_row, c).value)
                                                                   for c in (5, 6, 7, 8)}}))
            if not measured:
                if na_meaning == "no_inhibition_zone":
                    observations[-1]["conditions"].update(
                        na_definition="本批实验人员确认：NA 表示无抑菌圈",
                        na_definition_source="用户转述实验人员确认，导入参数 --na-meaning=no_inhibition_zone",
                        source_note_original=str(disinfect["A13"].value))
                    if not any("NA 说明" in note for note in notes):
                        notes.append("NA 说明按本批实验人员确认更正为无抑菌圈；原表 A13 的未测试注释保留追溯，未将 NA 换算为数值直径。")
                else:
                    notes.append(f"{disinfect.title}!{cell.coordinate}=NA（未测试），原判定“{interpretation}”待核对。")
        files = []
        for category_dir in sorted(folders[code].iterdir()):
            if not category_dir.is_dir() or category_dir.name not in CATEGORIES:
                raise ValueError("未识别的照片类别：" + str(category_dir))
            category_files = sorted(category_dir.iterdir())
            if not category_files:
                raise ValueError("照片类别为空：" + str(category_dir))
            for number, path in enumerate(category_files):
                if not path.is_file() or path.suffix.lower() not in {".jpg", ".jpeg"}:
                    raise ValueError("存在未识别的媒体文件：" + str(path))
                date = re.search(r"IMG_(\d{8}_\d{6})", path.name)
                files.append({"path": path, "category": CATEGORIES[category_dir.name],
                              "source_relative_path": path.relative_to(photo_root).as_posix(),
                              "captured_at": datetime.strptime(date.group(1), "%Y%m%d_%H%M%S") if date else None,
                              "is_representative": number == 0})
        selected_files = []
        for category in CATEGORIES.values():
            candidates_for_category = [file for file in files if file["category"] == category]
            if not candidates_for_category:
                continue
            requested = (selection or {}).get(code, {}).get(category, {}).get("path")
            chosen = next((file for file in candidates_for_category if file["source_relative_path"] == requested), None) if requested else candidates_for_category[0]
            if chosen is None:
                raise ValueError(f"代表图不在对应材料与类别中：{code} {category} {requested}")
            selected_files.append(dict(chosen, is_representative=True))
        prepared.append({"batch": dict(import_key=hashlib.sha256(f"{collection}:{code}".encode()).hexdigest(),
                                        collection=collection, source_code=code, name=name,
                                        scientific_name=scientific, original_scientific_name=original_name,
                                        reference_name=reference, identity_status=status,
                                        source_file=xlsx.name, source_sha256=book_sha,
                                        source_rows={bio.title:b[0].row, morph.title:m[0].row, disinfect.title:d[0].row},
                                        review_notes=notes),
                         "observations": observations, "files": selected_files,
                         "source_files": files, "candidates": candidates})
    workbook.close()
    return prepared


def archive_image(source, root):
    staging = root / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=staging, suffix=".jpg")
    temp_path = Path(temp_name)
    try:
        h = hashlib.sha256()
        before = source.stat()
        with os.fdopen(fd, "wb") as target, source.open("rb") as incoming:
            for chunk in iter(lambda: incoming.read(1024 * 1024), b""):
                h.update(chunk)
                target.write(chunk)
        if (before.st_size, before.st_mtime_ns) != (source.stat().st_size, source.stat().st_mtime_ns):
            raise ValueError("复制过程中源文件发生变化：" + str(source))
        sha = h.hexdigest()
        with Image.open(temp_path) as im:
            image_format = im.format
            if image_format not in {"JPEG", "PNG"}:
                raise ValueError("文件内容不是 JPEG 或 PNG：" + str(source))
            im.load()
            width, height = im.size
            extension = ".png" if image_format == "PNG" else ".jpg"
            relative = Path("originals") / sha[:2] / (sha + extension)
            thumbnail = Path("thumbnails") / sha[:2] / (sha + extension)
            original_path, thumb_path = root / relative, root / thumbnail
            preview = ImageOps.exif_transpose(im).copy()
            if image_format == "JPEG":
                preview = preview.convert("RGB")
            preview.thumbnail((1440, 1440) if image_format == "PNG" else (720, 720))
            thumb_path.parent.mkdir(parents=True, exist_ok=True)
            valid_thumbnail = False
            if thumb_path.exists():
                try:
                    with Image.open(thumb_path) as existing_thumbnail:
                        existing_thumbnail.load()
                    valid_thumbnail = True
                except (OSError, ValueError):
                    pass
            if not valid_thumbnail:
                thumb_fd, thumb_temp_name = tempfile.mkstemp(dir=thumb_path.parent, suffix=".jpg")
                try:
                    with os.fdopen(thumb_fd, "wb") as output:
                        if image_format == "PNG":
                            preview.save(output, "PNG")
                        else:
                            preview.save(output, "JPEG", quality=84)
                    Path(thumb_temp_name).replace(thumb_path)
                finally:
                    Path(thumb_temp_name).unlink(missing_ok=True)
        original_path.parent.mkdir(parents=True, exist_ok=True)
        if original_path.exists():
            if digest(original_path) != sha:
                raise ValueError("已有归档文件的哈希不一致：" + str(original_path))
        else:
            temp_path.replace(original_path)
        return dict(sha256=sha, storage_path=relative.as_posix(), thumbnail_path=thumbnail.as_posix(),
                    width=width, height=height)
    finally:
        temp_path.unlink(missing_ok=True)


def apply_import(prepared, root, xlsx, curate_existing=False):
    # Release preview SELECT metadata locks before MySQL creates FK tables
    # using a separate connection.
    db.session.rollback()
    db.metadata.create_all(db.engine, tables=TABLES)
    added = images = observations = skipped = 0
    removed = corrections = curated = 0
    cleanup_paths = set()
    try:
        for item in prepared:
            data = item["batch"]
            existing = CultureBatch.query.filter_by(import_key=data["import_key"]).first()
            if existing:
                if existing.source_sha256 != data["source_sha256"]:
                    raise ValueError("同一交付编号的 Excel 已变化，拒绝覆盖：" + data["source_code"])
                expected = {f["source_relative_path"]: f for f in item["files"]}
                core_images = [im for im in existing.images if im.category in CATEGORIES.values()]
                old_paths = {im.source_relative_path for im in core_images}
                if old_paths != expected.keys() and not (curate_existing and expected.keys() <= old_paths):
                    raise ValueError("已导入批次的图片清单发生变化：" + data["source_code"])
                source_files = {file["source_relative_path"]: file["path"] for file in item["source_files"]}
                changed = False
                for im in core_images:
                    source = source_files.get(im.source_relative_path)
                    if source is None or digest(source) != im.sha256:
                        raise ValueError("已导入批次的源图片发生变化：" + im.source_relative_path)
                    if not (root / im.storage_path).is_file() or not (root / im.thumbnail_path).is_file():
                        raise ValueError("已导入媒体文件缺失：" + im.source_relative_path)
                    if digest(root / im.storage_path) != im.sha256:
                        raise ValueError("已归档媒体的哈希不一致：" + im.source_relative_path)
                    if im.source_relative_path not in expected:
                        cleanup_paths.update((im.storage_path, im.thumbnail_path))
                        existing.images.remove(im)
                        removed += 1
                        changed = True
                    else:
                        im.is_representative = True
                        try:
                            with Image.open(root / im.thumbnail_path) as thumbnail:
                                thumbnail.load()
                        except (OSError, ValueError):
                            archive_image(source, root)
                if curate_existing:
                    existing.review_notes = data["review_notes"]
                    expected_observations = {(o["section"], o["test_code"]): o for o in item["observations"]}
                    for observation in existing.observations:
                        desired = expected_observations.get((observation.section, observation.test_code))
                        if desired is None:
                            continue
                        if observation.raw_value == "NA" and desired.get("result") == "no_inhibition_zone":
                            if observation.result != desired["result"]:
                                corrections += 1
                            for field in ("result", "review_status", "conditions"):
                                value = desired[field]
                                if field == "conditions":
                                    value = {**(observation.conditions or {}), **value}
                                setattr(observation, field, value)
                if changed:
                    curated += 1
                skipped += 1
                continue
            batch = CultureBatch(**data)
            db.session.add(batch)
            db.session.flush()
            for observation in item["observations"]:
                db.session.add(BatchObservation(batch_id=batch.id, **observation))
                observations += 1
            for file in item["files"]:
                metadata = archive_image(file["path"], root)
                db.session.add(BatchImage(batch_id=batch.id, category=file["category"],
                                          original_filename=file["path"].name,
                                          source_relative_path=file["source_relative_path"],
                                          captured_at=file["captured_at"],
                                          captured_at_source="filename" if file["captured_at"] else None,
                                          is_representative=file["is_representative"], **metadata))
                images += 1
                if images % 50 == 0:
                    print(f"归档进度：{images} 张", flush=True)
            added += 1
        db.session.flush()
        for item in prepared:
            batch = CultureBatch.query.filter_by(import_key=item["batch"]["import_key"]).one()
            core_images = [im for im in batch.images if im.category in CATEGORIES.values()]
            core_observations = [obs for obs in batch.observations
                                 if obs.section in {"biochemical", "morphology", "disinfectant"}]
            if len(core_images) != len(item["files"]) or len(core_observations) != len(item["observations"]):
                raise RuntimeError("提交前记录数校验失败：" + batch.source_code)
            actual = {(o.section, o.test_code): o for o in core_observations}
            for expected in item["observations"]:
                observation = actual[(expected["section"], expected["test_code"])]
                for key, value in expected.items():
                    actual_value = getattr(observation, key)
                    if key == "conditions":
                        # Confirmed supplements may coexist with the original workbook fields.
                        actual_value = {field: (actual_value or {}).get(field) for field in value}
                    if actual_value != value:
                        raise RuntimeError("提交前原始值校验失败：" + batch.source_code)
        expected_sha = prepared[0]["batch"]["source_sha256"]
        if digest(xlsx) != expected_sha:
            raise ValueError("导入期间 Excel 发生变化，拒绝提交")
        source_archive = root / "sources" / (expected_sha + ".xlsx")
        source_archive.parent.mkdir(parents=True, exist_ok=True)
        if not source_archive.exists():
            source_archive.write_bytes(xlsx.read_bytes())
        if digest(source_archive) != expected_sha:
            raise ValueError("Excel 来源归档的哈希不一致，拒绝提交")
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    # Only remove archive copies whose original source files were hash-checked
    # above, and which are no longer referenced by any collection.
    used_paths = {path for row in db.session.query(BatchImage.storage_path, BatchImage.thumbnail_path).all() for path in row}
    resolved_root = root.resolve()
    for relative in cleanup_paths - used_paths:
        path = (root / relative).resolve()
        if not path.is_relative_to(resolved_root):
            raise ValueError("归档清理路径越界，已停止")
        path.unlink(missing_ok=True)
    return {"added_batches": added, "added_images": images, "added_observations": observations,
            "verified_existing_batches": skipped, "curated_batches": curated,
            "removed_extra_images": removed, "corrected_na_definitions": corrections,
            "retained_images": sum(len(p["files"]) for p in prepared)}


def import_tof_images(photo_root, collection, root, apply=False):
    """Attach one source TOF image to each explicitly numbered HSM batch."""
    batches = CultureBatch.query.filter_by(collection=collection).all()
    by_code = {batch.source_code: batch for batch in batches}
    if not batches or len(by_code) != len(batches):
        raise ValueError("目标交付不存在或批次编号不唯一，拒绝导入 TOF 谱图")
    prepared, seen = [], set()
    for source in sorted(photo_root.iterdir()):
        if not source.is_file() or source.suffix.lower() not in {".png", ".jpg", ".jpeg"} or not re.fullmatch(r"HSM\d{3}", source.stem):
            raise ValueError("TOF 文件名必须为 HSM 编号及图片扩展名：" + source.name)
        code = source.stem
        if code in seen or code not in by_code:
            raise ValueError("TOF 编号重复或不存在于目标批次：" + code)
        seen.add(code)
        with Image.open(source) as image:
            if image.format not in {"PNG", "JPEG"}:
                raise ValueError("TOF 文件内容不是 PNG 或 JPEG：" + source.name)
            image.load()
        sha = digest(source)
        existing = [image for image in by_code[code].images if image.category == "tof"]
        relative = "TOF/" + source.name
        if len(existing) > 1 or (existing and (existing[0].sha256 != sha or existing[0].source_relative_path != relative)):
            raise ValueError("批次已存在不同的 TOF 谱图，拒绝覆盖：" + code)
        prepared.append((source, by_code[code], sha, relative, existing[0] if existing else None))
    if not prepared:
        raise ValueError("TOF 目录中没有图片")
    added = 0
    if apply:
        try:
            for source, batch, sha, relative, existing in prepared:
                metadata = archive_image(source, root)
                if metadata["sha256"] != sha:
                    raise ValueError("导入期间 TOF 原图发生变化：" + source.name)
                if existing:
                    if existing.storage_path != metadata["storage_path"] or existing.thumbnail_path != metadata["thumbnail_path"]:
                        raise ValueError("TOF 归档路径不一致：" + source.name)
                    existing.is_representative = True
                else:
                    db.session.add(BatchImage(batch_id=batch.id, category="tof", original_filename=source.name,
                                              source_relative_path=relative, is_representative=True, **metadata))
                    added += 1
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
    return {"mode": "apply" if apply else "preview", "collection": collection,
            "source_images": len(prepared), "matched_batches": len(seen),
            "missing_codes": sorted(set(by_code) - seen), "added_images": added,
            "verified_existing_images": sum(existing is not None for *_, existing in prepared)}


def import_batch_details(xlsx, collection, root, apply=False):
    """Supplement existing HSM batches by code, retaining the original research identity."""
    source_sha = digest(xlsx)
    workbook = openpyxl.load_workbook(xlsx, read_only=True, data_only=False)
    try:
        sheet = workbook["HS2026"]
        expected_headers = {5: "样本名称", 6: "16s物种英文名称", 7: "16s物种中文名称",
                            8: "采集地", 11: "序列长度(bp)", 12: "登录号", 18: "序列"}
        if any(str(sheet.cell(1, col).value or "").strip() != label
               for col, label in expected_headers.items()):
            raise ValueError("HS2026 表头与预期不一致，停止导入")
        rows = {}
        for row in sheet.iter_rows(min_row=2):
            code = str(row[4].value or "").strip().upper()
            if not code:
                continue
            if not re.fullmatch(r"HSM\d{3}", code) or code in rows:
                raise ValueError(f"样本名称应为唯一 HSM 编号：HS2026!E{row[4].row}")
            rows[code] = row
        batches = CultureBatch.query.filter_by(collection=collection).all()
        by_code = {batch.source_code: batch for batch in batches}
        if not batches or len(by_code) != len(batches):
            raise ValueError("交付不存在或 HSM 编号重复，停止导入")
        missing = sorted(by_code.keys() - rows.keys())
        if missing:
            raise ValueError("工作表缺少既有批次：" + ", ".join(missing))
        prepared, differences, length_notes = [], [], []
        for code, batch in sorted(by_code.items()):
            row = rows[code]
            number = row[4].row
            location = str(row[7].value or "").strip()
            raw_sequence = str(row[17].value or "")
            sequence = re.sub(r"\s+", "", raw_sequence).upper()
            if not location or not sequence or re.search(r"[^ACGTRYSWKMBDHVN]", sequence):
                raise ValueError(f"{code} 的来源为空或序列含无法识别的字符")
            scientific_name = str(row[5].value or "").strip()
            name_differs = " ".join(scientific_name.split()).casefold() != " ".join(batch.scientific_name.split()).casefold()
            if name_differs:
                differences.append(code)
            reported_length = row[10].value
            if reported_length != len(sequence):
                length_notes.append(code)
            similarity = row[12].value
            similarity_percent = None
            if isinstance(similarity, (int, float)) and not isinstance(similarity, bool):
                if "%" in row[12].number_format:
                    similarity_percent = round(similarity * 100, 8)
                elif similarity > 1 or similarity == 0:
                    similarity_percent = similarity
            provenance = {"source_file": xlsx.name, "source_sha256": source_sha,
                          "sample_name": code, "source_row": number}
            source = dict(section="source", test_code="collection_location", label="采集来源",
                          raw_value=location, result=None, numeric_value=None, unit=None,
                          original_interpretation=None, review_status="recorded",
                          conditions=provenance, source_sheet="HS2026", source_cell=f"H{number}")
            seq = dict(section="sequence", test_code="16s", label="16S rRNA 序列",
                       raw_value=raw_sequence, result=None, numeric_value=len(sequence), unit="bp",
                       original_interpretation=None,
                       review_status="needs_review" if name_differs or code in length_notes else "recorded",
                       source_sheet="HS2026", source_cell=f"R{number}",
                       conditions={**provenance, "scientific_name": scientific_name,
                                   "name": str(row[6].value or ""), "reported_length": reported_length,
                                   "reference_accession": str(row[11].value or ""),
                                   "similarity_raw": similarity, "similarity_percent": similarity_percent,
                                   "similarity_number_format": row[12].number_format,
                                   "title": str(row[18].value or ""),
                                   "sequence_sha256": hashlib.sha256(sequence.encode("ascii")).hexdigest()})
            existing = {(obs.section, obs.test_code): obs for obs in batch.observations}
            for desired in (source, seq):
                current = existing.get((desired["section"], desired["test_code"]))
                if current and any(getattr(current, key) != value for key, value in desired.items()):
                    raise ValueError(f"{code} 已有不同的来源或 16S 资料，停止覆盖")
                prepared.append((batch.id, desired, current is not None))
    finally:
        workbook.close()
    if digest(xlsx) != source_sha:
        raise ValueError("核对期间工作簿发生变化，停止导入")
    added = 0
    if apply:
        archive = root / "sources" / (source_sha + ".xlsx")
        archive.parent.mkdir(parents=True, exist_ok=True)
        if not archive.exists():
            archive.write_bytes(xlsx.read_bytes())
        if digest(archive) != source_sha or digest(xlsx) != source_sha:
            raise ValueError("来源工作簿归档校验失败，停止导入")
        try:
            for batch_id, desired, exists in prepared:
                if not exists:
                    db.session.add(BatchObservation(batch_id=batch_id, **desired))
                    added += 1
            db.session.flush()
            for batch_id, desired, _ in prepared:
                current = BatchObservation.query.filter_by(
                    batch_id=batch_id, section=desired["section"], test_code=desired["test_code"]).one()
                for key, value in desired.items():
                    if getattr(current, key) != value:
                        raise RuntimeError(f"补充资料提交前校验失败：批次 {batch_id} / {desired['section']} / {key}")
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
    return {"mode": "apply" if apply else "preview", "source_file": xlsx.name,
            "source_sha256": source_sha, "sheet": "HS2026", "source_rows": len(rows),
            "matched_batches": len(batches), "new_observations": added,
            "verified_existing_observations": sum(exists for _, _, exists in prepared),
            "additional_source_codes": sorted(rows.keys() - by_code.keys()),
            "identification_name_differences": differences, "sequence_length_notes": length_notes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xlsx", type=Path)
    parser.add_argument("--photos", type=Path)
    parser.add_argument("--tof-photos", type=Path, help="按 HSM 文件名补充 TOF 谱图")
    parser.add_argument("--batch-details-xlsx", type=Path, help="从 HS2026 补充既有 HSM 批次来源和 16S")
    parser.add_argument("--collection", required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--selection", type=Path, help="各材料 TSA/CBA/染色代表图清单")
    parser.add_argument("--na-meaning", choices=["not_tested", "no_inhibition_zone"],
                        help="明确本交付中 NA 的实验含义，避免再次按歧义注释推断")
    parser.add_argument("--curate-existing", action="store_true", help="按代表图清单精简本交付，并应用已确认的 NA 释义")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not args.collection.strip() or len(args.collection) > 128:
        parser.error("交付编号不能为空且最多 128 字符")
    if args.batch_details_xlsx:
        if args.xlsx or args.photos or args.tof_photos or args.na_meaning or args.selection or args.curate_existing:
            parser.error("--batch-details-xlsx 使用独立补充模式，不能混用其他导入参数")
    elif args.tof_photos:
        if args.xlsx or args.photos or args.na_meaning or args.selection or args.curate_existing:
            parser.error("--tof-photos 使用独立补充模式，不能混用 Excel/培养图导入参数")
    elif not args.xlsx or not args.photos or not args.na_meaning:
        parser.error("Excel 导入必须指定 --xlsx、--photos 和 --na-meaning")
    project = Path(__file__).resolve().parents[1]
    app = Flask(__name__, instance_path=str(project / "instance"))
    app.config.from_object(Config)
    if app.config["APP_ROLE"] != "vendor":
        parser.error("私有材料仅导入 vendor")
    db.init_app(app)
    with app.app_context():
        if args.batch_details_xlsx:
            report = import_batch_details(args.batch_details_xlsx.resolve(strict=True), args.collection,
                                          project / "instance" / "private_knowledge", apply=args.apply)
            if args.report:
                args.report.parent.mkdir(parents=True, exist_ok=True)
                args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return
        if args.tof_photos:
            report = import_tof_images(args.tof_photos.resolve(strict=True), args.collection,
                                       project / "instance" / "private_knowledge", apply=args.apply)
            if args.report:
                args.report.parent.mkdir(parents=True, exist_ok=True)
                args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return
        selection = json.loads(args.selection.read_text(encoding="utf-8")) if args.selection else None
        prepared = prepare(args.xlsx.resolve(strict=True), args.photos.resolve(strict=True), args.collection,
                           selection=selection, na_meaning=args.na_meaning)
        report = {"mode": "apply" if args.apply else "preview", "collection": args.collection,
                  "na_meaning": args.na_meaning,
                  "batches": len(prepared), "images": sum(len(p["files"]) for p in prepared),
                  "observations": sum(len(p["observations"]) for p in prepared),
                  "source_images": sum(len(p["source_files"]) for p in prepared),
                  "materials": [{**p["batch"], "same_species_candidates": p["candidates"],
                                 "image_counts": {cat:sum(f["category"] == cat for f in p["files"]) for cat in CATEGORIES.values()}}
                                for p in prepared]}
        if args.apply:
            # Read a second time before commit so source edits cannot silently change provenance.
            expected_sha = prepared[0]["batch"]["source_sha256"]
            if digest(args.xlsx) != expected_sha:
                raise ValueError("预览过程中 Excel 发生变化，拒绝导入")
            report["result"] = apply_import(prepared, project / "instance" / "private_knowledge", args.xlsx,
                                            curate_existing=args.curate_existing)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({k:v for k,v in report.items() if k != "materials"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
