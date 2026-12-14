# -*- coding: utf-8 -*-
"""测试用例：功能4 知识库（vendor 本地页面 + 检索/详情）。"""
import os

import pytest

VENDOR_ONLY = pytest.mark.skipif(
    os.environ.get("HWISHAI_APP_ROLE") == "client",
    reason="vendor 知识库页面用例在 vendor 模式运行",
)


class TestShowcasePages:
    pytestmark = VENDOR_ONLY
    def test_index_page(self, super_client):
        resp = super_client.get("/strain_showcase/")
        assert resp.status_code == 200
        assert "菌种知识库" in resp.get_data(as_text=True)

    def test_search_renders_results(self, super_client):
        resp = super_client.get("/strain_showcase/",
                                  query_string={"q": "Bacillus"})
        assert resp.status_code == 200
        assert "Bacillus" in resp.get_data(as_text=True)

    def test_search_by_number(self, app, super_client):
        """按 BacDive 编号检索。"""
        from app.models import BacdiveRecord
        with app.app_context():
            record = BacdiveRecord.query.order_by(BacdiveRecord.bacdive_id).first()
            if not record:
                pytest.skip("知识库为空")
            bacdive_id = record.bacdive_id
        resp = super_client.get("/strain_showcase/", query_string={"q": str(bacdive_id)})
        assert resp.status_code == 200

    def test_detail_page(self, app, super_client):
        from app.models import BacdiveRecord
        with app.app_context():
            record = BacdiveRecord.query.order_by(BacdiveRecord.bacdive_id).first()
            if not record:
                pytest.skip("知识库为空")
            record_id = record.id
        resp = super_client.get(f"/strain_showcase/{record_id}")
        assert resp.status_code == 200
        assert "分类信息" in resp.get_data(as_text=True)

    def test_detail_missing_404(self, super_client):
        assert super_client.get("/strain_showcase/999999999").status_code == 404


@VENDOR_ONLY
def test_page_and_api_share_filters_and_detail_fields(app, super_client, search_records):
    from app.extensions import db
    from app.models import BacdiveRecord
    from conftest import VENDOR_TOKEN

    with app.app_context():
        row = db.session.get(BacdiveRecord, search_records[0])
        row.domain_name = "QA-domain"
        row.type_strain = "yes"
        row.family_name = "QA-family"
        row.strain_history = '{"note": "QA-history"}'
        row.literature_info = {"source": "QA-reference"}
        row.isolation_info = {}
        db.session.commit()

    headers = {"Authorization": f"Bearer {VENDOR_TOKEN}"}
    query = {"q": "QA", "domain": "QA-domain", "type_strain": "YES"}
    page = super_client.get("/strain_showcase/", query_string=query)
    api = super_client.get("/api/v1/knowledge/search", query_string=query, headers=headers)
    assert page.status_code == api.status_code == 200
    html = page.get_data(as_text=True)
    assert "QA species_1234" in html and "QA speciesX1234" not in html
    assert [row["record_id"] for row in api.json["records"]] == [search_records[0]]
    assert api.json["total"] == 1 and api.json["local_total"] == 0

    page = super_client.get(f"/strain_showcase/{search_records[0]}")
    api = super_client.get(f"/api/v1/knowledge/{search_records[0]}", headers=headers)
    assert page.status_code == api.status_code == 200
    html = page.get_data(as_text=True)
    record = api.json["record"]
    assert dict(record["taxonomy"])["科"] == "QA-family"
    assert record["strain_history"] == {"note": "QA-history"}
    assert dict(record["data_sections"])["文献"] == {"source": "QA-reference"}
    assert dict(record["data_sections"])["分离与环境信息"] is None
    assert all(value in html for value in ("QA-family", "QA-history", "QA-reference"))


@VENDOR_ONLY
@pytest.mark.parametrize("query,kind", [({"environment_only": "1", "private_kind": "batch"}, "batch"),
                                         ({"q": "HSM998877"}, "all")])
def test_catalog_distinguishes_batch_and_private_pagination(app, super_client, query, kind):
    from app.extensions import db
    from app.models import CultureBatch
    from conftest import VENDOR_TOKEN

    with app.app_context():
        rows = [CultureBatch(
            import_key=f"qa-pagination-{i}", collection="QA", source_code=f"HSM998877{i}",
            name=f"QA-entry-{i}", scientific_name="QA", identity_status="unresolved",
            source_file="qa", source_sha256="0" * 64, source_rows=[], review_notes=[],
        ) for i in range(2)]
        db.session.add_all(rows)
        db.session.commit()
        ids = [row.id for row in rows]
    try:
        params = {**query, "per_page": "1"}
        page = super_client.get("/strain_showcase/", query_string=params)
        assert page.status_code == 200
        assert all(f"QA-entry-{i}" in page.get_data(as_text=True) for i in range(2))
        response = super_client.get("/api/v1/knowledge/search", query_string={**params, "page": "2"},
                                    headers={"Authorization": f"Bearer {VENDOR_TOKEN}"})
        assert response.status_code == 200
        payload = response.get_json()
        assert payload["private_kind"] == kind
        assert payload["total"] == payload["pages"] == payload["page"] == 2
        assert payload["per_page"] == 1 and payload["local_total"] == 0
        assert payload["records"] == []
        assert [row["id"] for row in payload["local_records"]] == [ids[1]]
    finally:
        with app.app_context():
            CultureBatch.query.filter(CultureBatch.id.in_(ids)).delete(synchronize_session=False)
            db.session.commit()


class TestSearchLimits:
    @pytest.mark.parametrize("query", ("x" * 101, "x" * 150, "芽" * 101))
    @pytest.mark.parametrize("private", (False, True))
    def test_page_rejects_long_keyword(self, super_client, query, private):
        response = super_client.get("/strain_showcase/", query_string={
            "q": query, "environment_only": "1" if private else "",
        })
        assert response.status_code == 400
        html = response.get_data(as_text=True)
        assert "关键词最多支持 100 个字符" in html
        assert "检索条件有误" in html
        assert "知识库服务暂时不可用" not in html

    def test_page_rejects_long_genus(self, super_client):
        response = super_client.get("/strain_showcase/", query_string={"genus": "g" * 101})
        assert response.status_code == 400
        assert "属名最多支持 100 个字符" in response.get_data(as_text=True)

    @pytest.mark.client
    def test_client_invalid_input_never_calls_upstream(self, app, super_client, monkeypatch):
        if app.config["APP_ROLE"] != "client":
            pytest.skip("client page proxy only")
        from app.routes import strain_showcase

        def unexpected_upstream(*args, **kwargs):
            pytest.fail("invalid keyword was forwarded upstream")

        monkeypatch.setattr(strain_showcase, "_knowledge_api", unexpected_upstream)
        assert super_client.get("/strain_showcase/", query_string={"q": "x" * 101}).status_code == 400

    @pytest.mark.client
    def test_client_api_validates_before_forwarding(self, app, client, temp_operator, monkeypatch):
        if app.config["APP_ROLE"] != "client":
            pytest.skip("client API proxy only")
        from flask import jsonify
        from app.extensions import db
        from app.models.user import User
        from app.routes import remote_api

        with app.app_context():
            user = db.session.get(User, temp_operator.id)
            user.set_api_token("qa-search-client-token")
            db.session.commit()
        forwarded = []

        def forward(path, **kwargs):
            forwarded.append(path)
            return jsonify(success=True, total=0, records=[])

        monkeypatch.setattr(remote_api, "_forward_request", forward)
        headers = {"Authorization": "Bearer qa-search-client-token"}
        for path in ("/api/v1/knowledge/search", "/api/v1/knowledge/private/search"):
            response = client.get(path, query_string={"q": "x" * 101}, headers=headers)
            assert response.status_code == 400
            assert response.get_json()["success"] is False
        assert forwarded == []
        assert client.get("/api/v1/knowledge/search", query_string={"q": "x" * 100}, headers=headers).status_code == 200
        assert forwarded == ["/api/v1/knowledge/search"]


class TestSearchFallback:
    pytestmark = VENDOR_ONLY

    @pytest.mark.parametrize("query, expected", (("species_1234", 90001), ("%", 90003),
                                                ("\\", 90003), ("芽孢测试甲", 90001)))
    def test_sqlite_fallback_is_literal_and_returns_results(self, app, search_records, query, expected):
        from app.models import BacdiveRecord
        from app.services.knowledge_search import paginate_search

        with app.app_context():
            result = paginate_search(BacdiveRecord.query, query, 1, 24)
            assert [row.bacdive_id for row in result.items] == [expected]

    def test_page_long_valid_boundary_and_empty_keyword(self, super_client):
        for query in ("x" * 100, "9" * 100, "²", "١٢٣", "１２３", "0" * 100, "", "   "):
            assert super_client.get("/strain_showcase/", query_string={"q": query}).status_code == 200
        html = super_client.get("/strain_showcase/").get_data(as_text=True)
        assert 'maxlength="100"' in html

    def test_missing_index_execution_falls_back_and_caches_failure(
        self, app, search_records, monkeypatch, caplog
    ):
        from sqlalchemy import text
        from sqlalchemy.exc import OperationalError
        from flask_sqlalchemy.query import Query
        from app.models import BacdiveRecord
        from app.services import knowledge_search

        attempts = []
        original_paginate = Query.paginate

        def simulate_missing_index(query, *args, **kwargs):
            if "simulate_fts" in str(query.statement):
                attempts.append(True)
                raise OperationalError("MATCH", {}, RuntimeError(1191, "missing fulltext index"))
            return original_paginate(query, *args, **kwargs)

        with app.app_context():
            app.extensions.pop("knowledge_search", None)
            monkeypatch.setattr(knowledge_search.db.engine.dialect, "name", "mysql")
            monkeypatch.setattr(knowledge_search, "fulltext_query", lambda query, q: query.filter(text("1=1 /* simulate_fts */")))
            monkeypatch.setattr(Query, "paginate", simulate_missing_index)
            for _ in range(2):
                result = knowledge_search.paginate_search(BacdiveRecord.query, "species_1234", 1, 24)
                assert [row.bacdive_id for row in result.items] == [90001]
            assert len(attempts) == 1
            assert "已降级为 LIKE 查询" in caplog.text
            app.extensions.pop("knowledge_search", None)

    def test_unrelated_database_errors_are_not_hidden(self, app, monkeypatch):
        from sqlalchemy import text
        from sqlalchemy.exc import OperationalError
        from flask_sqlalchemy.query import Query
        from app.models import BacdiveRecord
        from app.services import knowledge_search

        def lost_connection(*args, **kwargs):
            raise OperationalError("SELECT", {}, RuntimeError(2006, "connection lost"))

        with app.app_context():
            app.extensions.pop("knowledge_search", None)
            monkeypatch.setattr(knowledge_search.db.engine.dialect, "name", "mysql")
            monkeypatch.setattr(knowledge_search, "fulltext_query", lambda query, q: query.filter(text("1=1")))
            monkeypatch.setattr(Query, "paginate", lost_connection)
            with pytest.raises(OperationalError):
                knowledge_search.paginate_search(BacdiveRecord.query, "species_1234", 1, 24)
            app.extensions.pop("knowledge_search", None)


class TestFulltextInitialization:
    @pytest.mark.parametrize("definition", (None, "wrong_columns", "wrong_parser", "correct"))
    def test_index_validation_and_repair(self, monkeypatch, definition):
        from types import SimpleNamespace
        from app.services import knowledge_search

        index = {"name": knowledge_search.FULLTEXT_INDEX_NAME,
                 "column_names": list(reversed(knowledge_search.FULLTEXT_COLUMN_NAMES)),
                 "dialect_options": {"mysql_prefix": "FULLTEXT", "mysql_with_parser": "ngram"}}
        if definition == "wrong_columns":
            index["column_names"] = ["species_name"]
        if definition == "wrong_parser":
            index["dialect_options"]["mysql_with_parser"] = None
        indexes = [] if definition is None else [index]
        monkeypatch.setattr(knowledge_search, "inspect", lambda conn: SimpleNamespace(get_indexes=lambda name: indexes))
        executed = []
        connection = SimpleNamespace(dialect=SimpleNamespace(name="mysql"), execute=lambda sql: executed.append(str(sql)))
        assert knowledge_search.ensure_fulltext_index(connection) is (definition != "correct")
        if executed:
            assert "ADD FULLTEXT INDEX `ft_bacdive_search`" in executed[-1]
            assert "WITH PARSER ngram" in executed[-1]
            assert any("DROP INDEX" in statement for statement in executed) is (definition is not None)
            assert len(executed) == (1 if definition is None else 2)
        else:
            assert definition == "correct"
