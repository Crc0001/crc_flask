"""Import CARD SQLite into the configured application database, without touching business tables.

Usage: python scripts/import_card_data.py --source C:/path/card_db.sqlite
Existing CARD data is never replaced by this initial-import command.
"""
import argparse
import hashlib
import json
import pathlib
import sqlite3
import sys
from collections import Counter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from flask import Flask
from sqlalchemy import select, func
from app.config import Config
from app.extensions import db
from app.models.card import CARD_TABLES


def digest_rows(rows, columns):
    return Counter(json.dumps([row[column] for column in columns], ensure_ascii=False,
                              sort_keys=True, separators=(",", ":")) for row in rows)


def import_card(source, engine):
    source = pathlib.Path(source).resolve(strict=True)
    fingerprint = hashlib.sha256(source.read_bytes()).hexdigest()
    data, columns = {}, {}
    with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as con:
        con.row_factory = sqlite3.Row
        if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("CARD 源数据库完整性检查失败")
        for name in CARD_TABLES:
            columns[name] = [r[1] for r in con.execute('PRAGMA table_info("' + name + '")')]
            data[name] = [dict(row) for row in con.execute('SELECT * FROM "' + name + '"')]
    for name, table in CARD_TABLES.items():
        for column in table.columns:
            limit = getattr(column.type, "length", None)
            if limit and any(isinstance(row.get(column.name), str) and len(row[column.name]) > limit for row in data[name]):
                raise ValueError("CARD 字段超出目标长度: " + name + "." + column.name)
    if not data["source_registry"] or not data["gene"] or not data["sequence"]:
        raise ValueError("CARD 源数据库缺少版本、基因或序列数据")
    # Fail before DDL if references are inconsistent.
    genes = {r["aro_accession"] for r in data["gene"]}
    taxa = {r["taxid"] for r in data["taxon"]}
    for name in ("gene_category", "gene_organism", "sequence", "mutation"):
        if any(r["aro_accession"] not in genes for r in data[name]):
            raise ValueError(name + " 包含无法关联到基因的记录")
    if any(r["taxid"] is not None and r["taxid"] not in taxa for r in data["gene_organism"]):
        raise ValueError("来源菌种存在缺失 taxid")
    db.metadata.create_all(engine, tables=list(CARD_TABLES.values()))
    with engine.begin() as con:
        existing = {name: con.scalar(select(func.count()).select_from(table))
                    for name, table in CARD_TABLES.items()}
        if any(existing.values()):
            for name, table in CARD_TABLES.items():
                actual = con.execute(select(*[table.c[col] for col in columns[name]])).mappings().all()
                if digest_rows(actual, columns[name]) != digest_rows(data[name], columns[name]):
                    raise ValueError("已有 CARD 数据与输入不一致；本命令拒绝覆盖，请先备份并安排版本迁移")
            return {"status": "already_imported", "counts": existing, "sha256": fingerprint}
        for name, table in CARD_TABLES.items():
            rows = data[name]
            if name == "source_registry":
                rows = [dict(row, source_sha256=fingerprint) for row in rows]
            for start in range(0, len(rows), 500):
                con.execute(table.insert(), rows[start:start + 500])
        # Verify every original value, including duplicates and NULLs, before commit.
        for name, table in CARD_TABLES.items():
            actual = con.execute(select(*[table.c[col] for col in columns[name]])).mappings().all()
            if digest_rows(actual, columns[name]) != digest_rows(data[name], columns[name]):
                raise RuntimeError("导入校验失败: " + name)
    return {"status": "imported", "counts": {k: len(v) for k, v in data.items()},
            "sha256": fingerprint, "version": data["source_registry"][0]["version"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    args = parser.parse_args()
    app = Flask(__name__)
    app.config.from_object(Config)
    if app.config.get("APP_ROLE") != "vendor":
        parser.error("CARD 参考库仅导入 vendor 数据库")
    db.init_app(app)
    with app.app_context():
        print(json.dumps(import_card(args.source, db.engine), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
