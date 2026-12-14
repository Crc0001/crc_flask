"""知识库网页与远程 API 共用的列表、分页及详情字段。"""

import json
from dataclasses import dataclass
from types import SimpleNamespace

from flask_sqlalchemy.pagination import Pagination
from sqlalchemy import func, or_

from app.models import BacdiveRecord, SilvaSsuSequence
from app.services import private_knowledge
from app.services.knowledge_search import paginate_search


# 列表不需要详情 JSON、历史记录或原始数据。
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


@dataclass
class CatalogPage:
    pagination: Pagination | SimpleNamespace
    records: list
    local_records: list
    local_total: int
    batch_counts: dict
    private_stats: dict
    filters: dict


def search_catalog(args, query_text, genus, *, per_page=24):
    """使用已校验的关键词和属名，统一公开资料、批次编号与私有库三种检索。"""
    if args.get("environment_only") == "1":
        data = private_knowledge.private_search({**args, "per_page": per_page})
        page, pages = data["page"], data["pages"]
        pagination = SimpleNamespace(
            total=data["total"], page=page, pages=pages, per_page=data["per_page"],
            has_prev=page > 1, has_next=page < pages, prev_num=page - 1, next_num=page + 1,
        )
        return CatalogPage(
            pagination=pagination, records=[], local_records=data["records"], local_total=0,
            batch_counts={}, private_stats=data["private_stats"],
            filters={"q": query_text, "genus": genus, "domain": "", "type_strain": "",
                     "environment_only": True, "private_kind": data["kind"]},
        )

    domain = args.get("domain", "").strip()
    type_strain = args.get("type_strain", "").strip().lower()
    page = private_knowledge.page_number(args, "page")
    pagination = private_knowledge.batch_code_pagination(args, per_page)
    if pagination is not None:
        records = []
        local_records = [private_knowledge.batch_summary(batch) for batch in pagination.items]
        local_total = 0  # 编号命中的批次已计入分页总数。
    else:
        query = BacdiveRecord.query
        if domain:
            query = query.filter(BacdiveRecord.domain_name == domain)
        if type_strain in {"yes", "no"}:
            query = query.filter(BacdiveRecord.type_strain == type_strain)
        if genus:
            query = query.filter(BacdiveRecord.genus_name.like(f"%{genus}%"))
        pagination = paginate_search(query, query_text, page, per_page,
                                     list_columns=_BACDIVE_LIST_COLUMNS)
        records = pagination.items
        matches = private_knowledge.local_batch_matches(args)
        local_records = matches if page == 1 else []
        local_total = len(matches)

    return CatalogPage(
        pagination=pagination, records=records, local_records=local_records, local_total=local_total,
        batch_counts=private_knowledge.batch_reference_counts([r.species_name for r in records]),
        private_stats=private_knowledge.private_counts(),
        filters={"q": query_text, "genus": genus, "domain": domain, "type_strain": type_strain,
                 "environment_only": False, "private_kind": "all"},
    )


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


def record_sections(record):
    """网页和 JSON 返回相同的分类、详情顺序及历史字段。"""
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
    return {
        "taxonomy": taxonomy,
        "data_sections": data_sections,
        "strain_history": _parse_json_text(record.strain_history),
    }


def _silva_species_name(record):
    species_name = (record.species_name or "").strip()
    parts = species_name.split()
    generic_names = {"sp", "spp", "bacterium", "archaeon"}
    if len(parts) < 2 or parts[1].lower().rstrip(".") in generic_names:
        return None
    return species_name


def find_silva_sequences(record, limit=8):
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
