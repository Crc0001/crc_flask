"""Shared BacDive search limits, execution fallback, and MySQL index definition."""
import re
import time

from flask import current_app
from sqlalchemy import inspect, or_, text
from sqlalchemy.dialects.mysql import match
from sqlalchemy.exc import DBAPIError, UnsupportedCompilationError
from sqlalchemy.orm import load_only

from app.extensions import db
from app.models.bacdive import BacdiveRecord, FULLTEXT_COLUMN_NAMES, FULLTEXT_INDEX_NAME


MAX_QUERY_LENGTH = 100
_FALLBACK_RETRY_SECONDS = 60
_INDEX_UNAVAILABLE_ERRORS = {1191, 1214, 1289}


def validate_search_terms(args):
    values = []
    for key, label in (("q", "关键词"), ("genus", "属名")):
        value = (args.get(key) or "").strip()
        if len(value) > MAX_QUERY_LENGTH:
            raise ValueError(f"{label}最多支持 {MAX_QUERY_LENGTH} 个字符，请缩短后重试。")
        values.append(value)
    return tuple(values)


def sanitize_fulltext_query(value):
    return " ".join(re.sub(r"[^\w\u4e00-\u9fff]+", " ", value).split())


def _columns():
    return tuple(getattr(BacdiveRecord, name) for name in FULLTEXT_COLUMN_NAMES)


def fulltext_query(query, query_text):
    sanitized = sanitize_fulltext_query(query_text)
    if not sanitized:
        return None
    return query.filter(match(*_columns(), against=sanitized, in_boolean_mode=True))


def _prefix_queries(query, query_text):
    if query_text.isascii() and query_text.isdecimal():
        identifier_text = query_text.lstrip("0") or "0"
        if len(identifier_text) <= 19:
            identifier = int(identifier_text)
            if identifier <= 2**63 - 1:
                return [query.filter(BacdiveRecord.bacdive_id == identifier)]
    if re.search(r"[\u4e00-\u9fff]", query_text) or any(ch in query_text for ch in ("%", "_", "\\")):
        return []
    words = query_text.split()
    if not words:
        return []
    columns = [BacdiveRecord.species_name, BacdiveRecord.full_scientific_name]
    if len(words) == 1:
        columns.append(BacdiveRecord.genus_name)
    phrase = " ".join(words)
    return [query.filter(column.like(f"{phrase}%")) for column in columns]


def _like_query(query, query_text):
    escaped = query_text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return query.filter(or_(*(column.like(f"%{escaped}%", escape="\\") for column in _columns())))


def search_candidates(query, query_text):
    """Compatibility helper for callers that inspect the individual queries."""
    candidates = _prefix_queries(query, query_text)
    final_query = fulltext_query(query, query_text)
    if final_query is not None:
        candidates.append(final_query)
    return candidates or [query.filter(db.false())]


def _state():
    states = current_app.extensions.setdefault("knowledge_search", {})
    return states.setdefault(db.engine, {"disabled_until": 0.0, "warnings": {}})


def _warn_fallback(state, reason):
    now = time.monotonic()
    previous = state["warnings"].get(reason)
    if previous is None or now - previous >= _FALLBACK_RETRY_SECONDS:
        state["warnings"][reason] = now
        current_app.logger.warning(
            "知识库全文检索不可用，已降级为 LIKE 查询（%s）；MySQL 请运行 create_bacdive_tables.py 检查索引。",
            reason,
        )


def paginate_search(query, query_text, page, per_page, list_columns=None):
    """Keep prefix fast paths; execute MATCH only on MySQL and retry safe LIKE on known FTS failures."""
    query_text = validate_search_terms({"q": query_text})[0]

    def paginate(candidate):
        if list_columns:
            candidate = candidate.options(load_only(*list_columns))
        return candidate.order_by(BacdiveRecord.bacdive_id.asc()).paginate(
            page=page, per_page=per_page, error_out=False
        )

    if not query_text:
        return paginate(query)
    for candidate in _prefix_queries(query, query_text):
        result = paginate(candidate)
        if result.total:
            return result

    state = _state()
    dialect = db.engine.dialect.name
    if dialect != "mysql":
        _warn_fallback(state, f"数据库方言 {dialect} 不支持 MySQL MATCH")
    elif time.monotonic() >= state["disabled_until"]:
        candidate = fulltext_query(query, query_text)
        if candidate is not None:
            try:
                return paginate(candidate)
            except (DBAPIError, UnsupportedCompilationError) as exc:
                code = exc.orig.args[0] if isinstance(exc, DBAPIError) and exc.orig.args else None
                if isinstance(exc, DBAPIError) and code not in _INDEX_UNAVAILABLE_ERRORS | {191}:
                    raise
                query.session.rollback()
                if code in _INDEX_UNAVAILABLE_ERRORS or isinstance(exc, UnsupportedCompilationError):
                    state["disabled_until"] = time.monotonic() + _FALLBACK_RETRY_SECONDS
                _warn_fallback(state, f"全文检索错误 {code}" if code is not None else "全文表达式不受支持")
    return paginate(_like_query(query, query_text))


def ensure_fulltext_index(connection):
    """Create or repair the named index in the explicitly selected MySQL database; no request-time DDL."""
    if connection.dialect.name != "mysql":
        return False
    current = next((index for index in inspect(connection).get_indexes("bacdive_record")
                    if index["name"] == FULLTEXT_INDEX_NAME), None)
    if current:
        options = current.get("dialect_options") or {}
        columns = current.get("column_names") or []
        if (len(columns) == len(FULLTEXT_COLUMN_NAMES)
                and set(columns) == set(FULLTEXT_COLUMN_NAMES)
                and (options.get("mysql_prefix") or "").upper() == "FULLTEXT"
                and (options.get("mysql_with_parser") or "").lower() == "ngram"):
            return False
    columns_sql = ", ".join(f"`{name}`" for name in FULLTEXT_COLUMN_NAMES)
    if current:
        # MySQL can optimize a combined DROP/ADD of the same columns and keep the old parser.
        connection.execute(text(f"ALTER TABLE `bacdive_record` DROP INDEX `{FULLTEXT_INDEX_NAME}`"))
    connection.execute(text(
        f"ALTER TABLE `bacdive_record` ADD FULLTEXT INDEX `{FULLTEXT_INDEX_NAME}` "
        f"({columns_sql}) WITH PARSER ngram"
    ))
    return True
