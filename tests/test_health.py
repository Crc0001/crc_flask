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


@pytest.mark.parametrize("role,missing", [
    ("vendor", "SECRET_KEY"),
    ("client", "SQLALCHEMY_DATABASE_URI"),
    ("client", "HWISHAI_API_TOKEN"),
    ("client", "HWISHAI_API_BASE_URL"),
    ("vendor", "HWISHAI_APP_ROLE"),
])
def test_invalid_entrypoint_never_initializes_database(monkeypatch, tmp_path, capsys, role, missing):
    from app import server

    settings = {
        "HWISHAI_APP_ROLE": role, "SECRET_KEY": "fixture-session-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite://", "HWISHAI_API_TOKEN": "fixture-token",
        "HWISHAI_API_BASE_URL": "https://example.invalid",
    }
    settings[missing] = "client" if missing == "HWISHAI_APP_ROLE" else ""
    for key, value in settings.items():
        monkeypatch.setenv(key, value)
    root = Path(__file__).resolve().parents[1]
    source = root / "app" / "config.py"
    namespace = {"__file__": str(tmp_path / "app" / "config.py"), "__name__": "isolated_config"}
    exec(compile(source.read_bytes(), str(source), "exec"), namespace)
    monkeypatch.setattr(server, "Config", namespace["Config"])
    monkeypatch.setattr(server, "create_app", lambda: pytest.fail("invalid settings reached bootstrap"))
    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(root / f"run_{role}.py"), run_name="__main__")
    assert error.value.code == 1
    assert missing in capsys.readouterr().out


@pytest.mark.parametrize("role,threads", [("vendor", 4), ("client", 8)])
def test_production_entrypoints_keep_server_options(monkeypatch, role, threads):
    from types import SimpleNamespace
    from app import server
    from app.services.connection_guard import create_guarded_server

    monkeypatch.setenv("HWISHAI_APP_ROLE", role)
    config = SimpleNamespace(
        APP_ROLE=role, SECRET_KEY_EXPLICIT=True, SQLALCHEMY_DATABASE_URI_EXPLICIT=True,
        SQLALCHEMY_DATABASE_URI="sqlite://", HWISHAI_API_BASE_URL_EXPLICIT=True,
        HWISHAI_API_BASE_URL="https://example.invalid", HWISHAI_API_TOKEN_EXPLICIT=True,
        HWISHAI_API_TOKEN="fixture-token" if role == "client" else "",
    )
    application = SimpleNamespace(config={"APP_ROLE": role, "SERVER_HOST": "127.0.0.1", "SERVER_PORT": 9876})
    calls = []
    monkeypatch.setattr(server, "Config", config)
    monkeypatch.setattr(server, "create_app", lambda: application)
    monkeypatch.setattr(server, "serve", lambda app, **options: calls.append((app, options)))
    result = runpy.run_path(str(Path(__file__).resolve().parents[1] / f"run_{role}.py"), run_name="__main__")
    assert result["app"] is application
    assert calls == [(application, {"host": "127.0.0.1", "port": 9876, "threads": threads,
                                    "_server": create_guarded_server})]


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
