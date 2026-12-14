"""Private culture evidence shared by vendor pages and the authenticated API."""
from pathlib import Path
import re

from flask import abort, current_app, has_request_context, request, send_file, url_for
from sqlalchemy import inspect, or_
from sqlalchemy.orm import load_only, selectinload

from app.extensions import db
from app.models import BacdiveRecord, BatchImage, CultureBatch, Strain, StrainMedium


SECTIONS = {"morphology": "本批形态观察", "biochemical": "本批生化结果",
            "disinfectant": "消毒剂实验结果"}
RESULTS = {"positive": "阳性", "negative": "阴性", "not_tested": "未测试",
           "no_inhibition_zone": "无抑菌圈", "unresolved": "原文待确认", "measured": "已测量"}
IDENTITIES = {"exact": "已关联同名参考", "genus_only": "仅鉴定到属，待确认种名",
              "unresolved": "学名待核对", "unmatched": "暂无同名 BacDive 参考"}


def storage_root():
    return Path(current_app.instance_path) / "private_knowledge"


def page_number(args, key, default=1, maximum=None):
    try:
        value = max(int(args.get(key, default)), 1)
    except (ValueError, TypeError):
        value = default
    return min(value, maximum) if maximum else value


def tables_ready():
    engine = db.engine
    if not has_request_context():
        return inspect(engine).has_table(CultureBatch.__tablename__)
    key = (current_app._get_current_object(), engine, CultureBatch.__tablename__)
    cache = request.environ.setdefault("hwishai.private_knowledge_tables", {})
    if key not in cache:
        cache[key] = inspect(engine).has_table(CultureBatch.__tablename__)
    return cache[key]


def media_url(image_id, thumbnail=False):
    return url_for("strain_showcase.private_media", image_id=image_id,
                   **({"thumbnail": "1"} if thumbnail else {}))


def batch_summary(batch):
    cover = next((im for im in batch.images if im.is_representative and im.category == "TSA"), None)
    if cover is None:
        cover = next(iter(batch.images), None)
    return {"kind": "batch", "id": batch.id, "name": batch.name,
            "scientific_name": batch.scientific_name, "source_code": batch.source_code,
            "collection": batch.collection, "operator": batch.operator,
            "inoculated_at": batch.inoculated_at.isoformat() if batch.inoculated_at else None,
            "identity_status": batch.identity_status,
            "identity_label": IDENTITIES.get(batch.identity_status, batch.identity_status),
            "image_count": len(batch.images), "review_count": len(batch.review_notes or []),
            "thumbnail_url": media_url(cover.id, True) if cover else None,
            "thumbnail_image_id": cover.id if cover else None,
            "detail_url": url_for("strain_showcase.batch_detail", batch_id=batch.id)}


def legacy_summary(strain):
    return {"kind": "strain", "id": strain.id, "name": strain.name,
            "scientific_name": strain.scientific_name, "source_code": strain.strain_code,
            "detail_url": url_for("strain_showcase.environment_detail", strain_id=strain.id,
                                  view="legacy", _anchor=f"environment-strain-{strain.id}")}


def private_counts():
    strain_count = Strain.query.filter_by(is_active=True).count()
    batch_count = CultureBatch.query.count() if tables_ready() else 0
    return {"total": strain_count + batch_count, "strain_count": strain_count,
            "batch_count": batch_count}


def private_search(args):
    """Count and paginate private entries independently of public reference matches."""
    kind = args.get("private_kind") or args.get("kind") or "all"
    if kind not in {"all", "strain", "batch"}:
        kind = "all"
    page = page_number(args, "page")
    per_page = page_number(args, "per_page", 24, 100)
    q = (args.get("q") or "").strip()
    genus = (args.get("genus") or "").strip()
    counts = private_counts()
    matches = []
    for entry_kind, model in (("strain", Strain), ("batch", CultureBatch)):
        if kind not in {"all", entry_kind} or not counts[entry_kind + "_count"]:
            continue
        if entry_kind == "strain":
            query = model.query.options(load_only(Strain.id, Strain.name, Strain.scientific_name,
                                                 Strain.strain_code)).filter_by(is_active=True)
            code = Strain.strain_code
        else:
            query = model.query.options(selectinload(CultureBatch.images))
            code = CultureBatch.source_code
        if q:
            pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            query = query.filter(or_(model.name.like(pattern, escape="\\"),
                                     model.scientific_name.like(pattern, escape="\\"),
                                     code.like(pattern, escape="\\")))
        if genus:
            escaped = genus.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            query = query.filter(db.func.substring_index(model.scientific_name, " ", 1).like(
                "%" + escaped + "%", escape="\\"))
        for item in query.all():
            source_code = item.strain_code if entry_kind == "strain" else item.source_code
            matches.append((entry_kind, source_code or "", item.id, item))
    matches.sort(key=lambda row: (0 if row[0] == "strain" else 1, row[1].casefold(), row[2]))
    total = len(matches)
    pages = max((total + per_page - 1) // per_page, 1)
    page = min(page, pages)
    selected = matches[(page - 1) * per_page:page * per_page]
    records = [(legacy_summary if row[0] == "strain" else batch_summary)(row[3]) for row in selected]
    return {"success": True, "records": records, "page": page, "pages": pages,
            "per_page": per_page, "total": total, "kind": kind,
            "batch_count": counts["batch_count"], "strain_count": counts["strain_count"],
            "private_stats": counts}


def related_batches(scientific_name, by_scientific_name=False):
    if not scientific_name or not tables_ready():
        return []
    column = CultureBatch.scientific_name if by_scientific_name else CultureBatch.reference_name
    batches = (CultureBatch.query.options(selectinload(CultureBatch.images))
               .filter(column == scientific_name)
               .order_by(CultureBatch.id.desc()).all())
    return [batch_detail_payload(batch.id, {})["record"] for batch in batches]


def batch_code_pagination(args, per_page=24):
    """Search HSM identifiers as private batches, including linked public references."""
    code = (args.get("q") or "").strip().upper()
    if not re.fullmatch(r"HSM\d*", code) or not tables_ready():
        return None
    query = CultureBatch.query.options(selectinload(CultureBatch.images)).filter(
        CultureBatch.source_code.like(code + "%"))
    if args.get("domain", "").strip() not in {"", "Bacteria"} or args.get("type_strain", "").strip().lower() == "yes":
        query = query.filter(db.false())
    genus = (args.get("genus") or "").strip()
    if genus:
        escaped = genus.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.filter(db.func.substring_index(CultureBatch.scientific_name, " ", 1).like(
            "%" + escaped + "%", escape="\\"))
    return query.order_by(CultureBatch.source_code, CultureBatch.id).paginate(
        page=page_number(args, "page"), per_page=per_page, error_out=False)


def local_batch_matches(args):
    """Keep unlinked evidence and private-name matches discoverable in the main list."""
    if not tables_ready() or args.get("type_strain", "").strip().lower() == "yes" or args.get("domain", "").strip() not in {"", "Bacteria"}:
        return []
    query = CultureBatch.query.options(selectinload(CultureBatch.images))
    q = (args.get("q") or "").strip()
    if q:
        pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.filter(or_(CultureBatch.reference_name.is_(None),
                                 CultureBatch.name.like(pattern, escape="\\")))
        query = query.filter(or_(CultureBatch.name.like(pattern, escape="\\"),
                                 CultureBatch.scientific_name.like(pattern, escape="\\"),
                                 CultureBatch.source_code.like(pattern, escape="\\")))
    else:
        query = query.filter(CultureBatch.reference_name.is_(None))
    genus = (args.get("genus") or "").strip()
    if genus:
        escaped = genus.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.filter(db.func.substring_index(CultureBatch.scientific_name, " ", 1).like(
            "%" + escaped + "%", escape="\\"))
    return [batch_summary(batch) for batch in query.order_by(CultureBatch.id).all()]


def batch_reference_counts(names):
    if not names or not tables_ready():
        return {}
    return dict(db.session.query(CultureBatch.reference_name, db.func.count(CultureBatch.id))
                .filter(CultureBatch.reference_name.in_(names)).group_by(CultureBatch.reference_name).all())


def batch_detail_payload(batch_id, args):
    batch = CultureBatch.query.options(selectinload(CultureBatch.observations),
                                       selectinload(CultureBatch.images)).filter_by(id=batch_id).first_or_404()
    result = batch_summary(batch)
    result.update({"operator": batch.operator, "inoculated_at": batch.inoculated_at.isoformat() if batch.inoculated_at else None,
                   "culture_conditions": batch.culture_conditions or {}, "source_file": batch.source_file,
                   "source_sha256": batch.source_sha256, "source_rows": batch.source_rows,
                   "review_notes": batch.review_notes or [],
                   "original_scientific_name": batch.original_scientific_name})
    result["sections"] = [{"title": label, "key": section, "records": [
        {"label": obs.label, "raw_value": obs.raw_value, "result": RESULTS.get(obs.result, obs.result),
         "numeric_value": obs.numeric_value, "unit": obs.unit,
         "original_interpretation": obs.original_interpretation,
         "review_status": obs.review_status, "conditions": obs.conditions or {},
         "source_sheet": obs.source_sheet, "source_cell": obs.source_cell}
        for obs in batch.observations if obs.section == section]} for section, label in SECTIONS.items()]
    source = next((obs for obs in batch.observations
                   if obs.section == "source" and obs.test_code == "collection_location"), None)
    sequence = next((obs for obs in batch.observations
                     if obs.section == "sequence" and obs.test_code == "16s"), None)
    result["collection_source"] = ({"value": source.raw_value, "source_sheet": source.source_sheet,
                                    "source_cell": source.source_cell, **(source.conditions or {})}
                                   if source else None)
    result["sequence_16s"] = None
    if sequence:
        metadata = sequence.conditions or {}
        bases = re.sub(r"\s+", "", sequence.raw_value).upper()
        result["sequence_16s"] = {**metadata, "sequence": bases, "length": len(bases),
                                   "source_sheet": sequence.source_sheet, "source_cell": sequence.source_cell,
                                   "name_differs": " ".join(metadata.get("scientific_name", "").split()).casefold()
                                   != " ".join(batch.scientific_name.split()).casefold(),
                                   "length_differs": metadata.get("reported_length") != len(bases)}
    images = [next((im for im in batch.images if im.category == category and im.is_representative), None)
              for category in ("TSA", "CBA", "gram")]
    result["images"] = [{"id": im.id, "category": im.category,
                               "label": "革兰氏染色" if im.category == "gram" else im.category,
                               "filename": im.original_filename,
                               "captured_at": im.captured_at.isoformat() if im.captured_at else None,
                               "captured_at_source": im.captured_at_source,
                               "width": im.width, "height": im.height,
                               "url": media_url(im.id), "thumbnail_url": media_url(im.id, True),
                               "representative": True} for im in images if im is not None]
    result["tof_images"] = [{"id": im.id, "filename": im.original_filename,
                             "url": media_url(im.id), "thumbnail_url": media_url(im.id, True),
                             "width": im.width, "height": im.height}
                            for im in batch.images if im.category == "tof" and im.is_representative]
    # These are same-species references, never an assertion of isolate identity.
    candidates = Strain.query.filter(db.func.lower(Strain.scientific_name) == batch.scientific_name.lower(),
                                     Strain.is_active.is_(True)).all()
    result["same_species_strains"] = [legacy_summary(s) for s in candidates]
    result["other_batches"] = [batch_summary(other) for other in CultureBatch.query.options(
        selectinload(CultureBatch.images)).filter_by(scientific_name=batch.scientific_name).order_by(CultureBatch.id).all()]
    refs = (db.session.query(BacdiveRecord.id, BacdiveRecord.bacdive_id,
                             BacdiveRecord.strain_designation, BacdiveRecord.species_name)
            .filter(BacdiveRecord.species_name == batch.reference_name)
            .order_by(BacdiveRecord.bacdive_id).limit(8).all()) if batch.reference_name else []
    result["references"] = [{"id": r.id, "bacdive_id": r.bacdive_id,
                             "name": r.strain_designation or r.species_name,
                             "url": url_for("strain_showcase.detail", record_id=r.id)} for r in refs]
    result["reference_record_id"] = refs[0].id if refs else None
    return {"success": True, "record": result}


def local_record(batch):
    return {"species_name": batch["scientific_name"], "species_name_zh": batch["name"],
            "full_scientific_name": batch.get("original_scientific_name"),
            "strain_designation": batch["source_code"], "bacdive_id": None,
            "domain_name": "Bacteria", "genus_name": batch["scientific_name"].split()[0],
            "ncbi_matching_level": "本地记录，BacDive 关联待确认", "source_file": batch.get("source_file")}


def localize_batch(batch):
    """Build customer URLs on the receiving app, rather than reuse vendor prefixes."""
    if batch.get("kind") == "strain":
        batch["detail_url"] = url_for("strain_showcase.environment_detail", strain_id=batch["id"],
                                      view="legacy", _anchor=f"environment-strain-{batch['id']}")
        return batch
    batch["detail_url"] = url_for("strain_showcase.batch_detail", batch_id=batch["id"])
    if batch.get("thumbnail_image_id"):
        batch["thumbnail_url"] = media_url(batch["thumbnail_image_id"], True)
    for image in batch.get("images", []) + batch.get("tof_images", []):
        image["url"], image["thumbnail_url"] = media_url(image["id"]), media_url(image["id"], True)
    if batch.get("images"):
        batch["thumbnail_url"] = batch["images"][0]["thumbnail_url"]
    for reference in batch.get("references", []):
        reference["url"] = url_for("strain_showcase.detail", record_id=reference["id"])
    for strain in batch.get("same_species_strains", []):
        strain["detail_url"] = url_for("strain_showcase.environment_detail", strain_id=strain["id"])
    for other in batch.get("other_batches", []):
        other["detail_url"] = url_for("strain_showcase.batch_detail", batch_id=other["id"])
    return batch


def legacy_detail_payload(strain_id):
    strain = Strain.query.options(selectinload(Strain.sources), selectinload(Strain.morphology),
                                  selectinload(Strain.strain_16s_records),
                                  selectinload(Strain.media_links).selectinload(StrainMedium.medium)).filter_by(
                                      id=strain_id, is_active=True).first_or_404()
    result = legacy_summary(strain)
    morphology = strain.morphology
    fields = [("菌落大小", "colony_size"), ("形状", "colony_shape"), ("边缘", "colony_edge"),
              ("颜色", "colony_color"), ("质地", "colony_texture"), ("隆起", "colony_elevation"),
              ("光学特性", "colony_opacity"), ("细胞形态", "cell_shape")]
    result.update({"summary": strain.summary, "sources": [s.location for s in strain.sources],
                   "media": [m.medium.name for m in strain.media_links if m.medium],
                   "morphology": [{"label": label, "value": getattr(morphology, key)} for label, key in fields
                                  if morphology and getattr(morphology, key)],
                   "sequences": [s.strain_16s for s in strain.strain_16s_records],
                   "batches": related_batches(strain.scientific_name, by_scientific_name=True)})
    return {"success": True, "record": result}


def serve_image(image_id, thumbnail=False):
    image = db.session.get(BatchImage, image_id)
    if image is None or not image.is_representative:
        abort(404)
    root = storage_root().resolve()
    path = (root / (image.thumbnail_path if thumbnail else image.storage_path)).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        abort(404)
    mimetype = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}.get(path.suffix.lower())
    if mimetype is None:
        abort(404)
    response = send_file(path, mimetype=mimetype, conditional=True, max_age=86400)
    response.cache_control.public = False
    response.cache_control.private = True
    return response


def proxy_image(image_id, thumbnail=False):
    import requests
    base = (current_app.config.get("HWISHAI_API_BASE_URL") or "").rstrip("/")
    token = current_app.config.get("HWISHAI_API_TOKEN") or ""
    if not base or not token:
        abort(502)
    try:
        with requests.get(f"{base}/api/v1/knowledge/private/images/{image_id}",
                          params={"thumbnail": "1" if thumbnail else "0"},
                          headers={"Authorization": f"Bearer {token}"},
                          timeout=(5, 60), stream=True) as upstream:
            if upstream.status_code != 200:
                abort(404 if upstream.status_code == 404 else 502)
            mimetype = upstream.headers.get("Content-Type", "").split(";")[0].strip()
            if mimetype not in {"image/jpeg", "image/png"}:
                abort(502)
            chunks, size = [], 0
            for chunk in upstream.iter_content(65536):
                size += len(chunk)
                if size > 32 * 1024 * 1024:
                    abort(502)
                chunks.append(chunk)
    except requests.RequestException:
        abort(502)
    response = current_app.response_class(b"".join(chunks), mimetype=mimetype)
    response.headers["Cache-Control"] = "private, max-age=86400"
    return response
