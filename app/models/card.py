"""CARD reference data stored in the application's own database."""
from app.extensions import db


class CardGene(db.Model):
    __tablename__ = "card_gene"
    aro_accession = db.Column(db.String(32), primary_key=True)
    model_id = db.Column(db.String(32))
    model_type = db.Column(db.String(96), index=True)
    gene_name = db.Column(db.String(512), index=True)
    card_short_name = db.Column(db.String(255))
    bitscore_cutoff = db.Column(db.String(64))
    cvterm_id = db.Column(db.String(32))


class CardTaxon(db.Model):
    __tablename__ = "card_taxon"
    taxid = db.Column(db.Integer, primary_key=True, autoincrement=False)
    name = db.Column(db.String(512))


class CardCategory(db.Model):
    __tablename__ = "card_category"
    id = db.Column(db.Integer, primary_key=True)
    category_class = db.Column(db.String(96), nullable=False)
    category_name = db.Column(db.String(512), nullable=False)
    category_accession = db.Column(db.String(32), index=True)
    __table_args__ = (db.UniqueConstraint("category_class", "category_name", name="uq_card_category"),)


class CardGeneCategory(db.Model):
    __tablename__ = "card_gene_category"
    id = db.Column(db.Integer, primary_key=True)
    aro_accession = db.Column(db.String(32), db.ForeignKey("card_gene.aro_accession"), nullable=False, index=True)
    category_class = db.Column(db.String(96), nullable=False)
    category_name = db.Column(db.String(512), nullable=False)
    __table_args__ = (db.UniqueConstraint("aro_accession", "category_class", "category_name", name="uq_card_gene_category"),)


class CardGeneOrganism(db.Model):
    __tablename__ = "card_gene_organism"
    id = db.Column(db.Integer, primary_key=True)
    aro_accession = db.Column(db.String(32), db.ForeignKey("card_gene.aro_accession"), nullable=False, index=True)
    taxid = db.Column(db.Integer, db.ForeignKey("card_taxon.taxid"), index=True)
    source_organism = db.Column(db.String(512))
    protein_accession = db.Column(db.String(128))
    dna_accession = db.Column(db.String(128))
    amr_gene_family = db.Column(db.Text)


class CardSequence(db.Model):
    __tablename__ = "card_sequence"
    id = db.Column(db.Integer, primary_key=True)
    aro_accession = db.Column(db.String(32), db.ForeignKey("card_gene.aro_accession"), nullable=False, index=True)
    protein_accession = db.Column(db.String(128))
    dna_accession = db.Column(db.String(128))
    seq_type = db.Column(db.String(16), nullable=False)
    sequence = db.Column(db.Text, nullable=False)


class CardMutation(db.Model):
    __tablename__ = "card_mutation"
    id = db.Column(db.Integer, primary_key=True)
    aro_accession = db.Column(db.String(32), db.ForeignKey("card_gene.aro_accession"), nullable=False, index=True)
    mutation = db.Column(db.Text)
    parameter_type = db.Column(db.String(128))
    model_type = db.Column(db.String(96))
    citation = db.Column(db.Text)


class CardLiterature(db.Model):
    __tablename__ = "card_literature"
    id = db.Column(db.Integer, primary_key=True)
    # CARD includes literature AROs without a gene model; keep those records.
    aro_accession = db.Column(db.String(32), index=True)
    pmid = db.Column(db.Text)
    doi = db.Column(db.Text)
    isbn = db.Column(db.String(128))


class CardSourceRegistry(db.Model):
    __tablename__ = "card_source_registry"
    id = db.Column(db.Integer, primary_key=True)
    source = db.Column(db.String(64))
    version = db.Column(db.String(64))
    downloaded_at = db.Column(db.String(32))
    url = db.Column(db.Text)
    source_sha256 = db.Column(db.String(64), nullable=False)


CARD_TABLES = {
    "gene": CardGene.__table__, "taxon": CardTaxon.__table__,
    "category": CardCategory.__table__, "gene_category": CardGeneCategory.__table__,
    "gene_organism": CardGeneOrganism.__table__, "sequence": CardSequence.__table__,
    "mutation": CardMutation.__table__, "literature": CardLiterature.__table__,
    "source_registry": CardSourceRegistry.__table__,
}

# Preserve CARD string distinctions and make imports transactional on MySQL.
for _table in CARD_TABLES.values():
    _table.dialect_options["mysql"]["engine"] = "InnoDB"
    _table.dialect_options["mysql"]["charset"] = "utf8mb4"
    _table.dialect_options["mysql"]["collate"] = "utf8mb4_bin"
