# -*- coding: utf-8 -*-
"""测试用例：登录 / 登出 / 会话拦截 / 改密 / 锁定 / 首页访问。"""
from datetime import datetime, timedelta

import pytest

from conftest import login


class TestSessionGate:
    """未登录时的全局拦截。"""

    def test_anon_page_redirects_to_login(self, client):
        resp = client.get("/ai_detection")
        assert resp.status_code == 302
        assert "/login" in resp.headers["Location"]

    def test_anon_business_api_returns_401(self, client):
        resp = client.get("/api/check_sample_code", query_string={"sample_code": "X"})
        assert resp.status_code == 401
        assert resp.get_json()["success"] is False

    def test_anon_api_v1_returns_401(self, client):
        resp = client.get("/api/v1/knowledge/search")
        assert resp.status_code == 401

    def test_login_page_ok(self, client):
        resp = client.get("/login")
        assert resp.status_code == 200
        assert "login-card" in resp.get_data(as_text=True)

    def test_next_redirect_works(self, client, temp_operator):
        client.get("/logout")
        resp = client.get("/login", query_string={"next": "/strain_db/"})
        assert resp.status_code == 200
        # 表单 action 会携带 next 参数（真实浏览器流程）
        resp = client.post(
            "/login?next=/strain_db/",
            data={"username": temp_operator.username, "password": "TestPass123"},
        )
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("/strain_db/")

    def test_open_redirect_blocked(self, client, temp_operator):
        client.get("/logout")
        resp = client.get("/login", query_string={"next": "//evil.com"})
        assert resp.status_code == 200
        resp = client.post(
            "/login", data={"username": temp_operator.username, "password": "TestPass123"}
        )
        assert resp.status_code == 302
        assert resp.headers["Location"].startswith("/")
        assert "evil.com" not in resp.headers["Location"]


class TestLoginLogout:
    def test_wrong_password_shows_error(self, client, temp_user):
        user = temp_user("test_wrong_pwd")
        resp = client.post("/login", data={"username": user.username, "password": "BadPass999"})
        assert resp.status_code == 200
        assert "用户名或密码错误" in resp.get_data(as_text=True)

    def test_unknown_user_shows_error(self, client):
        resp = client.post("/login", data={"username": "no_such_user_x", "password": "x" * 9})
        assert resp.status_code == 200
        assert "用户名或密码错误" in resp.get_data(as_text=True)

    def test_login_success_and_page_access(self, client, temp_operator):
        resp = login(client, temp_operator.username, "TestPass123")
        assert resp.status_code == 302
        assert client.get("/ai_detection").status_code == 200

    def test_logout_clears_session(self, client, temp_operator):
        login(client, temp_operator.username, "TestPass123")
        assert client.get("/ai_detection").status_code == 200
        resp = client.get("/logout")
        assert resp.status_code == 302
        assert client.get("/ai_detection").status_code == 302

    def test_lockout_after_five_failures(self, client, temp_user):
        user = temp_user("test_lockout")
        for _ in range(5):
            resp = client.post(
                "/login", data={"username": user.username, "password": "WrongPass999"}
            )
            assert resp.status_code == 200
        # 第 6 次即使密码正确也应被锁定
        resp = client.post("/login", data={"username": user.username, "password": "TestPass123"})
        assert resp.status_code == 200
        assert "用户名或密码错误" in resp.get_data(as_text=True)
        assert "账号已临时锁定" not in resp.get_data(as_text=True)

    def test_disabled_user_cannot_login(self, client, temp_user):
        user = temp_user("test_disabled", is_active=False)
        resp = client.post("/login", data={"username": user.username, "password": "TestPass123"})
        assert resp.status_code == 200
        # 统一文案，不暴露账号状态（防枚举）
        assert "用户名或密码错误" in resp.get_data(as_text=True)

    def test_entering_lockout_is_audited_once_without_extending_or_weakening_lock(self, app, client, temp_user):
        from app.extensions import db
        from app.models.user import AuditLog, User

        user = temp_user("lock_event_regression")
        for _ in range(5):
            assert client.post("/login", data={"username": user.username, "password": "WrongPass999"}).status_code == 200
        with app.app_context():
            locked_until = db.session.get(User, user.id).locked_until
            assert locked_until is not None
            rows = AuditLog.query.filter_by(username=user.username, action="account_locked").all()
            assert len(rows) == 1 and "账号进入临时锁定" in rows[0].detail
            assert rows[0].ip == "127.0.0.1"
            assert "WrongPass999" not in rows[0].detail
        for password in ("WrongPass999", "TestPass123"):
            response = client.post("/login", data={"username": user.username, "password": password})
            assert response.status_code == 200 and "用户名或密码错误" in response.get_data(as_text=True)
        with app.app_context():
            assert db.session.get(User, user.id).locked_until == locked_until
            assert AuditLog.query.filter_by(username=user.username, action="account_locked").count() == 1


class TestLoginHashPaths:
    @pytest.mark.parametrize("state,password", (
        ("unknown", "invalid-account-placeholder"),
        ("active", "WrongPass999"),
        ("disabled", "WrongPass999"),
        ("disabled", "TestPass123"),
        ("locked", "WrongPass999"),
        ("locked", "TestPass123"),
    ))
    def test_each_rejected_account_state_checks_one_password_hash(
            self, app, client, temp_user, monkeypatch, state, password):
        from app.extensions import db
        from app.models import user as user_module
        from app.routes import auth as auth_module

        locked_until = datetime.now() + timedelta(minutes=10) if state == "locked" else None
        user = temp_user("hash_path_reference", is_active=state != "disabled",
                         locked_until=locked_until, login_failed_count=2)
        with app.app_context():
            user_hash = db.session.get(user_module.User, user.id).password_hash
        dummy_hash = auth_module._DUMMY_PASSWORD_HASH
        assert dummy_hash.split("$", 1)[0] == user_hash.split("$", 1)[0]
        calls = []
        real_dummy_check = auth_module.check_password_hash
        real_user_check = user_module.check_password_hash

        def check_dummy(encoded, supplied):
            calls.append(("dummy", encoded, supplied))
            return real_dummy_check(encoded, supplied)

        def check_user(encoded, supplied):
            calls.append(("user", encoded, supplied))
            return real_user_check(encoded, supplied)

        def forbidden_generation(*args, **kwargs):
            raise AssertionError("login must not generate a password hash per request")

        monkeypatch.setattr(auth_module, "check_password_hash", check_dummy)
        monkeypatch.setattr(user_module, "check_password_hash", check_user)
        monkeypatch.setattr(auth_module, "generate_password_hash", forbidden_generation)
        response = client.post("/login", data={
            "username": "no_such_hash_path_user" if state == "unknown" else user.username,
            "password": password,
        })
        assert response.status_code == 200
        assert "用户名或密码错误" in response.get_data(as_text=True)
        assert "账号已临时锁定" not in response.get_data(as_text=True)
        expected_call = ("dummy", dummy_hash, password) if state == "unknown" else (
            "user", user_hash, password
        )
        assert calls == [expected_call]
        with client.session_transaction() as session:
            assert "_user_id" not in session
        if state == "locked":
            with app.app_context():
                current = db.session.get(user_module.User, user.id)
                assert current.locked_until == locked_until
                assert current.login_failed_count == 2

    def test_unknown_account_reuses_the_initialized_dummy_hash(self, client, monkeypatch):
        from app.routes import auth as auth_module

        hashes = []
        real_check = auth_module.check_password_hash

        def check(encoded, supplied):
            hashes.append(encoded)
            return real_check(encoded, supplied)

        monkeypatch.setattr(auth_module, "check_password_hash", check)
        for password in ("FirstWrong123", "SecondWrong456"):
            response = client.post("/login", data={"username": "no_such_reuse_user", "password": password})
            assert response.status_code == 200
        assert hashes == [auth_module._DUMMY_PASSWORD_HASH] * 2


class TestPasswordPolicy:
    @pytest.mark.parametrize("password,username,reason", (
        ("short", "alice", "至少 8 位"),
        ("12345678", "alice", "常见"),
        ("PASSWORD2026!", "alice", "常见"),
        ("p@ssw0rd123", "alice", "常见"),
        ("aaaaaaaa", "alice", "重复"),
        ("１１１１１１１１", "alice", "重复"),
        ("Alice2026!", "alice", "用户名"),
        ("researcher", "Researcher", "用户名"),
    ))
    def test_obviously_weak_new_passwords_are_rejected(self, password, username, reason):
        from app.services.password_policy import password_validation_error

        assert reason in password_validation_error(password, username)

    @pytest.mark.parametrize("password", ("TestPass123", "correct horse battery staple", "zvkrpxnm"))
    def test_password_phrases_do_not_require_arbitrary_character_classes(self, password):
        from app.services.password_policy import password_validation_error

        assert password_validation_error(password, "alice") is None

    def test_existing_weak_password_can_still_login(self, client, temp_user):
        user = temp_user("legacy_weak_password", password="password123")
        assert login(client, user.username, "password123").status_code == 302

    def test_change_password_rejects_weak_value_without_mutating_credentials(self, app, client, temp_user):
        from app.extensions import db
        from app.models.user import User

        user = temp_user("weak_change_regression", must_change_password=True)
        login(client, user.username, "TestPass123")
        response = client.post("/change_password", data={
            "old_password": "TestPass123", "new_password": "password123", "confirm_password": "password123",
        })
        assert response.status_code == 200
        assert "密码过于常见" in response.get_data(as_text=True)
        with app.app_context():
            current = db.session.get(User, user.id)
            assert current.check_password("TestPass123")
            assert current.must_change_password is True


class TestChangePassword:
    def test_must_change_flow(self, client, temp_user):
        user = temp_user("test_must_change", must_change_password=True)
        resp = login(client, user.username, "TestPass123")
        assert resp.status_code == 302
        assert "/change_password" in resp.headers["Location"]

        resp = client.get("/change_password")
        assert resp.status_code == 200

        resp = client.post(
            "/change_password",
            data={
                "old_password": "TestPass123",
                "new_password": "NewPass12345",
                "confirm_password": "NewPass12345",
            },
        )
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("/")

        # 新密码可登录，旧密码失效
        client.get("/logout")
        resp = client.post("/login", data={"username": user.username, "password": "TestPass123"})
        assert resp.status_code == 200
        resp = client.post("/login", data={"username": user.username, "password": "NewPass12345"})
        assert resp.status_code == 302

    def test_change_password_validation(self, client, temp_user):
        user = temp_user("test_pwd_val")
        login(client, user.username, "TestPass123")

        # 旧密码错误
        resp = client.post(
            "/change_password",
            data={"old_password": "WrongOld1", "new_password": "NewPass12345",
                  "confirm_password": "NewPass12345"},
        )
        assert "当前密码不正确" in resp.get_data(as_text=True)

        # 新密码过短
        resp = client.post(
            "/change_password",
            data={"old_password": "TestPass123", "new_password": "short",
                  "confirm_password": "short"},
        )
        assert "至少 8 位" in resp.get_data(as_text=True)

        # 两次不一致
        resp = client.post(
            "/change_password",
            data={"old_password": "TestPass123", "new_password": "NewPass12345",
                  "confirm_password": "NewPass54321"},
        )
        assert "不一致" in resp.get_data(as_text=True)


@pytest.fixture
def home_logs(app):
    from app.extensions import db
    from app.models.user import AuditLog

    created = []

    def add(username, action, detail, created_at=None):
        with app.app_context():
            row = AuditLog(username=username, action=action, detail=detail,
                           created_at=created_at or datetime.now())
            db.session.add(row)
            db.session.commit()
            created.append(row.id)

    yield add
    with app.app_context():
        AuditLog.query.filter(AuditLog.id.in_(created)).delete(synchronize_session=False)
        db.session.commit()


class TestHomeWorkspace:
    def test_home_intro_and_shell_keep_accessibility_controls(self, super_client):
        from html.parser import HTMLParser

        class Elements(HTMLParser):
            def __init__(self):
                super().__init__()
                self.nodes = []

            def handle_starttag(self, tag, attrs):
                self.nodes.append((tag, dict(attrs)))

        elements = Elements()
        elements.feed(super_client.get("/").get_data(as_text=True))
        panels = [attrs for _, attrs in elements.nodes if "data-home-slide-panel" in attrs]
        assert len(panels) == 3
        assert panels[0]["aria-hidden"] == "false"
        assert "hidden" not in panels[0]
        for panel in panels[1:]:
            assert panel["aria-hidden"] == "true"
            assert "hidden" in panel and "inert" in panel
        controls = {attrs["id"]: attrs for _, attrs in elements.nodes if "id" in attrs}
        assert controls["main-content"]["tabindex"] == "-1"
        assert controls["svc-status"]["aria-atomic"] == "true"
        assert any(attrs.get("tabindex") == "-1" for _, attrs in elements.nodes
                   if "data-nav-backdrop" in attrs)
        assert any(tag == "button" and attrs.get("type") == "button"
                   for tag, attrs in elements.nodes if "data-home-play" in attrs)

    def test_home_ui_libraries_are_local_and_load_before_page_controls(
        self, app, super_client, monkeypatch
    ):
        import hashlib
        import json
        from pathlib import Path

        html = super_client.get("/").get_data(as_text=True)
        asset_paths = (
            "/static/vendor/motion/motion-14.12.0.js",
            "/static/js/ui_motion.js",
            "/static/js/home.js",
        )
        assert html.index(asset_paths[0]) < html.index(asset_paths[1]) < html.index(asset_paths[2])
        static_root = Path(__file__).resolve().parents[1] / "app" / "static"
        monkeypatch.setattr(app, "static_folder", str(static_root))
        for path in asset_paths:
            assert super_client.get(path).status_code == 200
        manifest = json.loads((static_root / "vendor/motion/manifest.json").read_text(encoding="utf-8"))
        payload = super_client.get(asset_paths[0]).data
        assert hashlib.sha256(payload).hexdigest() == manifest["sha256"]
        icons = json.loads((static_root / "vendor/lucide/source.json").read_text(encoding="utf-8"))
        template = (static_root.parent / "templates/_icons.html").read_bytes()
        assert hashlib.sha256(template).hexdigest() == icons["template_sha256"]

    def test_anonymous_home_redirects_to_login(self, client):
        response = client.get("/")
        assert response.status_code == 302
        assert "/login" in response.headers["Location"]

    def test_home_only_links_to_authorized_modules(self, app, client, temp_operator, restore_permissions):
        from app.extensions import db
        from app.models.user import set_role_permissions

        with app.app_context():
            set_role_permissions("operator", ["strain_showcase"])
            db.session.commit()
        login(client, temp_operator.username, "TestPass123")
        response = client.get("/")
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert 'data-home-module="strain_showcase"' in html
        for permission in ("ai_detection", "strain_db", "analysis", "card_analysis"):
            assert f'data-home-module="{permission}"' not in html
        assert 'href="/ai_detection"' not in html

    def test_empty_home_has_no_inaccessible_action(self, app, client, temp_operator, restore_permissions):
        from app.extensions import db
        from app.models.user import set_role_permissions

        with app.app_context():
            set_role_permissions("operator", [])
            db.session.commit()
        login(client, temp_operator.username, "TestPass123")
        html = client.get("/").get_data(as_text=True)
        assert "当前账号尚未分配业务功能" in html
        assert "从下一次发现开始" in html
        assert 'data-home-module=' not in html
        assert 'href="/ai_detection"' not in html
        assert 'href="/strain_db/"' not in html

    def test_client_home_hides_vendor_module_and_activities(
        self, app, client, temp_operator, restore_permissions, monkeypatch, home_logs
    ):
        from app.extensions import db
        from app.models.user import set_role_permissions

        with app.app_context():
            set_role_permissions("operator", ["strain_showcase", "card_analysis"])
            db.session.commit()
        monkeypatch.setitem(app.config, "APP_ROLE", "client")
        home_logs(temp_operator.username, "card_analyze", "HOME_VENDOR_ONLY_ACTIVITY")
        login(client, temp_operator.username, "TestPass123")
        html = client.get("/").get_data(as_text=True)
        assert 'data-home-module="strain_showcase"' in html
        assert 'data-home-module="card_analysis"' not in html
        assert "HOME_VENDOR_ONLY_ACTIVITY" not in html

    def test_vendor_home_shows_authorized_sequence_analysis(
        self, app, client, temp_operator, restore_permissions, home_logs
    ):
        if "card_analysis.index" not in app.view_functions:
            pytest.skip("sequence analysis is only registered in vendor mode")
        from app.extensions import db
        from app.models.user import set_role_permissions

        with app.app_context():
            set_role_permissions("operator", ["card_analysis"])
            db.session.commit()
        home_logs(temp_operator.username, "card_analyze", "HOME_OWN_SEQUENCE_ANALYSIS")
        login(client, temp_operator.username, "TestPass123")
        html = client.get("/").get_data(as_text=True)
        assert 'data-home-module="card_analysis"' in html
        assert "HOME_OWN_SEQUENCE_ANALYSIS" in html

    def test_activity_is_current_user_only_and_permission_filtered(
        self, app, client, temp_operator, restore_permissions, home_logs
    ):
        from app.extensions import db
        from app.models.user import set_role_permissions

        with app.app_context():
            set_role_permissions("operator", ["strain_db"])
            db.session.commit()
        home_logs(temp_operator.username, "sample_edit", "HOME_OWN_ARCHIVE_EVENT")
        home_logs("another_account", "sample_edit", "HOME_OTHER_ACCOUNT_SECRET")
        home_logs(temp_operator.username, "detect_submit", "HOME_NO_DETECTION_ACCESS")
        home_logs(temp_operator.username, "account_create", "HOME_ADMIN_EVENT_NOT_BUSINESS")
        home_logs(temp_operator.username, "api_recognize", "HOME_MACHINE_CALL_NOT_WEB_EVENT")
        login(client, temp_operator.username, "TestPass123")
        html = client.get("/").get_data(as_text=True)
        assert "HOME_OWN_ARCHIVE_EVENT" in html
        for private_detail in ("HOME_OTHER_ACCOUNT_SECRET", "HOME_NO_DETECTION_ACCESS",
                               "HOME_ADMIN_EVENT_NOT_BUSINESS", "HOME_MACHINE_CALL_NOT_WEB_EVENT"):
            assert private_detail not in html

    def test_activity_shows_latest_five_and_escapes_details(
        self, app, client, temp_operator, restore_permissions, home_logs
    ):
        from app.extensions import db
        from app.models.user import set_role_permissions

        with app.app_context():
            set_role_permissions("operator", ["strain_db"])
            db.session.commit()
        base_time = datetime.now()
        for offset in range(6):
            detail = '<script>HOME_UNTRUSTED_DETAIL</script>' if offset == 5 else f"HOME_ORDER_{offset}"
            home_logs(temp_operator.username, "sample_edit", detail, base_time + timedelta(seconds=offset))
        login(client, temp_operator.username, "TestPass123")
        html = client.get("/").get_data(as_text=True)
        assert html.count('class="home-event home-activity"') == 5
        assert "HOME_ORDER_0" not in html
        assert html.index("HOME_ORDER_4") < html.index("HOME_ORDER_1")
        assert "&lt;script&gt;HOME_UNTRUSTED_DETAIL&lt;/script&gt;" in html
        assert "<script>HOME_UNTRUSTED_DETAIL</script>" not in html

    def test_activity_excludes_logs_before_current_account_creation(
        self, app, client, temp_operator, restore_permissions, home_logs
    ):
        from app.extensions import db
        from app.models.user import set_role_permissions

        with app.app_context():
            set_role_permissions("operator", ["strain_db"])
            db.session.commit()
        home_logs(temp_operator.username, "sample_edit", "HOME_PREVIOUS_ACCOUNT_SECRET",
                  temp_operator.created_at - timedelta(days=1))
        home_logs(temp_operator.username, "sample_edit", "HOME_CURRENT_ACCOUNT_EVENT")
        login(client, temp_operator.username, "TestPass123")
        html = client.get("/").get_data(as_text=True)
        assert "HOME_PREVIOUS_ACCOUNT_SECRET" not in html
        assert "HOME_CURRENT_ACCOUNT_EVENT" in html
