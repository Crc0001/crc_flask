"""CARD lookup and bounded sequence analysis using the application's database."""
import re
import threading
import time
from collections import defaultdict
from sqlalchemy import select, func, or_
from app.extensions import db
from app.models.card import (
    CARD_TABLES, CardGene, CardGeneCategory, CardGeneOrganism,
    CardSequence, CardMutation, CardLiterature, CardSourceRegistry,
)
from app.services import card_alignment as alignment

_CACHE = {}
_CACHE_LOCK = threading.Lock()
ANALYSIS_LOCK = threading.BoundedSemaphore(1)
MAX_TEXT_BYTES = 32 * 1024
MAX_DNA_LENGTH = 6000
MAX_PROTEIN_LENGTH = 2000
METHOD = "CARD 参考序列近似比对与策展位点核对；不使用官方 RGI 分级。"


def row_dict(row):
    return {c.name: getattr(row, c.name) for c in row.__table__.columns}


def normalize_aro(value):
    value = re.sub(r"\s+", "", value or "").upper()
    if not value:
        return ""
    return "ARO:" + re.sub(r"^ARO:?", "", value)


def stats():
    source = db.session.execute(select(CardSourceRegistry).order_by(CardSourceRegistry.id)).scalars().first()
    counts = {name: db.session.scalar(select(func.count()).select_from(table))
              for name, table in CARD_TABLES.items()}
    return {"source": row_dict(source) if source else None, "counts": counts,
            "method": METHOD, "limits": {"dna": MAX_DNA_LENGTH, "protein": MAX_PROTEIN_LENGTH}}


def _catalog():
    key = id(db.engine)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached and time.monotonic() - cached[0] < 60:
            return cached[1]
        genes = {g.aro_accession: row_dict(g) for g in db.session.execute(select(CardGene)).scalars()}
        categories, organisms, mutations = defaultdict(list), defaultdict(list), defaultdict(list)
        for r in db.session.execute(select(CardGeneCategory)).scalars():
            categories[r.aro_accession].append((r.category_class, r.category_name))
        for r in db.session.execute(select(CardGeneOrganism)).scalars():
            if r.source_organism:
                organisms[r.aro_accession].append(r.source_organism)
        for r in db.session.execute(select(CardMutation)).scalars():
            mutations[r.aro_accession].append((r.mutation, r.parameter_type))
        for aro, gene in genes.items():
            gene["organism"] = "; ".join(sorted(set(organisms[aro])))
            for field, kind in (("family", "AMR Gene Family"), ("drug", "Drug Class"), ("mech", "Resistance Mechanism")):
                gene[field] = "; ".join(sorted({name for cls, name in categories[aro] if cls == kind}))
        source = db.session.execute(select(CardSourceRegistry).order_by(CardSourceRegistry.id)).scalars().first()
        data = {"genes": genes, "mutations": mutations, "version": source.version if source else "",
                "sha256": source.source_sha256 if source else "", "references": None}
        _CACHE[key] = (time.monotonic(), data)
        return data


def _references(catalog):
    with _CACHE_LOCK:
        if catalog["references"] is None:
            refs = []
            query = select(CardSequence).join(CardGene, CardSequence.aro_accession == CardGene.aro_accession).where(
                or_(CardSequence.seq_type == "protein", CardGene.model_type == "rRNA gene variant model"))
            for row in db.session.execute(query).scalars():
                gene = catalog["genes"].get(row.aro_accession)
                if not gene:
                    continue
                rec = dict(gene, sequence=row.sequence.upper(), seq_type=row.seq_type,
                           protein_accession=row.protein_accession, dna_accession=row.dna_accession,
                           mutations=catalog["mutations"].get(row.aro_accession, []))
                rec["_k"] = alignment.kmers(rec["sequence"], 5 if row.seq_type == "protein" else 8)
                refs.append(rec)
            catalog["references"] = refs
        return catalog["references"]


def knowledge(filters, page=1, per_page=25):
    mode = filters.get("mode", "genes")
    if mode not in ("genes", "mutations"):
        raise ValueError("查询类型无效")
    query = select(CardMutation, CardGene).join(CardGene, CardMutation.aro_accession == CardGene.aro_accession) if mode == "mutations" else select(CardGene)
    gene = (filters.get("gene") or "").strip()
    strain = (filters.get("strain") or "").strip()
    aro = normalize_aro(filters.get("aro"))
    term = (filters.get("q") or "").strip()
    model = (filters.get("model_type") or "").strip()
    mutation = (filters.get("mutation") or "").strip()
    if gene:
        query = query.where(func.lower(CardGene.gene_name).contains(gene.lower(), autoescape=True))
    if aro:
        query = query.where(CardGene.aro_accession == aro)
    if model:
        query = query.where(CardGene.model_type == model)
    if strain:
        query = query.where(select(CardGeneOrganism.id).where(
            CardGeneOrganism.aro_accession == CardGene.aro_accession,
            func.lower(CardGeneOrganism.source_organism).contains(strain.lower(), autoescape=True)).exists())
    if term:
        query = query.where(or_(func.lower(CardGene.gene_name).contains(term.lower(), autoescape=True),
                                func.lower(CardGene.aro_accession).contains(term.lower(), autoescape=True),
                                select(CardGeneCategory.id).where(
                                    CardGeneCategory.aro_accession == CardGene.aro_accession,
                                    func.lower(CardGeneCategory.category_name).contains(term.lower(), autoescape=True)).exists()))
    if mode == "mutations" and mutation:
        query = query.where(func.lower(CardMutation.mutation).contains(mutation.lower(), autoescape=True))
    point = (filters.get("point") or "").strip()
    if point and (not point.isdigit() or not 1 <= int(point) <= 1000000):
        raise ValueError("位点位置应为正整数")
    catalog = _catalog()
    if mode == "mutations":
        rows = db.session.execute(query.order_by(CardGene.gene_name, CardMutation.id)).all()
        if point:
            pattern = re.compile(r"(?<![0-9])" + str(int(point)) + r"(?![0-9])")
            rows = [(m, g) for m, g in rows if pattern.search(m.mutation or "")]
        total = len(rows)
        items = [dict(catalog["genes"][g.aro_accession], mutation=m.mutation,
                      parameter_type=m.parameter_type, citation=m.citation)
                 for m, g in rows[(page - 1)*per_page:page*per_page]]
    else:
        total = db.session.scalar(select(func.count()).select_from(query.subquery()))
        rows = db.session.execute(query.order_by(CardGene.gene_name, CardGene.aro_accession)
                                  .offset((page - 1)*per_page).limit(per_page)).scalars()
        items = [dict(catalog["genes"][g.aro_accession],
                      mutation_count=len(catalog["mutations"].get(g.aro_accession, []))) for g in rows]
    return {"items": items, "total": total, "page": page, "per_page": per_page,
            "version": catalog["version"]}


def gene_detail(aro):
    aro = normalize_aro(aro)
    catalog = _catalog()
    gene = catalog["genes"].get(aro)
    if gene is None:
        return None
    detail = dict(gene)
    for key, model in (("organisms", CardGeneOrganism), ("categories", CardGeneCategory),
                       ("mutations", CardMutation), ("literature", CardLiterature)):
        detail[key] = [row_dict(r) for r in db.session.execute(select(model).where(model.aro_accession == aro)).scalars()]
    detail["sequences"] = [dict(seq_type=r.seq_type, protein_accession=r.protein_accession,
                               dna_accession=r.dna_accession, sequence=r.sequence)
                           for r in db.session.execute(select(CardSequence).where(CardSequence.aro_accession == aro)).scalars()]
    return detail


def parse_sequence(text):
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise ValueError("序列文本过大，请输入单条基因序列")
    lines = [line.strip() for line in text.lstrip("\ufeff").splitlines() if line.strip()]
    headers = [i for i, line in enumerate(lines) if line.startswith(">")]
    if len(headers) > 1 or (headers and headers[0] != 0):
        raise ValueError("目前每次分析一条序列，请拆分多条 FASTA 后提交")
    name = lines[0][1:200] if headers else "query"
    seq = re.sub(r"\s+", "", "".join(lines[1:] if headers else lines)).upper()
    if not re.fullmatch(r"[A-Z*]+", seq or ""):
        raise ValueError("序列包含无效字符；仅支持 FASTA 或纯序列文本")
    dna = set(seq) <= set("ACGTUN")
    if not dna and not set(seq) <= set("ACDEFGHIKLMNPQRSTVWYBXZJUO*"):
        raise ValueError("序列字符不受支持")
    limit = MAX_DNA_LENGTH if dna else MAX_PROTEIN_LENGTH
    if not 20 <= len(seq) <= limit:
        raise ValueError("序列长度应为 20–%d 个字符" % limit)
    return name, seq.replace("U", "T") if dna else seq, dna


def _rank(frames, refs, k, limit):
    candidates = {}
    for frame_label, query in frames:
        qk = alignment.kmers(query, k)
        for ref in refs:
            shared = len(qk & ref["_k"])
            if not shared:
                continue
            old = candidates.get(ref["aro_accession"])
            if old is None or shared > old[0]:
                candidates[ref["aro_accession"]] = (shared, frame_label, query, ref)
    return sorted(candidates.values(), key=lambda x: -x[0])[:limit]


def _variant_summary(variants):
    counts = {key: 0 for key in ("mutant", "wildtype", "other", "no_align", "frameshift_manual")}
    grouped = defaultdict(list)
    for item in variants:
        counts[item["call"]] += 1
        grouped[item["record"]].append(item)
    # Combined/co-dependent records require every listed component to match.
    carried = [raw for raw, items in grouped.items() if items and all(v["call"] == "mutant" for v in items)]
    return counts, carried


def analyze(text):
    name, sequence, dna = parse_sequence(text)
    catalog = _catalog()
    refs = _references(catalog)
    if not refs:
        raise ValueError("CARD 参考库尚未导入")
    protein_refs = [r for r in refs if r["seq_type"] == "protein"]
    frames = [(str(i + 1), aa) for i, aa in enumerate(alignment.six_frames(sequence))] if dna else [("protein", sequence)]
    warnings, hits, variants = [], [], []
    remaining_cells = 18000000

    def allowed(query, reference):
        nonlocal remaining_cells
        cells = len(query) * len(reference)
        if cells > 2500000 or cells > remaining_cells:
            if not warnings:
                warnings.append("部分候选超出本次计算规模限制，结果可能不完整；请提交更短的目标基因片段。")
            return False
        remaining_cells -= cells
        return True

    for shared, frame, query, ref in _rank(frames, protein_refs, 5, 15):
        if not allowed(query, ref["sequence"]):
            continue
        score, ident, alen, cov = alignment.sw_local(query, ref["sequence"])
        if score > 0:
            hits.append({key: ref.get(key) for key in ("aro_accession", "gene_name", "model_type", "organism", "drug", "mech", "family")} |
                        {"score": score, "ident": round(100*ident, 1), "query_cov": round(100*cov, 1),
                         "reference_cov": round(100*alen/len(ref["sequence"]), 1), "frame": frame})
    hits.sort(key=lambda h: (-h["score"], -h["ident"]))
    groups = [(frames, [r for r in protein_refs if r["mutations"]], 5, "protein")]
    if dna:
        groups.append(([("+", sequence), ("-", sequence.translate(alignment.COMP)[::-1])],
                       [r for r in refs if r["seq_type"] == "dna" and r["model_type"] == "rRNA gene variant model" and r["mutations"]],
                       8, "nucleotide"))
    for query_frames, candidates, k, space in groups:
        for shared, frame, query, ref in _rank(query_frames, candidates, k, 2):
            if not allowed(query, ref["sequence"]):
                continue
            mapping, ident, alen = alignment.align_map(ref["sequence"], query)
            cov = alen / len(ref["sequence"])
            if ident < (0.8 if space == "nucleotide" else 0.7) or cov < 0.5:
                continue
            calls, warning = alignment._classify(ref, query, mapping)
            counts, carried = _variant_summary(calls)
            if ident < 0.9:
                warning = "参考相似度偏低，请人工核对。" + (warning or "")
            variants.append({"aro_accession": ref["aro_accession"], "gene_name": ref["gene_name"],
                             "space": space, "frame": frame, "ident": round(ident*100, 1),
                             "reference_cov": round(cov*100, 1), "counts": counts,
                             "carried": carried, "variants": calls, "warning": warning,
                             "differences": alignment._diff(ref, query, mapping) if ident >= 0.9 else []})
    return {"name": name, "type": "DNA" if dna else "protein", "length": len(sequence),
            "version": catalog["version"], "source_sha256": catalog["sha256"],
            "algorithm": "card-local-1", "method": METHOD, "hits": hits,
            "variants": variants, "warnings": warnings,
            "parameters": {"homolog_candidates": 15, "variant_candidates_per_space": 2,
                           "protein_variant_min_identity": 0.7, "nucleotide_variant_min_identity": 0.8,
                           "variant_min_reference_coverage": 0.5}}
