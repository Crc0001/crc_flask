"""Manage vendor machine tokens without importing Flask or printing secrets.

Examples (paths must be explicitly chosen by the operator):
  python scripts/manage_vendor_tokens.py list --vendor-config PATH
  python scripts/manage_vendor_tokens.py issue --vendor-config PATH --client-id ID \
      --api-base-url https://api.example --client-config CLIENT/instance/config.py \
      --scope knowledge_search --scope knowledge_detail
  python scripts/manage_vendor_tokens.py revoke --vendor-config PATH --fingerprint HEX

Issue is idempotent for one client ID. Add --rotate to replace that client's token.
Only fingerprints go to stdout. Configuration changes require service restarts.
Configuration files must live in instance directories, outside package payloads.
For direct live-service updates, supply its read SID on first use; the selected
read SIDs are retained in the pairing metadata for subsequent rotations/revokes.
"""
import argparse
import ast
from contextlib import contextmanager
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit


SCOPES = frozenset({"recognize", "knowledge_search", "knowledge_detail"})
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


class ConfigurationError(Exception):
    """An operator-correctable configuration problem, without secret payloads."""


def fingerprint(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def _assignment(source, name):
    try:
        tree = ast.parse(source)
    except SyntaxError:
        raise ConfigurationError("Configuration is not valid Python") from None
    found = []
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if not any(isinstance(target, ast.Name) and target.id == name for target in targets):
            continue
        if node not in tree.body or len(targets) != 1:
            raise ConfigurationError("Managed settings must be standalone top-level assignments")
        found.append(node)
    if len(found) > 1:
        raise ConfigurationError("Configuration contains repeated managed assignments")
    return found[0] if found else None


def _literal(source, name, default=None):
    node = _assignment(source, name)
    if node is None:
        return default
    try:
        return ast.literal_eval(node.value)
    except (ValueError, TypeError):
        raise ConfigurationError("Managed settings must use literal configuration values") from None


def _replace_setting(source, name, value):
    node = _assignment(source, name)
    replacement = (name + " = " + repr(value)).encode("utf-8")
    if node is None:
        return source.rstrip() + "\n\n" + replacement.decode("utf-8") + "\n"
    lines = source.encode("utf-8").splitlines(keepends=True)
    start = sum(map(len, lines[:node.lineno - 1])) + node.col_offset
    end = sum(map(len, lines[:node.end_lineno - 1])) + node.end_col_offset
    encoded = source.encode("utf-8")
    return (encoded[:start] + replacement + encoded[end:]).decode("utf-8")


def _safe_path(path):
    path = Path(path).absolute()
    if path.is_symlink():
        raise ConfigurationError("Configuration symlinks are not supported")
    path = path.resolve()
    forbidden = [REPOSITORY_ROOT / name for name in ("app", "dist", "deploy_client")]
    if any(path.is_relative_to(root) for root in forbidden):
        raise ConfigurationError("Secret configuration must stay outside application/package payloads")
    if path.parent.name.lower() != "instance":
        raise ConfigurationError("Machine-token configuration must stay inside an instance directory")
    return path


def _load_vendor(path):
    if any(name in os.environ for name in ("HWISHAI_VENDOR_TOKENS", "VENDOR_API_TOKENS")):
        raise ConfigurationError("Vendor tokens are overridden by environment variables; manage that source instead")
    source = path.read_text(encoding="utf-8-sig")
    setting = "HWISHAI_VENDOR_TOKENS" if _assignment(source, "HWISHAI_VENDOR_TOKENS") else "VENDOR_API_TOKENS"
    tokens = _literal(source, setting, {})
    if isinstance(tokens, str):
        try:
            tokens = json.loads(tokens)
        except ValueError:
            raise ConfigurationError("Vendor token JSON configuration is invalid") from None
    if not isinstance(tokens, dict):
        raise ConfigurationError("Vendor token configuration must be a literal dictionary")
    for token, entry in tokens.items():
        if not isinstance(token, str) or not token or not token.isascii():
            raise ConfigurationError("Vendor token keys must be nonempty ASCII strings")
        if isinstance(entry, str):
            continue
        if (not isinstance(entry, dict) or not isinstance(entry.get("name", ""), str)
                or not isinstance(entry.get("scopes", []), (list, tuple))
                or any(not isinstance(scope, str) or scope not in SCOPES for scope in entry.get("scopes", []))):
            raise ConfigurationError("Vendor token entries contain invalid names or scopes")
    return source, tokens, setting


def _read_sids(values):
    broad = {"S-1-1-0", "S-1-5-11", "S-1-5-32-545", "S-1-5-32-546", "S-1-5-7"}
    if not isinstance(values, (list, tuple, set, frozenset)) or any(not isinstance(value, str) for value in values):
        raise ConfigurationError("Read access requires a list of explicit Windows service SIDs")
    values = tuple(sorted(set(values)))
    if any(not re.fullmatch(r"S-1-\d+(?:-\d+)+", value) or value in broad for value in values):
        raise ConfigurationError("Read access requires explicit non-broad Windows service SIDs")
    if values and os.name != "nt":
        raise ConfigurationError("Windows service SID grants require Windows")
    return values


def _private_permissions(path, read_sids=()):
    if os.name != "nt":
        os.chmod(path, 0o600)
        return
    # chmod on Windows does not restrict the DACL. Protect an empty staging file
    # before writing secrets; allow the operator, LocalSystem and Administrators.
    identity = subprocess.run(["whoami.exe", "/user", "/fo", "csv", "/nh"],
                              capture_output=True, text=True, check=True)
    rows = list(csv.reader(identity.stdout.strip().splitlines()))
    sid = rows[-1][-1] if rows else ""
    if not sid.startswith("S-1-") or any(part for part in sid.split("-")[1:] if not part.isdigit()):
        raise ConfigurationError("Cannot determine the operator security identifier")
    grants = [f"*{sid}:(F)", "*S-1-5-18:(F)", "*S-1-5-32-544:(F)"]
    grants.extend(f"*{reader}:(R)" for reader in read_sids if reader not in {sid, "S-1-5-18", "S-1-5-32-544"})
    subprocess.run(["icacls.exe", str(path), "/inheritance:r", "/grant:r", *grants],
                   capture_output=True, check=True)


def _stage(path, content, read_sids=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, staging = tempfile.mkstemp(prefix=".vendor-token-", suffix=".tmp", dir=path.parent)
    staging = Path(staging)
    try:
        os.close(descriptor)
        _private_permissions(staging, read_sids)
        with staging.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        return staging
    except Exception:
        staging.unlink(missing_ok=True)
        raise


def _commit(contents, readers=None):
    readers = readers or {}
    originals = {path: path.read_text(encoding="utf-8-sig") if path.exists() else None for path in contents}
    changed = any(text != originals[path] for path, text in contents.items())
    staged = {}
    replaced = []
    try:
        # Re-staging also repairs overly broad ACLs on an otherwise identical
        # pairing, without generating a new token or requiring a service restart.
        for path, text in contents.items():
            staged[path] = _stage(path, text, readers.get(path, ()))
        for path, staging in staged.items():
            os.replace(staging, path)
            replaced.append(path)
    except Exception:
        for path in reversed(replaced):
            if originals[path] is None:
                path.unlink()
            else:
                restored = _stage(path, originals[path], readers.get(path, ()))
                try:
                    os.replace(restored, path)
                finally:
                    restored.unlink(missing_ok=True)
        raise
    finally:
        for staging in staged.values():
            staging.unlink(missing_ok=True)
    return changed


@contextmanager
def _vendor_lock(path):
    lock = path.parent / ".vendor-tokens.lock"
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ConfigurationError("Another token operation holds the lock; inspect stale locks before retrying") from None
    try:
        os.close(descriptor)
        yield
    finally:
        lock.unlink()


def list_tokens(vendor_config, client_id=None):
    _, tokens, _ = _load_vendor(_safe_path(vendor_config))
    return sorted(fingerprint(token) for token, entry in tokens.items()
                  if client_id is None or (entry if isinstance(entry, str) else entry.get("name")) == client_id)


def issue_token(vendor_config, client_config, client_id, api_base_url, scopes, *, rotate=False,
                vendor_read_sids=(), client_read_sids=()):
    vendor = _safe_path(vendor_config)
    client = _safe_path(client_config)
    vendor_read_sids = _read_sids(vendor_read_sids)
    client_read_sids = _read_sids(client_read_sids)
    if vendor == client:
        raise ConfigurationError("Vendor and client configuration paths must differ")
    if not client_id or client_id != client_id.strip() or len(client_id) > 64 or not client_id.isprintable():
        raise ConfigurationError("Client ID must be a printable nonempty name of at most 64 characters")
    scopes = sorted(set(scopes))
    if not scopes or any(scope not in SCOPES for scope in scopes):
        raise ConfigurationError("Select explicit recognized scopes; recognition is never granted implicitly")
    parsed = urlsplit(api_base_url)
    parsed.port  # Validate a supplied port before any configuration is staged.
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or any(char.isspace() for char in api_base_url)):
        raise ConfigurationError("API base URL must be HTTP(S), without credentials, whitespace, query or fragment")
    with _vendor_lock(vendor):
        source, tokens, setting = _load_vendor(vendor)
        matches = [token for token, entry in tokens.items()
                   if (entry if isinstance(entry, str) else entry.get("name")) == client_id]
        if len(matches) > 1:
            raise ConfigurationError("Several tokens match this client ID; revoke surplus fingerprints first")
        original_token = matches[0] if matches else None
        client_source = client.read_text(encoding="utf-8-sig") if client.exists() else ""
        vendor_read_sids = _read_sids(vendor_read_sids or _literal(source, "HWISHAI_VENDOR_TOKEN_READ_SIDS", []))
        client_read_sids = _read_sids(client_read_sids or _literal(client_source, "HWISHAI_CLIENT_READ_SIDS", []))
        client_token = _literal(client_source, "HWISHAI_API_TOKEN", "")
        paired_id = _literal(client_source, "HWISHAI_CLIENT_ID", "")
        if paired_id and paired_id != client_id:
            raise ConfigurationError("Client configuration belongs to a different client ID")
        if client_token and client_token != original_token and paired_id != client_id:
            raise ConfigurationError("Client configuration belongs to a different pairing; choose another file")
        token = original_token if original_token and not rotate else "hwm_" + secrets.token_urlsafe(32)
        if token in tokens and (token != original_token or rotate):
            raise ConfigurationError("Generated token collision; retry without changing existing pairings")
        if original_token:
            del tokens[original_token]
        tokens[token] = {"name": client_id, "scopes": scopes}
        vendor_source = _replace_setting(source, setting, tokens)
        if vendor_read_sids:
            vendor_source = _replace_setting(vendor_source, "HWISHAI_VENDOR_TOKEN_READ_SIDS", list(vendor_read_sids))
        client_source = _replace_setting(client_source, "HWISHAI_API_BASE_URL", api_base_url.rstrip("/"))
        client_source = _replace_setting(client_source, "HWISHAI_API_TOKEN", token)
        client_source = _replace_setting(client_source, "HWISHAI_CLIENT_ID", client_id)
        if client_read_sids:
            client_source = _replace_setting(client_source, "HWISHAI_CLIENT_READ_SIDS", list(client_read_sids))
        # Stage both restricted files before publication. Roll back the first
        # replacement if publishing the second file fails.
        changed = _commit({client: client_source, vendor: vendor_source},
                          {client: client_read_sids, vendor: vendor_read_sids})
        return fingerprint(token), changed


def revoke_token(vendor_config, token_fingerprint, *, vendor_read_sids=()):
    vendor_read_sids = _read_sids(vendor_read_sids)
    if len(token_fingerprint) != 16 or any(char not in "0123456789abcdef" for char in token_fingerprint):
        raise ConfigurationError("Fingerprint must be 16 lowercase hexadecimal characters")
    vendor = _safe_path(vendor_config)
    with _vendor_lock(vendor):
        source, tokens, setting = _load_vendor(vendor)
        vendor_read_sids = _read_sids(vendor_read_sids or _literal(source, "HWISHAI_VENDOR_TOKEN_READ_SIDS", []))
        matches = [token for token in tokens if fingerprint(token) == token_fingerprint]
        if len(matches) > 1:
            raise ConfigurationError("Fingerprint collision; no token was revoked")
        if not matches:
            return False
        del tokens[matches[0]]
        return _commit({vendor: _replace_setting(source, setting, tokens)}, {vendor: vendor_read_sids})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "issue", "revoke"):
        sub = commands.add_parser(command)
        sub.add_argument("--vendor-config", required=True, type=Path)
        if command != "list":
            sub.add_argument("--vendor-read-sid", action="append", default=[],
                             help="Windows service SID requiring read access to the vendor config")
        if command in {"list", "issue"}:
            sub.add_argument("--client-id", required=command == "issue")
        if command == "issue":
            sub.add_argument("--client-config", required=True, type=Path)
            sub.add_argument("--api-base-url", required=True)
            sub.add_argument("--scope", dest="scopes", action="append", choices=sorted(SCOPES), required=True)
            sub.add_argument("--rotate", action="store_true")
            sub.add_argument("--client-read-sid", action="append", default=[],
                             help="Windows service SID for direct updates to a live client config; omit for offline export")
        if command == "revoke":
            sub.add_argument("--fingerprint", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            for value in list_tokens(args.vendor_config, args.client_id):
                print(value)
        elif args.command == "issue":
            value, changed = issue_token(args.vendor_config, args.client_config, args.client_id,
                                         args.api_base_url, args.scopes, rotate=args.rotate,
                                         vendor_read_sids=args.vendor_read_sid, client_read_sids=args.client_read_sid)
            print(value)
            print("Configuration changed; restart vendor and client services to activate." if changed
                  else "Pairing already matches; no configuration was changed.", file=sys.stderr)
        else:
            changed = revoke_token(args.vendor_config, args.fingerprint, vendor_read_sids=args.vendor_read_sid)
            print(args.fingerprint)
            print("Token removed from configuration; restart vendor to activate." if changed
                  else "Fingerprint is already absent; no configuration was changed.", file=sys.stderr)
        return 0
    except ConfigurationError as error:
        print("Token operation failed: " + str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, subprocess.SubprocessError):
        # Never echo exception payloads or tracebacks: invalid config lines may
        # contain passwords, tokens, or database connection strings.
        print("Token operation failed. Check paths, literal settings, environment overrides, lock and permissions.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
