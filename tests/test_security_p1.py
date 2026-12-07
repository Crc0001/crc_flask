# -*- coding: utf-8 -*-
"""P1 安全加固回归测试（对应《首轮源代码调研报告》P1 批次）。

覆盖：CSRF、must_change_password 全局拦截、开放重定向反斜杠、锁定不续期与重置解锁、
登录失败限流、API 令牌仅 Bearer + 端点 scope、16S 长度上限、MALDI 参考谱管理员权限、
错误信息不泄露内部细节。
"""
import io

import pytest

from conftest import IS_VENDOR, VENDOR_TOKEN, login, multipart_image


class TestCsrf:
    @staticmethod
    def _logged_in_raw_client(app, user):
        raw = app.test_client()
        raw.get("/login")
        with raw.session_transaction() as session:
            token = session["_csrf_token"]
        response = raw.post("/login", data={
            "username": user.username, "password": "TestPass123", "csrf_token": token,
        })
        assert response.status_code == 302
        return raw, token

    @pytest.mark.parametrize("endpoint,path", (
        ("ai_detection.orb_detect", "/api/orb_detect"),
        ("ai_detection.save_detection_report", "/api/save_detection_report"),
    ))
    @pytest.mark.parametrize("token_kind", ("missing", "wrong", "other_session", "non_ascii"))
    def test_session_business_api_rejects_invalid_csrf_before_view(
            self, app, temp_operator, monkeypatch, endpoint, path, token_kind):
        raw, token = self._logged_in_raw_client(app, temp_operator)
        invoked = []
        monkeypatch.setitem(app.view_functions, endpoint, lambda: invoked.append(True) or {"success": True})
        headers = {}
        if token_kind == "wrong":
            headers["X-CSRF-Token"] = "incorrect-token"
        elif token_kind == "other_session":
            other = app.test_client()
            other.get("/login")
            with other.session_transaction() as session:
                headers["X-CSRF-Token"] = session["_csrf_token"]
            assert headers["X-CSRF-Token"] != token
        elif token_kind == "non_ascii":
            headers["X-CSRF-Token"] = "非ASCII令牌"
        response = raw.post(path, headers=headers)
        assert response.status_code == 400
        assert response.is_json and response.get_json()["success"] is False
        assert invoked == []

    def test_business_api_rejects_cross_site_even_with_valid_token(
            self, app, temp_operator, monkeypatch):
        raw, token = self._logged_in_raw_client(app, temp_operator)
        invoked = []
        monkeypatch.setitem(app.view_functions, "ai_detection.save_detection_report",
                            lambda: invoked.append(True) or {"success": True})
        response = raw.post("/api/save_detection_report", headers={
            "X-CSRF-Token": token, "Sec-Fetch-Site": "cross-site", "Origin": "https://untrusted.example",
        })
        assert response.status_code == 403
        assert response.is_json and response.get_json()["success"] is False
        assert invoked == []

    def test_https_frontend_http_upstream_accepts_valid_session_csrf(
            self, app, temp_operator, monkeypatch):
        raw, token = self._logged_in_raw_client(app, temp_operator)
        invoked = []
        monkeypatch.setitem(app.view_functions, "ai_detection.save_detection_report",
                            lambda: invoked.append(True) or {"success": True})
        # TLS terminates at the relay. No ProxyFix or forwarded-header trust is required.
        response = raw.post("/api/save_detection_report", base_url="http://localhost", headers={
            "Origin": "https://public-lab.example", "Sec-Fetch-Site": "same-origin",
            "X-CSRF-Token": token,
        })
        assert response.status_code == 200 and response.get_json()["success"] is True
        assert invoked == [True]

        response = raw.post("/api/save_detection_report", headers={"Origin": "https://untrusted.example"})
        assert response.status_code == 400 and response.get_json()["success"] is False
        assert invoked == [True]

    @pytest.mark.parametrize("transport", ("header", "form"))
    def test_business_api_accepts_same_origin_csrf(
            self, app, temp_operator, monkeypatch, transport):
        raw, token = self._logged_in_raw_client(app, temp_operator)
        invoked = []
        monkeypatch.setitem(app.view_functions, "ai_detection.save_detection_report",
                            lambda: invoked.append(True) or {"success": True})
        headers = {"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"}
        data = {}
        if transport == "header":
            headers["X-CSRF-Token"] = token
        else:
            data["csrf_token"] = token
        response = raw.post("/api/save_detection_report", headers=headers, data=data)
        assert response.status_code == 200 and response.get_json()["success"] is True
        assert invoked == [True]

    @pytest.mark.skipif(not IS_VENDOR, reason="vendor whitelist token is vendor-only")
    def test_vendor_bearer_api_does_not_require_session_csrf(self, app):
        raw = app.test_client()
        response = raw.post("/api/v1/recognize", headers={
            "Authorization": f"Bearer {VENDOR_TOKEN}", "Origin": "https://token-caller.example",
        })
        assert response.status_code == 200
        assert "请上传图片" in response.get_json()["message"]

    @pytest.mark.client
    @pytest.mark.skipif(IS_VENDOR, reason="client forwarding is client-only")
    def test_client_bearer_forwarding_remains_csrf_exempt(self, app, temp_operator, tiny_image):
        from app.extensions import db
        from app.models.user import User

        token = "client-csrf-exempt-token"
        with app.app_context():
            db.session.get(User, temp_operator.id).set_api_token(token)
            db.session.commit()
        raw = app.test_client()
        response = raw.post("/api/v1/recognize", headers={"Authorization": f"Bearer {token}"},
                            data=multipart_image(tiny_image))
        assert response.status_code == 502
        assert "未配置" in response.get_json()["message"]

    def test_post_without_token_rejected(self, app, temp_operator):
        # 裸客户端：不注入 CSRF 头，也不带表单 token
        raw = app.test_client()
        resp = raw.post(
            "/login",
            data={"username": temp_operator.username, "password": "TestPass123"},
        )
        assert resp.status_code == 403

    def test_post_with_form_token_ok(self, app, temp_operator):
        raw = app.test_client()
        raw.get("/login")
        with raw.session_transaction() as sess:
            token = sess.get("_csrf_token")
        resp = raw.post(
            "/login",
            data={
                "username": temp_operator.username,
                "password": "TestPass123",
                "csrf_token": token,
            },
        )
        assert resp.status_code == 302

    def test_admin_api_without_token_rejected(self, app, temp_admin):
        raw = app.test_client()
        raw.get("/login")
        with raw.session_transaction() as sess:
            token = sess["_csrf_token"]
        raw.post("/login", data={
            "username": temp_admin.username, "password": "TestPass123",
            "csrf_token": token,
        })
        resp = raw.post(f"/admin/accounts/{temp_admin.id}/reset_token")
        assert resp.status_code == 400
        assert resp.get_json()["success"] is False


class TestMustChangePassword:
    def test_global_block_and_page(self, client, temp_user):
        user = temp_user("test_p1_must_change", must_change_password=True)
        login(client, user.username, "TestPass123")

        resp = client.get("/strain_db/")
        assert resp.status_code == 302
        assert "/change_password" in resp.headers["Location"]

        resp = client.get("/api/check_sample_code", query_string={"sample_code": "X"})
        assert resp.status_code == 403
        assert resp.get_json()["success"] is False

        page = client.get("/change_password")
        assert page.status_code == 200
        # 强制改密期间不显示"暂不修改"跳过链接
        assert "暂不修改" not in page.get_data(as_text=True)


class TestOpenRedirect:
    def test_backslash_bypass_blocked(self):
        from app.routes.auth import _safe_next

        assert _safe_next("/\\evil.com") is None
        assert _safe_next("//evil.com") is None
        assert _safe_next("https://evil.com") is None
        assert _safe_next("/strain_db/?x=1") == "/strain_db/?x=1"
        assert _safe_next("relative") == "/"


class TestLockoutHardening:
    def test_locked_until_not_extended_by_more_failures(self, app, client, temp_user):
        from app.extensions import db
        from app.models.user import User

        user = temp_user("test_p1_lockout")
        for _ in range(5):
            client.post("/login", data={"username": user.username, "password": "WrongPass999"})

        with app.app_context():
            locked = db.session.get(User, user.id)
            first_locked_until = locked.locked_until
            assert first_locked_until is not None

        # 锁定期间继续提交错误密码：不应延长 locked_until（防无限续锁）
        for _ in range(5):
            client.post("/login", data={"username": user.username, "password": "WrongPass999"})

        with app.app_context():
            locked = db.session.get(User, user.id)
            assert locked.locked_until == first_locked_until

    def test_reset_password_clears_lock(self, app, client, temp_user):
        from app.extensions import db
        from app.models.user import User
        from conftest import TEST_SUPER_PASSWORD

        user = temp_user("test_p1_reset_lock")
        for _ in range(5):
            client.post("/login", data={"username": user.username, "password": "WrongPass999"})

        with app.app_context():
            assert db.session.get(User, user.id).locked_until is not None

        # 用测试超级管理员登录后执行重置（避免与 client 共用登录态）
        login(client, "test_super", TEST_SUPER_PASSWORD)
        resp = client.post(
            f"/admin/accounts/{user.id}/reset_password",
            data={"password": "ResetPass123", "force_change": "1"},
        )
        assert resp.status_code == 200

        with app.app_context():
            target = db.session.get(User, user.id)
            assert target.locked_until is None
            assert target.login_failed_count == 0


class TestLoginRateLimit:
    def test_fail_rate_limit_per_user(self, app, client, temp_user):
        user = temp_user("test_p1_rate")
        app.config["LOGIN_RATE_FAIL_PER_USER"] = (3, 300)
        try:
            for _ in range(3):
                resp = client.post(
                    "/login", data={"username": user.username, "password": "WrongPass999"}
                )
                assert "用户名或密码错误" in resp.get_data(as_text=True)
            resp = client.post(
                "/login", data={"username": user.username, "password": "WrongPass999"}
            )
            assert "稍后再试" in resp.get_data(as_text=True)
        finally:
            app.config["LOGIN_RATE_FAIL_PER_USER"] = (60, 300)


class TestApiTokenHardening:
    def test_query_string_token_rejected(self, client):
        resp = client.get("/api/v1/knowledge/search", query_string={"token": "test-token-123"})
        assert resp.status_code == 401

    def test_scoped_token_denies_recognize(self, app, client, tiny_image):
        app.config["VENDOR_API_TOKENS"] = {
            "scoped-token": {"name": "受限客户", "scopes": ["knowledge_search"]},
        }
        try:
            headers = {"Authorization": "Bearer scoped-token"}
            resp = client.post(
                "/api/v1/recognize",
                headers=headers,
                data=multipart_image(tiny_image),
            )
            assert resp.status_code == 403

            resp = client.get("/api/v1/knowledge/search", headers=headers)
            assert resp.status_code == 200
        finally:
            app.config["VENDOR_API_TOKENS"] = {"test-token-123": "测试客户A"}

    def test_unscoped_token_full_access(self, app, client):
        # 兼容旧格式：纯字符串客户名 = 全端点权限
        app.config["VENDOR_API_TOKENS"] = {"legacy-token": "老客户"}
        try:
            resp = client.get(
                "/api/v1/knowledge/search",
                headers={"Authorization": "Bearer legacy-token"},
            )
            assert resp.status_code == 200
        finally:
            app.config["VENDOR_API_TOKENS"] = {"test-token-123": "测试客户A"}


class TestMaldiHardening:
    def test_16s_overlong_rejected(self, super_client):
        sequence = "A" * 2100
        resp = super_client.post(
            "/api/16s/match",
            data={"sequence": sequence},
        )
        assert resp.status_code == 200
        payload = resp.get_json()
        assert payload["success"] is False
        assert "过长" in payload["message"]

    def test_reference_admin_only(self, app, client, temp_operator):
        login(client, temp_operator.username, "TestPass123")

        resp = client.post(
            "/api/maldi/reference/add",
            data={
                "file": (io.BytesIO(b"m/z\tintensity\n1.0\t100\n"), "ref.txt"),
                "strain_id": "1",
            },
            content_type="multipart/form-data",
        )
        assert resp.status_code == 403
        assert "仅限管理员" in resp.get_json()["message"]

        resp = client.delete("/api/maldi/reference/1")
        assert resp.status_code == 403
        assert "仅限管理员" in resp.get_json()["message"]


class TestErrorMessages:
    def test_no_internal_detail_in_upload_error(self, super_client, tiny_image):
        # 扩展名与魔数不符 → 只返回校验文案，不泄露内部异常
        resp = super_client.post(
            "/api/orb_detect",
            data={"image": (io.BytesIO(tiny_image), "fake.png", "image/png")},
            content_type="multipart/form-data",
        )
        message = resp.get_json()["message"]
        assert "Traceback" not in message
        assert "不符" in message


class TestCookieConfig:
    def test_secure_flag_default_off_for_intranet_http(self):
        from app.config import Config

        # 内网 HTTP 明文部署下 Secure 必须为 False，否则会话 Cookie 无法传输
        assert Config.SESSION_COOKIE_SECURE is False


class TestUploadCleanupPreview:
    def test_preview_defaults_to_no_candidates_and_protects_reference_groups(self, tmp_path):
        import os
        from scripts.preview_upload_cleanup import preview_files

        static = tmp_path / "static"
        for folder in ("uploads", "results", "maldi_uploads"):
            (static / folder).mkdir(parents=True)
        now = 2_000_000_000
        filenames = {
            "uploads/upload_111111111111.jpg": now - 90 * 86400,
            "results/upload_111111111111_classified.jpg": now - 90 * 86400,
            "uploads/upload_222222222222.jpg": now - 90 * 86400,
            "results/upload_222222222222_classified.jpg": now - 90 * 86400,
            "uploads/upload_333333333333.jpg": now - 90 * 86400,
            "results/upload_333333333333_classified.jpg": now - 1 * 86400,
            "uploads/culture-reference.jpg": now - 90 * 86400,
        }
        for name, modified in filenames.items():
            path = static / name
            path.write_bytes(b"fixture-image")
            os.utime(path, (modified, modified))
        references = {"https://lab.example/static/uploads/upload_111111111111.jpg"}
        default = preview_files(static, references, now=now)
        assert default["counts"].get("review_candidate", 0) == 0
        assert default["candidates"] == []
        assert default["deletion_supported"] is False
        result = preview_files(static, references, older_than_days=30, now=now)
        reasons = {item["path"]: item["reason"] for item in result["files"]}
        assert reasons[str(static / "results/upload_111111111111_classified.jpg")] == "referenced_group"
        assert result["counts"]["review_candidate"] == 2
        assert result["counts"]["recent_group"] == 2
        assert reasons[str(static / "uploads/culture-reference.jpg")] == "legacy_or_manual_asset"
        for name, modified in filenames.items():
            path = static / name
            assert path.read_bytes() == b"fixture-image"
            assert path.stat().st_mtime == modified

    def test_reference_reader_queries_known_columns_without_bootstrapping(self, tmp_path):
        import os
        from sqlalchemy import create_engine, text
        from scripts.preview_upload_cleanup import collect_references, preview_files

        engine = create_engine("sqlite:///:memory:")
        try:
            with engine.begin() as connection:
                connection.execute(text("CREATE TABLE detect_task (image_path TEXT, result_image_path TEXT)"))
                connection.execute(text("INSERT INTO detect_task VALUES ('static/uploads/upload_aaaaaaaaaaaa.jpg', NULL)"))
                connection.execute(text("CREATE TABLE knowledge_batch_image (storage_path TEXT, thumbnail_path TEXT, source_relative_path TEXT)"))
                connection.execute(text("INSERT INTO knowledge_batch_image VALUES "
                                        "('static/uploads/upload_bbbbbbbbbbbb.jpg', "
                                        "'https://lab.example/static/uploads/upload_cccccccccccc.jpg', "
                                        "'uploads/upload_dddddddddddd.jpg')"))
            references, sources = collect_references(engine)
            assert references == {"static/uploads/upload_aaaaaaaaaaaa.jpg",
                                  "static/uploads/upload_bbbbbbbbbbbb.jpg",
                                  "https://lab.example/static/uploads/upload_cccccccccccc.jpg",
                                  "uploads/upload_dddddddddddd.jpg"}
            assert sources == ["detect_task.image_path", "detect_task.result_image_path",
                               "knowledge_batch_image.storage_path",
                               "knowledge_batch_image.thumbnail_path",
                               "knowledge_batch_image.source_relative_path"]
            results = tmp_path / "results"
            results.mkdir()
            now = 2_000_000_000
            for identifier in ("bbbbbbbbbbbb", "cccccccccccc", "dddddddddddd"):
                path = results / f"upload_{identifier}_classified.jpg"
                path.write_bytes(b"fixture-image")
                os.utime(path, (now - 90 * 86400, now - 90 * 86400))
            preview = preview_files(tmp_path, references, older_than_days=30, now=now)
            assert preview["candidates"] == []
            assert preview["counts"] == {"referenced_group": 3}
            assert all(path.read_bytes() == b"fixture-image" for path in results.iterdir())
        finally:
            engine.dispose()

    def test_nested_directories_are_not_traversed(self, tmp_path):
        from scripts.preview_upload_cleanup import preview_files

        nested = tmp_path / "uploads" / "dataset"
        nested.mkdir(parents=True)
        protected = nested / "upload_aaaaaaaaaaaa.jpg"
        protected.write_bytes(b"reference-image")
        result = preview_files(tmp_path, set(), older_than_days=1, now=2_000_000_000)
        assert result["files_scanned"] == 0
        assert result["skipped"][0]["reason"] == "link_or_directory"
        assert protected.read_bytes() == b"reference-image"

    @pytest.mark.parametrize("kind", ("file", "directory"))
    def test_links_are_never_followed(self, tmp_path, kind):
        from scripts.preview_upload_cleanup import preview_files

        static = tmp_path / "static"
        static.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        target = outside / "upload_aaaaaaaaaaaa.jpg"
        target.write_bytes(b"reference-image")
        try:
            if kind == "directory":
                (static / "uploads").symlink_to(outside, target_is_directory=True)
            else:
                (static / "uploads").mkdir()
                (static / "uploads" / target.name).symlink_to(target)
        except OSError:
            pytest.skip("this Windows account cannot create symbolic links")
        result = preview_files(static, set(), older_than_days=1, now=2_000_000_000)
        assert result["files_scanned"] == 0
        assert result["skipped"]
        assert target.read_bytes() == b"reference-image"

    def test_reference_scan_failure_produces_no_candidates_or_sensitive_error(self, monkeypatch, capsys):
        import json
        from types import SimpleNamespace
        from scripts import preview_upload_cleanup

        monkeypatch.setattr(preview_upload_cleanup.runpy, "run_path", lambda path: {
            "Config": SimpleNamespace(SQLALCHEMY_DATABASE_URI="sqlite:///:memory:")})

        def failed_scan(engine):
            raise RuntimeError("sensitive-connection-value")

        monkeypatch.setattr(preview_upload_cleanup, "collect_references", failed_scan)
        assert preview_upload_cleanup.main([]) == 1
        output = capsys.readouterr().out
        assert "sensitive-connection-value" not in output
        assert json.loads(output)["candidates"] == []
