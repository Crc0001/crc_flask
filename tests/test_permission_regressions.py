"""账号停用和权限初始化的回归测试；所有数据由隔离测试库承载。"""
import builtins
from pathlib import Path

import pytest

from app import _bootstrap_accounts, create_app
from app.extensions import db
from app.models.user import (
    ROLE_ADMIN,
    ROLE_OPERATOR,
    User,
    default_role_permissions,
    get_role_permissions,
    set_role_permissions,
)
from conftest import IS_VENDOR, login


@pytest.mark.parametrize(
    "method,path,payload",
    [
        ("get", "/admin/accounts", None),
        ("get", "/admin/permissions", None),
        ("get", "/admin/logs", None),
        ("post", "/admin/accounts/create", {
            "username": "disabled_session_created",
            "password": "TestPass123",
            "role": "operator",
        }),
        ("post", "/admin/permissions/save", {"perm_operator": []}),
    ],
)
def test_disabled_admin_existing_session_rejected(app, client, temp_admin,
                                                method, path, payload):
    assert login(client, temp_admin.username, "TestPass123").status_code == 302
    assert client.get("/admin/accounts").status_code == 200

    with app.app_context():
        granted_before = get_role_permissions(ROLE_OPERATOR)
        db.session.get(User, temp_admin.id).is_active = False
        db.session.commit()

    response = getattr(client, method)(path, **({"data": payload} if payload is not None else {}))
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]
    with client.session_transaction() as session:
        assert "_user_id" not in session

    with app.app_context():
        assert User.query.filter_by(username="disabled_session_created").first() is None
        assert get_role_permissions(ROLE_OPERATOR) == granted_before
        db.session.get(User, temp_admin.id).is_active = True
        db.session.commit()

    # 再次启用账号也不能恢复已经撤销的旧会话。
    assert client.get("/admin/accounts").status_code == 302


def test_disabled_admin_remember_cookie_rejected(app, client, temp_admin):
    response = client.post("/login", data={
        "username": temp_admin.username,
        "password": "TestPass123",
        "remember": "1",
    })
    assert response.status_code == 302
    assert client.get_cookie("remember_token") is not None
    with client.session_transaction() as session:
        session.clear()

    with app.app_context():
        db.session.get(User, temp_admin.id).is_active = False
        db.session.commit()

    assert client.get("/admin/accounts").status_code == 302
    assert client.get_cookie("remember_token") is None


def _new_bootstrap_app(instance_path, **overrides):
    config = {
        "TESTING": True,
        "SECRET_KEY": "isolated-permission-regression-key",
        "SECRET_KEY_EXPLICIT": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "SQLALCHEMY_ENGINE_OPTIONS": {},
        "BOOTSTRAP_SUPERADMIN_PASSWORD": "BootstrapSuper123",
        "BOOTSTRAP_SUPERADMIN_PASSWORD_EXPLICIT": True,
        "BOOTSTRAP_ADMIN_PASSWORD": "BootstrapAdmin123",
        "BOOTSTRAP_ADMIN_PASSWORD_EXPLICIT": True,
    }
    config.update(overrides)
    return create_app(config, instance_path=str(instance_path))


@pytest.mark.parametrize("field", ["BOOTSTRAP_SUPERADMIN_PASSWORD", "BOOTSTRAP_ADMIN_PASSWORD"])
def test_new_bootstrap_rejects_common_password(tmp_path, field):
    with pytest.raises(RuntimeError, match="密码"):
        _new_bootstrap_app(tmp_path / "weak_bootstrap", **{field: "12345678"})


def test_existing_bootstrap_account_is_not_reset_by_new_password_policy(tmp_path):
    app = _new_bootstrap_app(tmp_path / "existing_bootstrap")
    with app.app_context():
        username = app.config.get("BOOTSTRAP_ADMIN_USERNAME", "admin")
        original_hash = User.query.filter_by(username=username).one().password_hash
        app.config["BOOTSTRAP_ADMIN_PASSWORD"] = "12345678"
        _bootstrap_accounts(app)
        assert User.query.filter_by(username=username).one().password_hash == original_hash
        db.session.remove()
        db.engine.dispose()


def test_bootstrap_new_database_receives_default_permissions(tmp_path):
    app = _new_bootstrap_app(tmp_path / "first_bootstrap")
    with app.app_context():
        expected = set(default_role_permissions(include_maldi=IS_VENDOR))
        assert get_role_permissions(ROLE_ADMIN) == expected
        assert get_role_permissions(ROLE_OPERATOR) == expected
        db.session.remove()
        db.engine.dispose()


@pytest.mark.parametrize("marker_present", [True, False])
def test_bootstrap_reentry_keeps_empty_permissions(tmp_path, marker_present):
    app = _new_bootstrap_app(tmp_path / "bootstrap_reentry")
    with app.app_context():
        for role in (ROLE_ADMIN, ROLE_OPERATOR):
            set_role_permissions(role, [])
        db.session.commit()
        if not marker_present:
            (Path(app.instance_path) / ".bootstrap_done").unlink()

        _bootstrap_accounts(app)

        assert get_role_permissions(ROLE_ADMIN) == set()
        assert get_role_permissions(ROLE_OPERATOR) == set()
        db.session.remove()
        db.engine.dispose()


def test_bootstrap_marker_write_failure_does_not_regrant(tmp_path, monkeypatch):
    original_open = builtins.open

    def deny_marker_write(file, mode="r", *args, **kwargs):
        if str(file).endswith(".bootstrap_done") and "w" in mode:
            raise OSError("simulated marker write failure")
        return original_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", deny_marker_write)
    app = _new_bootstrap_app(tmp_path / "failed_marker")
    assert not (Path(app.instance_path) / ".bootstrap_done").exists()
    with app.app_context():
        assert get_role_permissions(ROLE_OPERATOR)
        set_role_permissions(ROLE_OPERATOR, [])
        db.session.commit()

        _bootstrap_accounts(app)

        assert get_role_permissions(ROLE_OPERATOR) == set()
        db.session.remove()
        db.engine.dispose()
