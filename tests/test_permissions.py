# -*- coding: utf-8 -*-
"""测试用例：功能权限（页面 403 / 菜单隐藏 / API 403 / 保存生效）。"""
import os

import pytest

from conftest import login

pytestmark = pytest.mark.skipif(
    os.environ.get("HWISHAI_APP_ROLE") == "client",
    reason="权限页面用例在 vendor 模式运行",
)


class TestAdminConsoleAccess:
    def test_superadmin_sees_console(self, super_client):
        for path in ("/admin/", "/admin/accounts", "/admin/permissions", "/admin/logs"):
            assert super_client.get(path).status_code == 200

    def test_operator_blocked_from_console(self, client, temp_operator):
        login(client, temp_operator.username, "TestPass123")
        assert client.get("/admin/").status_code == 403
        assert client.get("/admin/accounts").status_code == 403
        assert client.get("/admin/permissions").status_code == 403
        assert client.get("/admin/logs").status_code == 403

    def test_anon_console_redirects_to_login(self, client):
        resp = client.get("/admin/")
        assert resp.status_code == 302
        assert "/login" in resp.headers["Location"]


class TestPermissionEnforcement:
    def test_revoke_function_permission(self, app, client, super_client, temp_operator,
                                        restore_permissions):
        """操作员只保留菌种数据库：其它页面/接口全部 403，菜单同步隐藏。"""
        from app.extensions import db
        from app.models.user import set_role_permissions

        with app.app_context():
            set_role_permissions("operator", ["strain_db"])
            db.session.commit()

        login(client, temp_operator.username, "TestPass123")

        assert client.get("/strain_db/").status_code == 200
        assert client.get("/ai_detection").status_code == 403
        assert client.get("/strain_showcase/").status_code == 403
        assert client.get("/analysis/").status_code == 403

        html = client.get("/strain_db/").get_data(as_text=True)
        assert 'href="/ai_detection"' not in html
        assert 'href="/strain_db"' in html

        resp = client.post("/api/orb_detect", data={"image": "bad"})
        assert resp.status_code == 403
        assert resp.get_json()["message"] == "无权限访问该功能"

    def test_permissions_save_takes_effect(self, app, client, super_client, temp_operator,
                                           restore_permissions):
        from app.extensions import db
        from app.models.user import ROLE_OPERATOR, RolePermission

        resp = super_client.post(
            "/admin/permissions/save",
            data={"perm_operator": ["strain_showcase"], "perm_admin": []},
        )
        assert resp.status_code == 200
        assert resp.get_json()["success"] is True

        with app.app_context():
            granted = {r.permission for r in RolePermission.query.filter_by(role=ROLE_OPERATOR)}
        assert granted == {"strain_showcase"}

        login(client, temp_operator.username, "TestPass123")
        assert client.get("/strain_showcase/").status_code == 200
        assert client.get("/strain_db/").status_code == 403


class TestAdminRoleHierarchy:
    def test_admin_cannot_create_admin(self, client, temp_admin):
        login(client, temp_admin.username, "TestPass123")
        resp = client.post(
            "/admin/accounts/create",
            data={"username": "tmp_admin_x", "display_name": "x",
                  "role": "admin", "password": "TestPass123"},
        )
        assert resp.status_code == 403

    def test_admin_cannot_see_or_touch_superadmin(self, client, temp_admin, test_super_user):
        login(client, temp_admin.username, "TestPass123")
        html = client.get("/admin/accounts").get_data(as_text=True)
        assert test_super_user["username"] not in html
        assert "hwishai" not in html

        resp = client.post(f"/admin/accounts/{test_super_user['id']}/update",
                           data={"display_name": "hack", "role": "operator"})
        assert resp.status_code == 403

    def test_admin_can_manage_operator(self, client, temp_admin, temp_operator):
        login(client, temp_admin.username, "TestPass123")
        resp = client.post(
            f"/admin/accounts/{temp_operator.id}/reset_password",
            data={"password": "NewPass12345", "force_change": "1"},
        )
        assert resp.status_code == 200
        assert resp.get_json()["success"] is True


class TestRequestPermissionCache:
    def test_pages_read_permissions_once_and_api_probes_schema_once(self, app, client,
                                                                  temp_operator):
        from sqlalchemy import event
        from app.extensions import db
        from conftest import VENDOR_TOKEN

        login(client, temp_operator.username, "TestPass123")
        with app.app_context():
            engine = db.engine
        statements = []

        def capture(connection, cursor, statement, parameters, context, many):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", capture)
        try:
            for path in ("/", "/strain_showcase/"):
                statements.clear()
                assert client.get(path).status_code == 200
                assert sum("FROM sys_role_permission" in sql for sql in statements) == 1
                if path == "/strain_showcase/":
                    assert sum('table_info("knowledge_culture_batch")' in sql
                               for sql in statements) == 1
            statements.clear()
            response = app.test_client().get("/api/v1/knowledge/search", headers={
                "Authorization": f"Bearer {VENDOR_TOKEN}",
            })
            assert response.status_code == 200
            assert sum('table_info("knowledge_culture_batch")' in sql
                       for sql in statements) == 1
        finally:
            event.remove(engine, "before_cursor_execute", capture)

    def test_cached_sets_and_apps_are_isolated(self, app, restore_permissions):
        from flask import Flask
        from app.extensions import db
        from app.models.user import RolePermission, get_role_permissions, set_role_permissions

        with app.app_context():
            set_role_permissions("operator", ["strain_db"])
            set_role_permissions("admin", ["analysis"])
            db.session.commit()
        other = Flask("permission-cache-isolation")
        other.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        db.init_app(other)
        try:
            with other.app_context():
                RolePermission.__table__.create(db.engine)
                db.session.add(RolePermission(role="operator", permission="strain_showcase"))
                db.session.commit()
            with app.test_request_context("/"):
                permissions = get_role_permissions("operator")
                assert isinstance(permissions, set)
                permissions.clear()
                assert get_role_permissions("operator") == {"strain_db"}
                assert get_role_permissions("admin") == {"analysis"}
                with other.app_context():
                    assert get_role_permissions("operator") == {"strain_showcase"}
                assert get_role_permissions("operator") == {"strain_db"}
        finally:
            with other.app_context():
                db.session.remove()
                db.engine.dispose()

    def test_set_permissions_invalidates_same_request_including_rollback(self, app,
                                                                     restore_permissions):
        from types import SimpleNamespace
        from app.extensions import db
        from app.models.user import get_role_permissions, set_role_permissions, user_has_permission

        with app.app_context():
            set_role_permissions("operator", ["strain_showcase"])
            db.session.commit()
        user = SimpleNamespace(role="operator", is_active=True)
        with app.test_request_context("/"):
            assert user_has_permission(user, "strain_showcase") is True
            set_role_permissions("operator", ["strain_db"])
            assert user_has_permission(user, "strain_showcase") is False
            assert get_role_permissions("operator") == {"strain_db"}
            db.session.rollback()
            assert user_has_permission(user, "strain_showcase") is True
            user.is_active = False
            assert user_has_permission(user, "strain_showcase") is False

    def test_revocation_takes_effect_on_next_request(self, app, client, temp_operator,
                                                   restore_permissions):
        from app.extensions import db
        from app.models.user import RolePermission, set_role_permissions

        with app.app_context():
            set_role_permissions("operator", ["strain_showcase"])
            db.session.commit()
        login(client, temp_operator.username, "TestPass123")
        assert client.get("/strain_showcase/").status_code == 200
        with app.app_context():
            RolePermission.query.filter_by(role="operator").delete()
            db.session.commit()
        assert client.get("/strain_showcase/").status_code == 403
        assert 'href="/strain_showcase/"' not in client.get("/").get_data(as_text=True)

    def test_permission_reads_outside_requests_are_not_cached(self, app, restore_permissions):
        from app.extensions import db
        from app.models.user import RolePermission, get_role_permissions, set_role_permissions

        with app.app_context():
            set_role_permissions("operator", ["strain_showcase"])
            db.session.commit()
            assert get_role_permissions("operator") == {"strain_showcase"}
            RolePermission.query.filter_by(role="operator").delete()
            db.session.commit()
            assert get_role_permissions("operator") == set()


class TestRequestKnowledgeSchemaCache:
    def test_schema_probe_is_request_local_and_app_isolated(self, app):
        from flask import Flask
        from app.extensions import db
        from app.models import CultureBatch
        from app.services.private_knowledge import tables_ready

        other = Flask("schema-cache-isolation")
        other.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        db.init_app(other)
        try:
            with app.test_request_context("/"):
                assert tables_ready() is True
                with other.app_context():
                    assert tables_ready() is False
                    CultureBatch.__table__.create(db.engine)
                    assert tables_ready() is False
                assert tables_ready() is True
            with other.test_request_context("/"):
                assert tables_ready() is True
            with other.app_context():
                assert tables_ready() is True
                CultureBatch.__table__.drop(db.engine)
                assert tables_ready() is False
        finally:
            with other.app_context():
                db.session.remove()
                db.engine.dispose()
