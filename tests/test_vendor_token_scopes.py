"""Vendor machine-token configuration and endpoint scope regression tests."""
import json
import os
from pathlib import Path
import runpy

import pytest


pytestmark = pytest.mark.skipif(
    os.environ.get("HWISHAI_APP_ROLE") == "client",
    reason="vendor machine-token scopes do not apply to client account tokens",
)

TOKEN = "scoped-vendor-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
PRIVATE_PATHS = (
    "/api/v1/knowledge/private/search",
    "/api/v1/knowledge/private/batches/1",
    "/api/v1/knowledge/private/strains/1",
    "/api/v1/knowledge/private/images/1",
)


@pytest.fixture(params=("instance_dict", "env_json"))
def configured_tokens(request, tmp_path, monkeypatch):
    """Run the real Config loader against a temporary deployment, never local secrets."""
    config_dir = tmp_path / "app"
    config_dir.mkdir()
    config_file = config_dir / "config.py"
    config_file.write_bytes(
        (Path(__file__).resolve().parents[1] / "app" / "config.py").read_bytes()
    )
    instance = tmp_path / "instance"
    instance.mkdir()
    monkeypatch.delenv("VENDOR_API_TOKENS", raising=False)
    monkeypatch.delenv("HWISHAI_VENDOR_TOKENS", raising=False)

    def load(raw):
        if request.param == "instance_dict":
            (instance / "config.py").write_text(
                f"VENDOR_API_TOKENS = {raw!r}\n", encoding="utf-8"
            )
        else:
            monkeypatch.setenv("HWISHAI_VENDOR_TOKENS", json.dumps(raw))
        return runpy.run_path(str(config_file))["Config"].VENDOR_API_TOKENS

    return load


def test_config_preserves_scoped_entry(configured_tokens):
    entry = {"name": "知识库客户", "scopes": ["knowledge_search", "knowledge_detail"]}
    assert configured_tokens({TOKEN: entry}) == {TOKEN: entry}


def test_config_keeps_legacy_customer_names(configured_tokens):
    assert configured_tokens({TOKEN: "旧版客户"}) == {TOKEN: "旧版客户"}


def test_non_ascii_and_empty_token_keys_are_discarded(configured_tokens):
    assert configured_tokens({"": "客户", "非ASCII令牌": "客户", TOKEN: "有效客户"}) == {
        TOKEN: "有效客户"
    }


@pytest.mark.parametrize("entry", ({"name": "无授权客户"}, {"name": "无授权客户", "scopes": []}))
def test_missing_or_empty_scopes_grant_nothing(configured_tokens, entry):
    assert configured_tokens({TOKEN: entry}) == {
        TOKEN: {"name": "无授权客户", "scopes": []}
    }


@pytest.mark.parametrize(
    "entry",
    (
        None,
        123,
        ["knowledge_search"],
        {"name": "客户", "scopes": None},
        {"name": "客户", "scopes": "knowledge_search"},
        {"name": "客户", "scopes": {"knowledge_search": True}},
        {"name": "客户", "scopes": ["knowledge_search", "unknown_scope"]},
        {"name": "客户", "scopes": ["knowledge_search", 1]},
        {"name": ["客户"], "scopes": ["knowledge_search"]},
    ),
)
def test_invalid_token_entries_are_discarded(configured_tokens, entry):
    assert configured_tokens({TOKEN: entry}) == {}


@pytest.mark.parametrize("raw", (None, [], "not-json", 123))
def test_invalid_top_level_configuration_is_empty(configured_tokens, raw):
    assert configured_tokens(raw) == {}


@pytest.fixture
def private_services(monkeypatch):
    from app.services import private_knowledge

    monkeypatch.setattr(private_knowledge, "private_search", lambda args: {"success": True, "records": []})
    monkeypatch.setattr(private_knowledge, "batch_detail_payload", lambda batch_id, args: {"success": True, "record": {"id": batch_id}})
    monkeypatch.setattr(private_knowledge, "legacy_detail_payload", lambda strain_id: {"success": True, "record": {"id": strain_id}})
    monkeypatch.setattr(private_knowledge, "serve_image", lambda image_id, thumbnail: (b"private-image", 200, {"Content-Type": "image/jpeg"}))


@pytest.fixture
def install_tokens(app, monkeypatch, configured_tokens):
    def install(entry):
        # Exercise Config's dictionary/JSON loading before installing its parsed value.
        monkeypatch.setitem(app.config, "VENDOR_API_TOKENS", configured_tokens({TOKEN: entry}))
        monkeypatch.setitem(app.config, "API_AUTH_RATE_PER_IP", (0, 60))
        monkeypatch.setitem(app.config, "API_KNOWLEDGE_RATE", (0, 60))
        monkeypatch.setitem(app.config, "API_KNOWLEDGE_MEDIA_RATE", (0, 60))
        monkeypatch.setitem(app.config, "API_RECOGNIZE_RATE", (0, 60))

    return install


def test_knowledge_scoped_token_cannot_recognize(client, install_tokens, private_services):
    install_tokens({"name": "知识库客户", "scopes": ["knowledge_search", "knowledge_detail"]})
    assert client.post("/api/v1/recognize", headers=HEADERS).status_code == 403
    for path in PRIVATE_PATHS:
        assert client.get(path, headers=HEADERS).status_code == 200


def test_search_scope_cannot_read_private_details(client, install_tokens, private_services):
    install_tokens({"name": "仅检索客户", "scopes": ["knowledge_search"]})
    assert client.get(PRIVATE_PATHS[0], headers=HEADERS).status_code == 200
    for path in PRIVATE_PATHS[1:]:
        assert client.get(path, headers=HEADERS).status_code == 403


@pytest.mark.parametrize("entry", ({"name": "无授权客户"}, {"name": "无授权客户", "scopes": []}))
def test_unscoped_object_cannot_call_any_endpoint(client, install_tokens, entry):
    install_tokens(entry)
    assert client.post("/api/v1/recognize", headers=HEADERS).status_code == 403
    for path in PRIVATE_PATHS:
        assert client.get(path, headers=HEADERS).status_code == 403


def test_invalid_scopes_cannot_reach_private_services(client, install_tokens):
    install_tokens({"name": "错误配置", "scopes": {"knowledge_search": True, "knowledge_detail": True}})
    for path in PRIVATE_PATHS:
        assert client.get(path, headers=HEADERS).status_code == 401


def test_legacy_token_still_reaches_existing_endpoints(client, install_tokens, private_services):
    install_tokens("旧版客户")
    response = client.post("/api/v1/recognize", headers=HEADERS)
    assert response.status_code == 200
    assert "请上传图片" in response.get_json()["message"]
    for path in PRIVATE_PATHS:
        assert client.get(path, headers=HEADERS).status_code == 200


def test_non_ascii_bearer_is_rejected_without_comparison_error(client, install_tokens):
    install_tokens("旧版客户")
    response = client.get(PRIVATE_PATHS[0], headers={"Authorization": "Bearer támpered"})
    assert response.status_code == 401


@pytest.mark.parametrize("scheme", ("Bearer", "bearer", "BEARER", "bEaReR"))
def test_authorization_scheme_is_case_insensitive(client, install_tokens, private_services, scheme):
    install_tokens({"name": "客户", "scopes": ["knowledge_search"]})
    response = client.get(PRIVATE_PATHS[0], headers={"Authorization": f"{scheme} {TOKEN}"})
    assert response.status_code == 200


@pytest.mark.parametrize("header", (f"BearerX {TOKEN}", f"Basic {TOKEN}", "Bearer", "Bearer "))
def test_other_or_empty_authorization_schemes_are_rejected(client, install_tokens, header):
    install_tokens("客户")
    assert client.get(PRIVATE_PATHS[0], headers={"Authorization": header}).status_code == 401


@pytest.fixture
def token_manager(monkeypatch):
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "scripts" / "manage_vendor_tokens.py"
    spec = importlib.util.spec_from_file_location("vendor_token_manager", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for key in ("HWISHAI_VENDOR_TOKENS", "VENDOR_API_TOKENS"):
        monkeypatch.delenv(key, raising=False)
    from app.config import VENDOR_API_SCOPES

    assert module.SCOPES == VENDOR_API_SCOPES
    return module


@pytest.fixture
def token_paths(tmp_path):
    vendor = tmp_path / "vendor" / "instance" / "config.py"
    client = tmp_path / "client" / "instance" / "config.py"
    vendor.parent.mkdir(parents=True)
    vendor.write_text("# preserved vendor settings\nSECRET_KEY = 'fixture-secret'\n"
                      "VENDOR_API_TOKENS = {}  # keep this comment\n"
                      "SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'\n", encoding="utf-8")
    return vendor, client


def _read_token_config(module, path):
    source = path.read_text(encoding="utf-8")
    return module._literal(source, "VENDOR_API_TOKENS", {}), source


def test_token_issue_is_scoped_idempotent_and_preserves_unrelated_configuration(token_manager, token_paths):
    vendor, client = token_paths
    scope = ["knowledge_search", "knowledge_detail"]
    value, changed = token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", scope)
    assert changed and len(value) == 16
    tokens, vendor_source = _read_token_config(token_manager, vendor)
    token = next(iter(tokens))
    assert token.startswith("hwm_") and len(token) >= 40
    assert tokens[token] == {"name": "fixture-client", "scopes": sorted(scope)}
    assert "recognize" not in tokens[token]["scopes"]
    assert "# keep this comment" in vendor_source
    assert token_manager._literal(vendor_source, "SECRET_KEY") == "fixture-secret"
    before = (vendor.read_bytes(), client.read_bytes())
    repeated, changed = token_manager.issue_token(vendor, client, "fixture-client", "https://api.example/", scope)
    assert repeated == value and changed is False
    assert (vendor.read_bytes(), client.read_bytes()) == before
    client_source = client.read_text(encoding="utf-8")
    assert token_manager._literal(client_source, "HWISHAI_API_TOKEN") == token
    assert token_manager._literal(client_source, "HWISHAI_CLIENT_ID") == "fixture-client"
    assert token_manager.list_tokens(vendor, "fixture-client") == [value]


@pytest.mark.parametrize("setting", ("VENDOR_API_TOKENS", "HWISHAI_VENDOR_TOKENS"))
def test_token_tool_updates_actual_file_setting_and_supports_json_literals(token_manager, token_paths, setting):
    vendor, client = token_paths
    vendor.write_text("VENDOR_API_TOKENS = {}\n" if setting == "HWISHAI_VENDOR_TOKENS" else "", encoding="utf-8")
    with vendor.open("a", encoding="utf-8") as stream:
        stream.write(setting + " = " + repr(json.dumps({"fixture-legacy-token": "other-client"})) + "\n")
    value, _ = token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["knowledge_search"])
    source = vendor.read_text(encoding="utf-8")
    tokens = token_manager._literal(source, setting)
    assert "fixture-legacy-token" in tokens and len(tokens) == 2
    assert value in token_manager.list_tokens(vendor)
    assert token_manager.revoke_token(vendor, value) is True
    assert token_manager._literal(vendor.read_text(encoding="utf-8"), setting) == {
        "fixture-legacy-token": "other-client"
    }


def test_token_rotation_scope_updates_and_idempotent_revocation(token_manager, token_paths):
    vendor, client = token_paths
    first, _ = token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["knowledge_search"])
    second, _ = token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["recognize"], rotate=True)
    assert second != first
    tokens, _ = _read_token_config(token_manager, vendor)
    assert len(tokens) == 1 and next(iter(tokens.values()))["scopes"] == ["recognize"]
    assert token_manager.list_tokens(vendor) == [second]
    assert token_manager.revoke_token(vendor, first) is False
    assert token_manager.revoke_token(vendor, second) is True
    assert token_manager.revoke_token(vendor, second) is False
    assert token_manager.list_tokens(vendor) == []
    third, _ = token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["knowledge_search"])
    assert third not in {first, second}


def test_token_cli_outputs_only_fingerprints_never_secrets(token_manager, token_paths, capsys):
    vendor, client = token_paths
    args = ["issue", "--vendor-config", str(vendor), "--client-config", str(client),
            "--client-id", "fixture-client", "--api-base-url", "https://api.example", "--scope", "knowledge_search"]
    assert token_manager.main(args) == 0
    tokens, _ = _read_token_config(token_manager, vendor)
    token = next(iter(tokens))
    captured = capsys.readouterr()
    value = token_manager.fingerprint(token)
    assert captured.out.strip() == value
    assert token not in captured.out + captured.err and "fixture-secret" not in captured.out + captured.err
    assert "restart" in captured.err
    assert token_manager.main(["list", "--vendor-config", str(vendor)]) == 0
    assert capsys.readouterr().out.strip() == value


@pytest.mark.parametrize("override", ("HWISHAI_VENDOR_TOKENS", "VENDOR_API_TOKENS"))
def test_token_tool_refuses_environment_overrides_without_changing_files(
        token_manager, token_paths, monkeypatch, override):
    vendor, client = token_paths
    original = vendor.read_bytes()
    monkeypatch.setenv(override, "{}")
    with pytest.raises(token_manager.ConfigurationError, match="environment"):
        token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["recognize"])
    assert vendor.read_bytes() == original and not client.exists()


@pytest.mark.parametrize("scopes", ([], ["unknown"], ["recognize", "unknown"]))
def test_token_tool_requires_explicit_valid_scopes(token_manager, token_paths, scopes):
    vendor, client = token_paths
    original = vendor.read_bytes()
    with pytest.raises(token_manager.ConfigurationError, match="scope"):
        token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", scopes)
    assert vendor.read_bytes() == original and not client.exists()


def test_token_tool_does_not_execute_config_or_overwrite_ambiguous_assignment(token_manager, token_paths):
    vendor, client = token_paths
    original = "raise RuntimeError('must not execute')\nVENDOR_API_TOKENS = {}\n"
    vendor.write_text(original, encoding="utf-8")
    assert token_manager.list_tokens(vendor) == []
    vendor.write_text("VENDOR_API_TOKENS = {}\nVENDOR_API_TOKENS = {}\n", encoding="utf-8")
    with pytest.raises(token_manager.ConfigurationError, match="repeated"):
        token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["recognize"])
    assert not client.exists()


def test_token_tool_rejects_package_secret_destinations_and_foreign_pairing(token_manager, token_paths):
    vendor, client = token_paths
    forbidden = token_manager.REPOSITORY_ROOT / "dist" / "instance" / "config.py"
    with pytest.raises(token_manager.ConfigurationError, match="package"):
        token_manager.issue_token(vendor, forbidden, "fixture-client", "https://api.example", ["recognize"])
    client.parent.mkdir(parents=True)
    client.write_text("HWISHAI_API_TOKEN = 'another-pairing-secret'\n", encoding="utf-8")
    with pytest.raises(token_manager.ConfigurationError, match="pairing"):
        token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["recognize"])
    assert "another-pairing-secret" in client.read_text(encoding="utf-8")


def test_pairing_publish_failure_rolls_back_and_removes_staging_files(token_manager, token_paths, monkeypatch):
    vendor, client = token_paths
    first, _ = token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["knowledge_search"])
    originals = (vendor.read_bytes(), client.read_bytes())
    original_replace = token_manager.os.replace
    failed = False

    def fail_vendor_publication(source, target):
        nonlocal failed
        if Path(target) == vendor and not failed:
            failed = True
            raise OSError("simulated publication failure")
        return original_replace(source, target)

    monkeypatch.setattr(token_manager.os, "replace", fail_vendor_publication)
    with pytest.raises(OSError):
        token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["recognize"], rotate=True)
    assert (vendor.read_bytes(), client.read_bytes()) == originals
    assert token_manager.list_tokens(vendor) == [first]
    assert not list(vendor.parent.glob(".vendor-token*"))
    assert not list(client.parent.glob(".vendor-token*"))


def test_private_permission_failure_never_publishes_secrets(token_manager, token_paths, monkeypatch):
    vendor, client = token_paths
    original = vendor.read_bytes()

    def fail_permissions(path, read_sids=()):
        assert path.read_bytes() == b""
        raise OSError("simulated private ACL failure")

    monkeypatch.setattr(token_manager, "_private_permissions", fail_permissions)
    with pytest.raises(OSError):
        token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["recognize"])
    assert vendor.read_bytes() == original and not client.exists()
    assert not list(vendor.parent.glob(".vendor-token*"))
    assert not list(client.parent.glob(".vendor-token*"))


@pytest.mark.parametrize("service_sid", (None, "S-1-5-20"))
def test_token_files_have_private_permissions(token_manager, token_paths, service_sid):
    import stat
    import subprocess

    vendor, client = token_paths
    if service_sid and os.name != "nt":
        pytest.skip("Windows service SID ACL coverage")
    readers = [service_sid] if service_sid else []
    value, _ = token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["knowledge_search"],
                                       vendor_read_sids=readers, client_read_sids=readers)
    # Subsequent calls retain explicitly selected service readers even when the
    # operator does not repeat the flags. Revocation must not lock out vendor.
    token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["knowledge_search"])
    token_manager.revoke_token(vendor, value)
    for path in (vendor, client):
        if os.name != "nt":
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            continue
        # Inspect metadata only. The secret file is never read by PowerShell.
        script = (
            "$ErrorActionPreference='Stop';"
            "$acl=[System.IO.File]::GetAccessControl($env:TOKEN_TEST_CONFIG_PATH);"
            "$rules=@($acl.GetAccessRules($true,$true,[System.Security.Principal.SecurityIdentifier]));"
            "[pscustomobject]@{protected=$acl.AreAccessRulesProtected;"
            "current=[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value;"
            "sids=@($rules | ForEach-Object {$_.IdentityReference.Value});"
            "rules=@($rules | ForEach-Object {[pscustomobject]@{sid=$_.IdentityReference.Value;rights=[int64]$_.FileSystemRights}})"
            "} | ConvertTo-Json -Compress -Depth 3"
        )
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                env={**os.environ, "TOKEN_TEST_CONFIG_PATH": str(path)},
                                capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, "private ACL metadata inspection failed"
        acl = json.loads(result.stdout)
        assert acl["protected"] is True
        assert acl["current"] in acl["sids"]
        allowed = {acl["current"], "S-1-5-18", "S-1-5-32-544"}
        if service_sid:
            allowed.add(service_sid)
            assert service_sid in acl["sids"]
            if service_sid not in {acl["current"], "S-1-5-18", "S-1-5-32-544"}:
                rights = next(rule["rights"] for rule in acl["rules"] if rule["sid"] == service_sid)
                assert rights & 1 and not rights & 2  # ReadData is granted; WriteData is not.
        assert set(acl["sids"]) <= allowed


@pytest.mark.parametrize("sid", ("S-1-1-0", "S-1-5-11", "not-a-sid", None))
def test_token_tool_refuses_broad_or_malformed_read_sid(token_manager, token_paths, sid):
    vendor, client = token_paths
    original = vendor.read_bytes()
    with pytest.raises(token_manager.ConfigurationError, match="SID"):
        token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["knowledge_search"],
                                  client_read_sids=[sid])
    assert vendor.read_bytes() == original and not client.exists()


def test_token_tool_refuses_active_lock_and_never_echoes_secret_parse_errors(token_manager, token_paths, capsys):
    vendor, client = token_paths
    lock = vendor.parent / ".vendor-tokens.lock"
    lock.write_bytes(b"existing-operation")
    with pytest.raises(token_manager.ConfigurationError, match="lock"):
        token_manager.issue_token(vendor, client, "fixture-client", "https://api.example", ["recognize"])
    assert lock.read_bytes() == b"existing-operation" and not client.exists()
    lock.unlink()
    secret = "fixture-unclosed-secret-token"
    vendor.write_text("VENDOR_API_TOKENS = {'" + secret, encoding="utf-8")
    assert token_manager.main(["list", "--vendor-config", str(vendor)]) == 1
    captured = capsys.readouterr()
    assert secret not in captured.out + captured.err
    assert "Traceback" not in captured.out + captured.err
