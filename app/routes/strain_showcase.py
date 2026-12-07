import json
import re
from types import SimpleNamespace
from urllib.parse import urlencode

import requests
from flask import (
    Blueprint,
    abort,
    current_app,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import func, or_
from sqlalchemy.orm import load_only, selectinload

from app.config import APP_ROLE
from app.extensions import db
from app.models import BacdiveRecord, BacdiveStrainMatch, SilvaSsuSequence, Strain, StrainMedium
from app.services.knowledge_search import (
    FULLTEXT_COLUMN_NAMES,
    MAX_QUERY_LENGTH,
    fulltext_query as _fulltext_query,
    paginate_search,
    sanitize_fulltext_query as _sanitize_fulltext_query,
    search_candidates as _search_candidates,
    validate_search_terms,
)


strain_showcase_bp = Blueprint("strain_showcase", __name__, url_prefix="/strain_showcase")

# 与数据库 ngram 全文索引 ft_bacdive_search 保持一致的列（缺列会报 "Can't find FULLTEXT index"）
_BACDIVE_FT_COLUMNS = tuple(getattr(BacdiveRecord, name) for name in FULLTEXT_COLUMN_NAMES)


@strain_showcase_bp.context_processor
def _search_template_context():
    return {"knowledge_query_max_length": MAX_QUERY_LENGTH}


def _invalid_search_response(error):
    return render_template(
        "strain_showcase/client_error.html", message=str(error), heading="检索条件有误",
        action_url=url_for("strain_showcase.index"), action_label="返回知识库",
    ), 400

# 列表页只加载必要列，避免把 description 等大字段全查出来
_BACDIVE_LIST_COLUMNS = (
    BacdiveRecord.id,
    BacdiveRecord.bacdive_id,
    BacdiveRecord.dsm_number,
    BacdiveRecord.domain_name,
    BacdiveRecord.family_name,
    BacdiveRecord.genus_name,
    BacdiveRecord.species_name,
    BacdiveRecord.species_name_zh,
    BacdiveRecord.full_scientific_name,
    BacdiveRecord.strain_designation,
    BacdiveRecord.type_strain,
    BacdiveRecord.description,
)


def _paginate_records(query, page, per_page):
    return (
        query.options(load_only(*_BACDIVE_LIST_COLUMNS))
        .paginate(page=page, per_page=per_page, error_out=False)
    )


def _static_image_url(path):
    if not path:
        return url_for("static", filename="uploads/placeholder.png")
    if path.startswith(("http://", "https://", "//", "/")):
        return path
    if path.startswith("static/"):
        return f"/{path}"
    return url_for("static", filename=path)


def _clean_json(value):
    if value in (None, {}, [], ""):
        return None
    return value


def _parse_json_text(value):
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if not stripped or stripped[0] not in "[{":
        return value
    try:
        return json.loads(stripped)
    except (TypeError, ValueError):
        return value


def _page_window(pagination, radius=2):
    total_pages = pagination.pages or 1
    start_page = max(1, pagination.page - radius)
    end_page = min(total_pages, pagination.page + radius)
    return range(start_page, end_page + 1), total_pages, start_page, end_page


def _silva_species_name(record):
    species_name = (record.species_name or "").strip()
    parts = species_name.split()
    generic_names = {"sp", "spp", "bacterium", "archaeon"}
    if len(parts) < 2 or parts[1].lower().rstrip(".") in generic_names:
        return None
    return species_name


def _find_silva_sequences(record, limit=8):
    species_name = _silva_species_name(record)
    genus_name = (record.genus_name or "").strip()
    if not species_name or not genus_name:
        return []

    escaped_species = species_name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    exact_match = SilvaSsuSequence.organism_name == species_name
    return (
        SilvaSsuSequence.query
        .filter(SilvaSsuSequence.genus_name == genus_name)
        .filter(or_(
            exact_match,
            SilvaSsuSequence.organism_name.like(
                f"{escaped_species} %", escape="\\"
            ),
        ))
        .order_by(exact_match.desc(), func.abs(SilvaSsuSequence.sequence_length - 1500))
        .limit(limit)
        .all()
    )


if APP_ROLE == "client":
    # ------------------------------------------------------------------
    # client 模式：知识库数据在我方本地，页面走代理（数据不落客户库）
    # ------------------------------------------------------------------

    def _knowledge_api(path, params=None):
        base_url = (current_app.config.get("HWISHAI_API_BASE_URL") or "").rstrip("/")
        machine_token = current_app.config.get("HWISHAI_API_TOKEN") or ""
        if not base_url or not machine_token:
            return None, "服务端未配置我方服务地址（HWISHAI_API_BASE_URL / HWISHAI_API_TOKEN）"
        read_timeout = int(current_app.config.get("HWISHAI_API_TIMEOUT", 300))
        try:
            resp = requests.get(
                f"{base_url}{path}",
                params=params or {},
                headers={"Authorization": f"Bearer {machine_token}"},
                timeout=(5, read_timeout),
            )
        except requests.RequestException as exc:
            current_app.logger.warning("知识库代理失败（%s%s）: %s", base_url, path, exc)
            return None, "无法连接我方知识库服务，请稍后重试"
        if resp.status_code == 404:
            abort(404)
        if resp.status_code == 401:
            return None, "我方知识库服务鉴权失败（机器令牌无效）"
        try:
            payload = resp.json()
        except ValueError:
            current_app.logger.warning("知识库服务返回非 JSON（%s%s）", base_url, path)
            return None, "我方知识库服务返回内容无法解析"
        if not payload.get("success"):
            return None, payload.get("message") or "知识库查询失败"
        from app.services.private_knowledge import localize_batch
        record = payload.get("record") or {}
        if record.get("kind") == "batch":
            localize_batch(record)
        for batch in record.get("culture_batches", []) + record.get("batches", []):
            localize_batch(batch)
        for batch in payload.get("local_records", []):
            localize_batch(batch)
        for strain in record.get("environment_strains", []):
            strain["detail_url"] = url_for("strain_showcase.environment_detail", strain_id=strain["id"])
        return payload, None

    @strain_showcase_bp.route("/", methods=["GET"])
    def index():
        try:
            validate_search_terms(request.args)
        except ValueError as exc:
            return _invalid_search_response(exc)
        payload, error = _knowledge_api(
            "/api/v1/knowledge/search",
            {key: value for key, value in request.args.items()},
        )
        if error:
            return render_template("strain_showcase/client_error.html", message=error)

        records = payload.get("records") or []
        page = int(payload.get("page") or 1)
        pages = int(payload.get("pages") or 1)
        total = int(payload.get("total") or 0) + int(payload.get("local_total") or 0)
        page_start = max(1, page - 2)
        page_end = min(pages, page + 2)
        query_pairs = [
            (key, value) for key, value in request.args.items() if key != "page"
        ]
        query_string = urlencode(query_pairs)
        return render_template(
            "strain_showcase/client_index.html",
            records=records,
            page=page,
            pages=pages,
            total=total,
            page_range=range(page_start, page_end + 1),
            query_string=query_string,
            filters=request.args,
            local_records=payload.get("local_records", []),
            private_stats=payload.get("private_stats") or {},
            private_kind=payload.get("private_kind") or "all",
        )

    @strain_showcase_bp.route("/<int:record_id>")
    def detail(record_id):
        payload, error = _knowledge_api(f"/api/v1/knowledge/{record_id}")
        if error:
            return render_template("strain_showcase/client_error.html", message=error)
        return render_template(
            "strain_showcase/client_detail.html",
            record=payload.get("record") or {},
        )

    @strain_showcase_bp.route("/environment/<int:strain_id>")
    def environment_detail(strain_id):
        payload, error = _knowledge_api(f"/api/v1/knowledge/private/strains/{strain_id}")
        if error:
            return render_template("strain_showcase/client_error.html", message=error), 502
        return render_template("strain_showcase/private_detail.html", item=payload["record"])

else:
    # ------------------------------------------------------------------
    # vendor 模式：本地 BacDive 库直查（原有实现）
    # ------------------------------------------------------------------

    @strain_showcase_bp.route("/", methods=["GET"])
    def index():
        from app.services.private_knowledge import (
            batch_code_pagination, batch_reference_counts, batch_summary, local_batch_matches,
            private_counts, private_search)
        try:
            query_text, genus = validate_search_terms(request.args)
        except ValueError as exc:
            return _invalid_search_response(exc)
        domain = request.args.get("domain", "").strip()
        type_strain = request.args.get("type_strain", "").strip().lower()
        environment_only = request.args.get("environment_only") == "1"
        page = max(request.args.get("page", 1, type=int), 1)
        per_page = 24

        if environment_only:
            payload = private_search({**request.args, "per_page": per_page})
            page, pages = payload["page"], payload["pages"]
            pagination = SimpleNamespace(total=payload["total"], page=page, pages=pages,
                                         has_prev=page > 1, has_next=page < pages,
                                         prev_num=page - 1, next_num=page + 1)
            page_range, total_pages, start_page, end_page = _page_window(pagination)
            return render_template(
                "strain_showcase/index.html", records=[], pagination=pagination,
                environment_by_record={}, batch_counts_by_species={},
                local_records=payload["records"], local_total=0,
                stats={"private": payload["private_stats"]},
                filters={"q": query_text, "genus": genus, "domain": "", "type_strain": "",
                         "environment_only": True, "private_kind": payload["kind"]},
                page_range=page_range, total_pages=total_pages,
                start_page=start_page, end_page=end_page)

        query = BacdiveRecord.query

        if domain:
            query = query.filter(BacdiveRecord.domain_name == domain)
        if type_strain in {"yes", "no"}:
            query = query.filter(BacdiveRecord.type_strain == type_strain)
        if genus:
            query = query.filter(BacdiveRecord.genus_name.like(f"%{genus}%"))

        query_without_search = query

        batch_page = batch_code_pagination(request.args, per_page)
        if batch_page is not None:
            pagination = batch_page
        elif query_text:
            pagination = paginate_search(query_without_search, query_text, page, per_page,
                                         list_columns=_BACDIVE_LIST_COLUMNS)
        else:
            pagination = _paginate_records(
                query_without_search.order_by(BacdiveRecord.bacdive_id.asc()), page, per_page
            )

        records = pagination.items if batch_page is None else []
        record_ids = [record.id for record in records]
        environment_by_record = {}
        if record_ids:
            matches = (
                BacdiveStrainMatch.query.options(selectinload(BacdiveStrainMatch.strain))
                .filter(BacdiveStrainMatch.bacdive_record_id.in_(record_ids))
                .all()
            )
            for match in matches:
                if match.strain and match.strain.is_active:
                    environment_by_record.setdefault(match.bacdive_record_id, match.strain)

        page_range, total_pages, start_page, end_page = _page_window(pagination)
        local_items = ([batch_summary(batch) for batch in batch_page.items]
                       if batch_page is not None else local_batch_matches(request.args))
        stats = {
            "records": db.session.query(func.count(BacdiveRecord.id)).scalar() or 0,
            "type_strains": (
                db.session.query(func.count(BacdiveRecord.id))
                .filter(BacdiveRecord.type_strain == "yes")
                .scalar()
                or 0
            ),
            "private": private_counts(),
        }

        return render_template(
            "strain_showcase/index.html",
            records=records,
            pagination=pagination,
            environment_by_record=environment_by_record,
            batch_counts_by_species=batch_reference_counts(
                [record.species_name for record in records]),
            local_records=local_items if batch_page is not None or page == 1 else [],
            local_total=0 if batch_page is not None else len(local_items),
            stats=stats,
            filters={
                "q": query_text,
                "domain": domain,
                "type_strain": type_strain,
                "genus": genus,
                "environment_only": environment_only,
                "private_kind": "all",
            },
            page_range=page_range,
            total_pages=total_pages,
            start_page=start_page,
            end_page=end_page,
        )

    @strain_showcase_bp.route("/<int:record_id>")
    def detail(record_id):
        from app.services.private_knowledge import related_batches
        record = BacdiveRecord.query.options(
            selectinload(BacdiveRecord.environment_matches).selectinload(BacdiveStrainMatch.strain)
        ).filter_by(id=record_id).first_or_404()

        environment_strains = []
        seen_ids = set()
        for match in record.environment_matches:
            strain = match.strain
            if strain and strain.is_active and strain.id not in seen_ids:
                environment_strains.append(strain)
                seen_ids.add(strain.id)

        if environment_strains:
            strain_ids = [strain.id for strain in environment_strains]
            environment_strains = (
                Strain.query.options(
                    selectinload(Strain.growth_cycles),
                    selectinload(Strain.media_links).selectinload(StrainMedium.medium),
                    selectinload(Strain.morphology),
                    selectinload(Strain.sources),
                    selectinload(Strain.strain_16s_records),
                )
                .filter(Strain.id.in_(strain_ids))
                .all()
            )

        silva_sequences = _find_silva_sequences(record)

        data_sections = [
            ("培养基", _clean_json(record.culture_medium)),
            ("培养温度", _clean_json(record.culture_temp)),
            ("培养 pH", _clean_json(record.culture_ph)),
            ("形态学", _clean_json(record.morphology)),
            ("生理与代谢", _clean_json(record.physiology)),
            ("分离与环境信息", _clean_json(record.isolation_info)),
            ("安全性", _clean_json(record.safety_info)),
            ("序列信息", _clean_json(record.sequence_info)),
            ("文献", _clean_json(record.literature_info)),
        ]

        taxonomy = [
            ("域", record.domain_name),
            ("门", record.phylum_name),
            ("纲", record.class_name),
            ("目", record.order_name),
            ("科", record.family_name),
            ("属", record.genus_name),
            ("种", record.species_name),
        ]

        return render_template(
            "strain_showcase/detail.html",
            record=record,
            taxonomy=taxonomy,
            silva_sequences=silva_sequences,
            data_sections=data_sections,
            strain_history=_parse_json_text(record.strain_history),
            environment_strains=environment_strains,
            static_image_url=_static_image_url,
            culture_batches=related_batches(record.species_name),
        )

    @strain_showcase_bp.route("/environment/<int:strain_id>")
    def environment_detail(strain_id):
        strain = Strain.query.filter_by(id=strain_id, is_active=True).first()
        if not strain:
            abort(404)
        record = (db.session.query(BacdiveRecord.id).join(BacdiveStrainMatch)
                  .filter(BacdiveStrainMatch.strain_id == strain.id)
                  .order_by(BacdiveRecord.bacdive_id).first())
        if record:
            return detail(record.id)
        from app.services.private_knowledge import related_batches
        local_record = {"species_name": strain.scientific_name, "species_name_zh": strain.name,
                        "strain_designation": strain.strain_code, "domain_name": strain.category or "本地菌株",
                        "ncbi_matching_level": "本地私有资料", "bacdive_id": None}
        return render_template("strain_showcase/detail.html", record=local_record,
                               taxonomy=[("学名", strain.scientific_name)], strain_history=None,
                               environment_strains=[strain],
                               culture_batches=related_batches(strain.scientific_name, by_scientific_name=True),
                               silva_sequences=[], data_sections=[], static_image_url=_static_image_url)


@strain_showcase_bp.route("/private")
def private_index():
    return redirect(url_for("strain_showcase.index", q=request.args.get("q", ""), environment_only="1"))


@strain_showcase_bp.route("/private/batches/<int:batch_id>")
def batch_detail(batch_id):
    if APP_ROLE == "client":
        payload, error = _knowledge_api(f"/api/v1/knowledge/private/batches/{batch_id}", dict(request.args))
        if error:
            return render_template("strain_showcase/client_error.html", message=error), 502
    else:
        from app.services.private_knowledge import batch_detail_payload
        payload = batch_detail_payload(batch_id, request.args)
    batch = payload["record"]
    if batch.get("reference_record_id"):
        return redirect(url_for("strain_showcase.detail", record_id=batch["reference_record_id"],
                                batch=batch_id,
                                _anchor=f"culture-batch-{batch_id}"))
    from app.services.private_knowledge import local_record
    record = local_record(batch)
    if APP_ROLE == "client":
        record.update(culture_batches=[batch], environment_strains=batch.get("same_species_strains", []),
                      data_sections=[], taxonomy=[], silva_sequences=[])
        return render_template("strain_showcase/client_detail.html", record=record,
                               force_research=True)
    ids = [strain["id"] for strain in batch.get("same_species_strains", [])]
    legacy = Strain.query.options(
        selectinload(Strain.growth_cycles),
        selectinload(Strain.media_links).selectinload(StrainMedium.medium),
        selectinload(Strain.morphology), selectinload(Strain.sources),
        selectinload(Strain.strain_16s_records)).filter(Strain.id.in_(ids)).all() if ids else []
    return render_template("strain_showcase/detail.html", record=record,
                           taxonomy=[("域", record["domain_name"]), ("属", record["genus_name"]),
                                     ("种", record["species_name"])],
                           strain_history=None, environment_strains=legacy, silva_sequences=[], data_sections=[],
                           culture_batches=[batch],
                           static_image_url=_static_image_url, force_research=True)


@strain_showcase_bp.route("/private/images/<int:image_id>")
def private_media(image_id):
    from app.services.private_knowledge import proxy_image, serve_image
    return (proxy_image if APP_ROLE == "client" else serve_image)(
        image_id, request.args.get("thumbnail") == "1")
