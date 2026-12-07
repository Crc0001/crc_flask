# -*- coding: utf-8 -*-
"""测试用例：健康检查接口 /healthz（公开，无登录要求）。"""
import os
from pathlib import Path
import runpy

import pytest


@pytest.mark.parametrize("role,expected_host", [("vendor", "127.0.0.1"), ("client", "0.0.0.0")])
def test_deployment_defaults_keep_vendor_private_and_client_lan_capable(
    monkeypatch, tmp_path, role, expected_host
):
    from sqlalchemy.engine import make_url

    monkeypatch.setenv("HWISHAI_APP_ROLE", role)
    for key in ("SERVER_HOST", "SQLALCHEMY_DATABASE_URI"):
        monkeypatch.delenv(key, raising=False)
    source = Path(__file__).resolve().parents[1] / "app" / "config.py"
    namespace = {"__file__": str(tmp_path / "app" / "config.py"), "__name__": "isolated_config"}
    exec(compile(source.read_bytes(), str(source), "exec"), namespace)
    config = namespace["Config"]
    assert config.SERVER_HOST == expected_host
    assert config.SERVER_PORT == (8355 if role == "vendor" else 8856)
    uri = make_url(config.SQLALCHEMY_DATABASE_URI)
    assert uri.username == "hwishai_app" and uri.password is None
    assert uri.host == "127.0.0.1"
    assert not config.SQLALCHEMY_DATABASE_URI_EXPLICIT


def test_explicit_vendor_bind_override_is_preserved(monkeypatch, tmp_path):
    monkeypatch.setenv("HWISHAI_APP_ROLE", "vendor")
    monkeypatch.setenv("SERVER_HOST", "10.20.30.40")
    source = Path(__file__).resolve().parents[1] / "app" / "config.py"
    namespace = {"__file__": str(tmp_path / "app" / "config.py"), "__name__": "isolated_config"}
    exec(compile(source.read_bytes(), str(source), "exec"), namespace)
    assert namespace["Config"].SERVER_HOST == "10.20.30.40"


@pytest.mark.parametrize("host", ["127.0.0.1", "10.20.30.40"])
def test_development_entrypoint_uses_configured_bind(monkeypatch, host):
    import app as app_module

    calls = []
    class FakeApp:
        config = {"SERVER_HOST": host}

        def run(self, **options):
            calls.append(options)

    monkeypatch.setattr(app_module, "create_app", FakeApp)
    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    runpy.run_path(str(Path(__file__).resolve().parents[1] / "run.py"), run_name="__main__")
    assert calls == [{"host": host, "port": 5000, "debug": False}]


class TestHealthzVendor:
    pytestmark = pytest.mark.skipif(
        os.environ.get("HWISHAI_APP_ROLE") == "client", reason="vendor 用例"
    )

    def test_healthz_public_and_ok(self, client):
        # 无需登录会话即可访问（页面状态指示与云中继探活用）
        resp = client.get("/healthz")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["status"] == "ok"
        assert data["role"] == "vendor"
        assert data["version"]


class TestHealthzClient:
    pytestmark = pytest.mark.client
    _skip_vendor = pytest.mark.skipif(
        os.environ.get("HWISHAI_APP_ROLE") != "client", reason="client 用例"
    )

    @_skip_vendor
    def test_healthz_public(self, client):
        resp = client.get("/healthz")
        assert resp.status_code == 200

    @_skip_vendor
    def test_healthz_degraded_when_unconfigured(self, client):
        resp = client.get("/healthz")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["role"] == "client"
        assert data["success"] is True
        assert data["status"] == "degraded"
        assert data["upstream_ok"] is False
        assert "未配置" in data["upstream_message"]
