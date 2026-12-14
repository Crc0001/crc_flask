"""Client entrypoints and offline resolution must work without vendor packages."""
import os
from contextlib import contextmanager
import http.client
import importlib.util
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import textwrap
import threading
import time
from zipfile import ZipFile

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
VERIFY_SCRIPT = PROJECT_ROOT / "deploy_client" / "verify_offline_dependencies.py"
pytestmark = pytest.mark.client

_BLOCK_VENDOR_IMPORTS = """
import importlib.abc
import sys
class RejectVendorPackages(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {
            'torch', 'ultralytics', 'cv2', 'open_clip', 'matplotlib',
            'scipy', 'flask_migrate',
        }:
            raise ModuleNotFoundError('Client imported vendor dependency: ' + fullname)
sys.meta_path.insert(0, RejectVendorPackages())
"""


def _run_python(code, tmp_path, role="client"):
    env = dict(os.environ)
    env.update(
        HWISHAI_APP_ROLE=role,
        SQLALCHEMY_DATABASE_URI="mysql+pymysql://fixture:p%40ss@localhost/test_fixture",
        SECRET_KEY="deployment-regression-only",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONPATH=str(PROJECT_ROOT),
    )
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(_BLOCK_VENDOR_IMPORTS) + textwrap.dedent(code)],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("role", ["vendor", "client"])
def test_config_import_does_not_load_web_or_model_dependencies(tmp_path, role):
    _run_python("""
        from app.config import Config
        from app import create_app
        assert not any(name.startswith('app.routes.') for name in sys.modules)
        assert 'app.services.recognition' not in sys.modules
        assert 'pandas' not in sys.modules
    """, tmp_path, role=role)


def test_client_boots_without_vendor_or_migration_dependencies(tmp_path):
    _run_python("""
        from pathlib import Path
        from app import create_app
        app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SQLALCHEMY_ENGINE_OPTIONS': {},
            'SECRET_KEY': 'deployment-regression-only',
            'BOOTSTRAP_SUPERADMIN_USERNAME': 'fixture_super',
            'BOOTSTRAP_SUPERADMIN_PASSWORD': 'FixtureSuper123',
            'BOOTSTRAP_SUPERADMIN_PASSWORD_EXPLICIT': True,
            'BOOTSTRAP_ADMIN_USERNAME': 'fixture_admin',
            'BOOTSTRAP_ADMIN_PASSWORD': 'FixtureAdmin123',
            'BOOTSTRAP_ADMIN_PASSWORD_EXPLICIT': True,
            'HWISHAI_API_BASE_URL': '',
            'HWISHAI_API_TOKEN': '',
        }, instance_path=str(Path.cwd() / 'instance'))
        client = app.test_client()
        assert client.get('/login').status_code == 200
        assert client.get('/healthz').json['role'] == 'client'
        assert {'card_analysis', 'maldi_matching'}.isdisjoint(app.blueprints)
        assert 'app.routes.card_analysis' not in sys.modules
        assert 'app.routes.maldi_matching' not in sys.modules
    """, tmp_path)


def test_backup_loads_client_config_without_vendor_environment(tmp_path):
    # Scheduled tasks do not inherit run_client.py's process-local role setting.
    _run_python("""
        import os
        from pathlib import Path
        import runpy
        backup = runpy.run_path(str(Path(os.environ['PYTHONPATH']) / 'deploy_client' / 'backup_db.py'))
        assert backup['parse_db_uri']() == ('localhost', 'fixture', 'p@ss', 'test_fixture')
        from app.config import Config
        assert Config.APP_ROLE == 'client'
    """, tmp_path, role="vendor")


def _wheel(wheels, name, version="1.0", requires=()):
    """A minimal valid wheel lets real pip exercise dependency resolution offline."""
    dist_info = f"{name}-{version}.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    metadata += "".join(f"Requires-Dist: {requirement}\n" for requirement in requires)
    with ZipFile(wheels / f"{name}-{version}-py3-none-any.whl", "w") as archive:
        archive.writestr(f"{name}/__init__.py", "")
        archive.writestr(f"{dist_info}/METADATA", metadata + "\n")
        archive.writestr(f"{dist_info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        archive.writestr(f"{dist_info}/RECORD", "")


@pytest.mark.parametrize("available_version", [None, "2.0"])
def test_offline_preflight_rejects_missing_or_wrong_pinned_wheel(tmp_path, available_version):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    if available_version:
        _wheel(wheels, "deployment_probe", version=available_version)
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("deployment_probe==1.0\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(VERIFY_SCRIPT), "--wheels", str(wheels),
         "--requirements", str(requirements)],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode != 0
    assert "deployment_probe==1.0" in result.stderr


def test_offline_preflight_checks_transitive_dependencies(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    _wheel(wheels, "deployment_probe", requires=("deployment_child==1.0",))
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("deployment_probe==1.0\n", encoding="utf-8")
    command = [sys.executable, str(VERIFY_SCRIPT), "--wheels", str(wheels),
               "--requirements", str(requirements)]
    missing = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert missing.returncode != 0
    assert "deployment_child==1.0" in missing.stderr
    _wheel(wheels, "deployment_child")
    complete = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert complete.returncode == 0, complete.stdout + complete.stderr
    assert "Would install" in complete.stdout


def test_build_preserves_existing_package_when_offline_dependencies_fail(tmp_path):
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        pytest.skip("PowerShell is required to exercise the Windows package builder")
    deploy = tmp_path / "deploy_client"
    (deploy / "vendor" / "nssm").mkdir(parents=True)
    (deploy / "vendor" / "nssm" / "nssm.exe").write_bytes(b"fixture")
    (deploy / "vendor" / "wheels").mkdir()
    (tmp_path / "requirements-client.txt").write_text("deployment_probe==1.0\n", encoding="utf-8")
    for name in ("build_package.ps1", "verify_offline_dependencies.py"):
        shutil.copy2(PROJECT_ROOT / "deploy_client" / name, deploy / name)
    published = tmp_path / "dist" / "hwishai_client_deploy"
    published.mkdir(parents=True)
    marker = published / "existing-package.txt"
    marker.write_text("retain this verified package", encoding="utf-8")
    result = subprocess.run(
        [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(deploy / "build_package.ps1"), "-PythonExe", sys.executable],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode != 0
    assert marker.read_text(encoding="utf-8") == "retain this verified package"
    assert sorted(path.name for path in published.parent.iterdir()) == [published.name]


@contextmanager
def _guarded_loopback(application=None, **options):
    from app.services.connection_guard import create_guarded_server
    from waitress import wasyncore
    from waitress.server import BaseWSGIServer

    def healthy(environ, start_response):
        start_response("200 OK", [("Content-Length", "2")])
        return [b"ok"]

    settings = {
        "host": "127.0.0.1", "port": 0, "threads": 2,
        "asyncore_loop_timeout": .02, "channel_timeout": 2,
        "header_timeout": .3, "body_timeout": 2,
    }
    settings.update(options)
    if "listen" in settings:
        settings.pop("host")
        settings.pop("port")
    server = create_guarded_server(application or healthy, **settings)
    socket_map = server.map if hasattr(server, "map") else server._map
    listeners = [item for item in socket_map.values() if isinstance(item, BaseWSGIServer)]
    stopped = threading.Event()
    loop_errors = []

    def run():
        try:
            while not stopped.is_set():
                wasyncore.loop(timeout=.02, count=1, map=socket_map,
                               use_poll=server.adj.asyncore_use_poll)
        except Exception as exc:
            loop_errors.append(exc)
        finally:
            # Close descriptors on their owning IO thread, never concurrently
            # with Windows select building/using a snapshot of those handles.
            server.task_dispatcher.shutdown(timeout=2)
            wasyncore.close_all(socket_map)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield listeners, socket_map
    finally:
        stopped.set()
        if thread.is_alive():
            listeners[0].pull_trigger()
        thread.join(timeout=3)
        assert not thread.is_alive(), "isolated Waitress loop did not stop"
        assert not loop_errors, f"isolated Waitress IO failed: {loop_errors}"


def _connect(listener):
    sock = socket.create_connection((listener.effective_host, listener.effective_port), timeout=2)
    sock.settimeout(2)
    return sock


def _read_all(sock):
    chunks = []
    while True:
        try:
            chunk = sock.recv(65536)
        except (ConnectionResetError, ConnectionAbortedError):
            break
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _get_health(listener):
    connection = http.client.HTTPConnection(listener.effective_host, listener.effective_port, timeout=3)
    try:
        connection.request("GET", "/healthz")
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def test_absolute_header_deadline_cannot_be_extended_by_dripping_bytes():
    with _guarded_loopback(header_timeout=.2) as (listeners, _):
        with _connect(listeners[0]) as sock:
            sock.sendall(b"GET / HTTP/1.1\r\nHost: local\r\nX-Slow: ")
            started = time.monotonic()
            while time.monotonic() - started < .5:
                try:
                    sock.sendall(b"a")
                except OSError:
                    break
                time.sleep(.035)
            assert _read_all(sock) == b""
        assert _get_health(listeners[0]) == (200, b"ok")


def test_first_header_deadline_includes_silent_time_after_accept():
    with _guarded_loopback(header_timeout=.15) as (listeners, _):
        with _connect(listeners[0]) as sock:
            time.sleep(.35)
            assert _read_all(sock) == b""


@pytest.mark.parametrize("header_budget,peer_budget", [(4, 8), (8, 4)])
def test_header_budgets_preserve_health_under_120_incomplete_connections(header_budget, peer_budget):
    with _guarded_loopback(header_timeout=5, pending_header_limit=header_budget,
                           per_peer_header_limit=peer_budget) as (listeners, socket_map):
        sockets = []
        try:
            for _ in range(120):
                sock = _connect(listeners[0])
                sockets.append(sock)
                sock.sendall(b"GET / HTTP/1.1\r\nHost: local\r\nX-Slow: ")
                time.sleep(.002)
            assert _get_health(listeners[0]) == (200, b"ok")
            assert len(socket_map) < 100
        finally:
            for sock in sockets:
                sock.close()


def test_long_wsgi_execution_is_not_cut_off_by_header_or_idle_deadlines():
    def slow(environ, start_response):
        time.sleep(1.25)
        start_response("200 OK", [("Content-Length", "4")])
        return [b"done"]

    with _guarded_loopback(slow, header_timeout=.15, channel_timeout=1) as (listeners, _):
        assert _get_health(listeners[0]) == (200, b"done")


def test_healthy_keepalive_pool_of_64_survives_maintenance_and_reuse():
    with _guarded_loopback(header_timeout=5, channel_timeout=10) as (listeners, _):
        sockets = []
        try:
            for _ in range(64):
                sock = _connect(listeners[0])
                sockets.append(sock)
                sock.sendall(b"GET /healthz HTTP/1.1\r\nHost: local\r\n\r\n")
                response = http.client.HTTPResponse(sock)
                response.begin()
                assert (response.status, response.read()) == (200, b"ok")
                response.close()
            time.sleep(1.2)
            for sock in sockets:
                sock.sendall(b"GET /healthz HTTP/1.1\r\nHost: local\r\n\r\n")
                response = http.client.HTTPResponse(sock)
                response.begin()
                assert (response.status, response.read()) == (200, b"ok")
                response.close()
        finally:
            for sock in sockets:
                sock.close()


@pytest.mark.parametrize("slow_headers", [0, 32])
def test_64_sessions_have_no_connection_errors_with_same_peer_slow_headers(slow_headers):
    import requests
    from app.services.connection_guard import GuardedHTTPChannel

    with _guarded_loopback(threads=4, header_timeout=15, body_timeout=300,
                           channel_timeout=30) as (listeners, socket_map):
        listener = listeners[0]
        slow = []
        stop = threading.Event()
        start = threading.Barrier(65)
        errors = []
        successes = []
        mature_count = None

        def drip():
            while not stop.wait(.08):
                for sock in slow:
                    try:
                        sock.sendall(b"a")
                    except OSError:
                        pass

        def client():
            count = 0
            with requests.Session() as session:
                start.wait(timeout=10)
                while not stop.is_set():
                    try:
                        response = session.get(
                            f"http://{listener.effective_host}:{listener.effective_port}/healthz",
                            timeout=5,
                        )
                        assert response.status_code == 200 and response.content == b"ok"
                        count += 1
                    except Exception as exc:
                        errors.append(type(exc).__name__)
            successes.append(count)

        workers = [threading.Thread(target=client, daemon=True) for _ in range(64)]
        drip_thread = threading.Thread(target=drip, daemon=True)
        try:
            for _ in range(slow_headers):
                sock = _connect(listener)
                slow.append(sock)
                sock.sendall(b"GET / HTTP/1.1\r\nHost: local\r\nX-Slow: ")
            drip_thread.start()
            for worker in workers:
                worker.start()
            start.wait(timeout=10)
            time.sleep(5)
            mature_count = sum(
                isinstance(channel, GuardedHTTPChannel) and channel.mature_header(time.monotonic())
                for channel in list(socket_map.values())
            )
        finally:
            stop.set()
            for worker in workers:
                if worker.ident is not None:
                    worker.join(timeout=7)
            if drip_thread.ident is not None:
                drip_thread.join(timeout=2)
            for sock in slow:
                sock.close()
        assert not any(worker.is_alive() for worker in workers)
        assert not errors, f"normal 64-client traffic failed: {errors[:10]}"
        assert len(successes) == 64 and min(successes) > 0
        assert mature_count <= 16


def test_scheduling_grace_does_not_slide_with_header_activity():
    from app.services.connection_guard import GuardedHTTPChannel

    with _guarded_loopback(header_timeout=2, header_grace=.3, cleanup_interval=0,
                           pending_header_limit=2, per_peer_header_limit=2) as (listeners, socket_map):
        sockets = []
        try:
            for _ in range(4):
                sock = _connect(listeners[0])
                sockets.append(sock)
                sock.sendall(b"GET / HTTP/1.1\r\nHost: local\r\nX-Slow: ")
            time.sleep(.05)
            channels = [item for item in list(socket_map.values()) if isinstance(item, GuardedHTTPChannel)]
            assert len(channels) == 4
            started = time.monotonic()
            while time.monotonic() - started < .55:
                for sock in sockets:
                    try:
                        sock.sendall(b"a")
                    except OSError:
                        pass
                time.sleep(.03)
            channels = [item for item in list(socket_map.values()) if isinstance(item, GuardedHTTPChannel)]
            assert len(channels) <= 2
            assert _get_health(listeners[0]) == (200, b"ok")
        finally:
            for sock in sockets:
                sock.close()


@pytest.mark.parametrize("after_successful_request", [False, True])
def test_blank_headers_do_not_become_healthy_idle_or_renew_header_deadline(after_successful_request):
    with _guarded_loopback(header_timeout=.25, header_grace=.05) as (listeners, _):
        with _connect(listeners[0]) as sock:
            if after_successful_request:
                sock.sendall(b"GET /healthz HTTP/1.1\r\nHost: local\r\n\r\n")
                response = http.client.HTTPResponse(sock)
                response.begin()
                assert (response.status, response.read()) == (200, b"ok")
                response.close()
            started = time.monotonic()
            while time.monotonic() - started < .6:
                try:
                    sock.sendall(b"\r\n\r\n")
                except OSError:
                    break
                time.sleep(.035)
            assert _read_all(sock) == b""
        assert _get_health(listeners[0]) == (200, b"ok")


@pytest.mark.parametrize("grace", [-1, float("nan"), float("inf")])
def test_invalid_scheduling_grace_is_rejected_before_binding(grace):
    from app.services.connection_guard import create_guarded_server

    with pytest.raises(ValueError, match="grace"):
        create_guarded_server(lambda environ, start_response: [], header_grace=grace)


@pytest.mark.parametrize("wall_offset", [0, -3600])
def test_completed_requests_becoming_idle_cannot_exhaust_accept_capacity(monkeypatch, wall_offset):
    from types import SimpleNamespace
    import waitress.server

    release = threading.Event()
    entered = 0
    lock = threading.Lock()

    def app(environ, start_response):
        nonlocal entered
        if environ["PATH_INFO"] == "/hold":
            with lock:
                entered += 1
            assert release.wait(5)
        start_response("200 OK", [("Content-Length", "2")])
        return [b"ok"]

    with _guarded_loopback(app, threads=16, connection_limit=18,
                           pending_header_limit=4, per_peer_header_limit=4,
                           pending_body_limit=2, per_peer_body_limit=2,
                           header_timeout=5, channel_timeout=10) as (listeners, socket_map):
        sockets = []
        try:
            for index in range(16):
                sock = _connect(listeners[0])
                sockets.append(sock)
                sock.sendall(b"GET /hold HTTP/1.1\r\nHost: local\r\n\r\n")
                deadline = time.monotonic() + 2
                while entered < index + 1 and time.monotonic() < deadline:
                    time.sleep(.005)
                assert entered == index + 1
            assert len(socket_map) == 18
            wall_time = time.time
            monkeypatch.setattr(waitress.server, "time", SimpleNamespace(time=lambda: wall_time() + wall_offset))
            release.set()
            for sock in sockets:
                response = http.client.HTTPResponse(sock)
                response.begin()
                assert (response.status, response.read()) == (200, b"ok")
                response.close()
            assert _get_health(listeners[0]) == (200, b"ok")
            assert len(socket_map) < 18
        finally:
            release.set()
            for sock in sockets:
                sock.close()


def test_keepalive_second_header_has_a_new_absolute_deadline():
    with _guarded_loopback(header_timeout=.2) as (listeners, _):
        connection = http.client.HTTPConnection(listeners[0].effective_host,
                                                 listeners[0].effective_port, timeout=2)
        try:
            for _ in range(2):
                connection.request("GET", "/healthz")
                response = connection.getresponse()
                assert (response.status, response.read()) == (200, b"ok")
                time.sleep(.12)
            connection.sock.sendall(b"GET / HTTP/1.1\r\nHost: local\r\nX-Slow: ")
            time.sleep(.4)
            assert _read_all(connection.sock) == b""
        finally:
            connection.close()


def test_pipeline_preserves_completed_requests_and_response_order():
    def ordered(environ, start_response):
        if environ["PATH_INFO"] == "/first":
            time.sleep(.3)
        body = environ["PATH_INFO"].encode()
        start_response("200 OK", [("Content-Length", str(len(body)))])
        return [body]

    with _guarded_loopback(ordered, header_timeout=.1) as (listeners, _):
        with _connect(listeners[0]) as sock:
            sock.sendall(b"GET /first HTTP/1.1\r\nHost: local\r\n\r\n"
                         b"GET /second HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
            data = _read_all(sock)
            assert data.count(b"200 OK") == 2
            assert data.index(b"/first") < data.index(b"/second")


@pytest.mark.parametrize("version", [b"0.9", b"1.2", b"2.0", b"9.9", b"1.10", b""])
def test_unsupported_http_versions_never_reach_wsgi(version):
    called = []

    def app(environ, start_response):
        called.append(environ["PATH_INFO"])
        start_response("200 OK", [("Content-Length", "2")])
        return [b"ok"]

    suffix = b" HTTP/" + version if version else b""
    with _guarded_loopback(app) as (listeners, _):
        with _connect(listeners[0]) as sock:
            sock.sendall(b"GET /invalid" + suffix + b"\r\nHost: local\r\n\r\n"
                         b"GET /tail HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
            response = _read_all(sock)
            assert response.count(b"400 Bad Request") == 1
            assert b"200 OK" not in response
            assert called == []


@pytest.mark.parametrize("headers", [
    b"Content-Length: 0\r\nTransfer-Encoding: chunked\r\n",
    b"tRaNsFeR-EnCoDiNg: chunked\r\ncOnTeNt-LeNgTh: 0\r\n",
    b"Content-Length:\r\n\t0\r\nTransfer-Encoding:\r\n chunked\r\n",
    b"Transfer-Encoding: \r\nContent-Length: 0\r\n",
])
@pytest.mark.parametrize("version", [b"1.0", b"1.1"])
def test_ambiguous_request_framing_is_rejected_before_continue_or_wsgi(headers, version):
    called = []

    def app(environ, start_response):
        called.append(environ["PATH_INFO"])
        start_response("200 OK", [("Content-Length", "2")])
        return [b"ok"]

    with _guarded_loopback(app) as (listeners, _):
        with _connect(listeners[0]) as sock:
            sock.sendall(b"POST /ambiguous HTTP/" + version + b"\r\nHost: local\r\n" + headers
                         + b"Expect: 100-continue\r\n\r\n0\r\n\r\n"
                         b"GET /tail HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
            response = _read_all(sock)
            assert response.count(b"400 Bad Request") == 1
            assert b"100 Continue" not in response and b"200 OK" not in response
            assert called == []


def test_protocol_rejection_preserves_a_prior_pipeline_response():
    called = []

    def app(environ, start_response):
        called.append(environ["PATH_INFO"])
        start_response("200 OK", [("Content-Length", "2")])
        return [b"ok"]

    with _guarded_loopback(app) as (listeners, _):
        with _connect(listeners[0]) as sock:
            sock.sendall(b"GET /first HTTP/1.1\r\nHost: local\r\n\r\n"
                         b"POST /ambiguous HTTP/1.1\r\nHost: local\r\nContent-Length: 0\r\n"
                         b"Transfer-Encoding: chunked\r\nExpect: 100-continue\r\n\r\n0\r\n\r\n"
                         b"GET /tail HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
            response = _read_all(sock)
            assert response.count(b"200 OK") == response.count(b"400 Bad Request") == 1
            assert response.index(b"200 OK") < response.index(b"400 Bad Request")
            assert b"100 Continue" not in response
            assert called == ["/first"]


@pytest.mark.parametrize("expect_continue", [False, True])
def test_valid_chunked_upload_and_following_pipeline_remain_supported(expect_continue):
    called = []

    def app(environ, start_response):
        body = environ["wsgi.input"].read(int(environ.get("CONTENT_LENGTH") or 0))
        called.append((environ["PATH_INFO"], body))
        start_response("200 OK", [("Content-Length", str(len(body)))])
        return [body]

    with _guarded_loopback(app) as (listeners, _):
        with _connect(listeners[0]) as sock:
            headers = b"POST /upload HTTP/1.1\r\nHost: local\r\nTransfer-Encoding:\r\n\tchunked\r\n"
            if expect_continue:
                headers += b"Expect: 100-continue\r\n"
            sock.sendall(headers + b"\r\n")
            if expect_continue:
                assert b"100 Continue" in sock.recv(4096)
            sock.sendall(b"2\r\nab\r\n")
            time.sleep(.02)
            sock.sendall(b"2\r\ncd\r\n0\r\n\r\n"
                         b"GET /tail HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
            response = _read_all(sock)
            assert response.count(b"200 OK") == 2 and b"abcd" in response
            assert called == [("/upload", b"abcd"), ("/tail", b"")]


@pytest.mark.parametrize("version", [b"1.0", b"1.1"])
def test_supported_http_versions_still_reach_wsgi(version):
    with _guarded_loopback() as (listeners, _):
        with _connect(listeners[0]) as sock:
            sock.sendall(b"GET / HTTP/" + version + b"\r\nHost: local\r\nConnection: close\r\n\r\n")
            response = _read_all(sock)
            assert response.count(b"200 OK") == 1 and response.endswith(b"ok")


def test_expect_continue_and_fragmented_body_survive_header_pressure():
    def echo(environ, start_response):
        body = environ["wsgi.input"].read(int(environ.get("CONTENT_LENGTH") or 0))
        start_response("200 OK", [("Content-Length", str(len(body)))])
        return [body]

    with _guarded_loopback(echo, header_timeout=.1, per_peer_header_limit=3) as (listeners, _):
        with _connect(listeners[0]) as upload:
            upload.sendall(b"POST / HTTP/1.1\r\nHost: local\r\nContent-Length: 4\r\n"
                           b"Expect: 100-continue\r\nConnection: close\r\n\r\n")
            assert b"100 Continue" in upload.recv(4096)
            for _ in range(12):
                with _connect(listeners[0]) as waiting:
                    waiting.sendall(b"GET / HTTP/1.1\r\nX-Wait: ")
                    time.sleep(.015)
            upload.sendall(b"ab")
            time.sleep(.15)
            upload.sendall(b"cd")
            response = _read_all(upload)
            assert b"200 OK" in response and response.endswith(b"abcd")


@pytest.mark.parametrize("body_budget,peer_budget", [(2, 4), (4, 2)])
@pytest.mark.parametrize("chunked", [False, True])
def test_body_budget_rejects_new_upload_without_displacing_accepted_uploads(body_budget, peer_budget, chunked):
    admitted = min(body_budget, peer_budget)
    with _guarded_loopback(pending_body_limit=body_budget,
                           per_peer_body_limit=peer_budget) as (listeners, _):
        uploads = []
        framing = b"Transfer-Encoding: chunked\r\n" if chunked else b"Content-Length: 4\r\n"
        headers = (b"POST / HTTP/1.1\r\nHost: local\r\n" + framing +
                   b"Expect: 100-continue\r\nConnection: close\r\n\r\n")
        try:
            for _ in range(admitted):
                sock = _connect(listeners[0])
                uploads.append(sock)
                sock.sendall(headers)
                assert b"100 Continue" in sock.recv(4096)
            with _connect(listeners[0]) as excess:
                excess.sendall(headers)
                response = _read_all(excess)
                assert b"429 Too Many Requests" in response
                assert b"100 Continue" not in response
            assert _get_health(listeners[0]) == (200, b"ok")
            for sock in uploads:
                sock.sendall(b"4\r\ndata\r\n0\r\n\r\n" if chunked else b"data")
                assert b"200 OK" in _read_all(sock)
        finally:
            for sock in uploads:
                sock.close()


def test_upload_budget_rejection_preserves_prior_pipeline_response():
    with _guarded_loopback(pending_body_limit=1, per_peer_body_limit=1) as (listeners, _):
        with _connect(listeners[0]) as accepted:
            accepted.sendall(b"POST / HTTP/1.1\r\nHost: local\r\nContent-Length: 4\r\n"
                             b"Expect: 100-continue\r\n\r\n")
            assert b"100 Continue" in accepted.recv(4096)
            with _connect(listeners[0]) as pipeline:
                pipeline.sendall(b"GET /first HTTP/1.1\r\nHost: local\r\n\r\n"
                                 b"POST /second HTTP/1.1\r\nHost: local\r\nContent-Length: 4\r\n"
                                 b"Expect: 100-continue\r\nConnection: close\r\n\r\n")
                data = _read_all(pipeline)
                assert data.index(b"200 OK") < data.index(b"429 Too Many Requests")
                assert b"100 Continue" not in data


def test_pipelined_upload_deadline_starts_after_previous_wsgi_task():
    def app(environ, start_response):
        if environ["PATH_INFO"] == "/first":
            time.sleep(.35)
            body = b"first"
        else:
            body = environ["wsgi.input"].read(4)
        start_response("200 OK", [("Content-Length", str(len(body)))])
        return [body]

    with _guarded_loopback(app, header_timeout=.1, body_timeout=.15) as (listeners, _):
        with _connect(listeners[0]) as sock:
            sock.sendall(b"GET /first HTTP/1.1\r\nHost: local\r\n\r\n"
                         b"POST /second HTTP/1.1\r\nHost: local\r\nContent-Length: 4\r\n"
                         b"Expect: 100-continue\r\nConnection: close\r\n\r\n")
            data = b""
            while b"100 Continue" not in data:
                chunk = sock.recv(4096)
                assert chunk, "pipelined upload expired while the previous task was running"
                data += chunk
            assert b"200 OK" in data
            sock.sendall(b"data")
            data += _read_all(sock)
            assert data.count(b"200 OK") == 2 and data.endswith(b"data")


def test_absolute_body_deadline_cannot_be_extended_by_dripping_bytes():
    with _guarded_loopback(body_timeout=.2) as (listeners, _):
        with _connect(listeners[0]) as sock:
            sock.sendall(b"POST / HTTP/1.1\r\nHost: local\r\nContent-Length: 100\r\n\r\n")
            started = time.monotonic()
            while time.monotonic() - started < .5:
                try:
                    sock.sendall(b"a")
                except OSError:
                    break
                time.sleep(.035)
            assert _read_all(sock) == b""
        assert _get_health(listeners[0]) == (200, b"ok")


def test_transport_rejects_body_over_application_limit_before_upload():
    with _guarded_loopback() as (listeners, _):
        with _connect(listeners[0]) as sock:
            sock.sendall(b"POST / HTTP/1.1\r\nHost: local\r\nContent-Length: 20971521\r\n"
                         b"Expect: 100-continue\r\n\r\n")
            response = _read_all(sock)
            assert b"413 Request Entity Too Large" in response
            assert b"100 Continue" not in response
        with _connect(listeners[0]) as sock:
            sock.sendall(b"POST / HTTP/1.1\r\nHost: local\r\nContent-Length: 20971520\r\n"
                         b"Expect: 100-continue\r\n\r\n")
            assert b"100 Continue" in sock.recv(4096)


def test_transport_allows_larger_multipart_body_only_for_report_save():
    from app.services.report_evidence import REPORT_SAVE_MAX_BYTES, REPORT_SAVE_PATH

    def start_upload(listener, path, content_type, content_length):
        with _connect(listener) as sock:
            sock.sendall((
                f"POST {path} HTTP/1.1\r\nHost: local\r\nContent-Type: {content_type}\r\n"
                f"Content-Length: {content_length}\r\nExpect: 100-continue\r\n\r\n"
            ).encode("ascii"))
            return sock.recv(4096)

    multipart = "multipart/form-data; boundary=report"
    with _guarded_loopback() as ([listener], _):
        assert b"100 Continue" in start_upload(listener, REPORT_SAVE_PATH, multipart, REPORT_SAVE_MAX_BYTES)
        assert b"413 Request Entity Too Large" in start_upload(listener, REPORT_SAVE_PATH, multipart, REPORT_SAVE_MAX_BYTES + 1)
        assert b"413 Request Entity Too Large" in start_upload(listener, "/", multipart, REPORT_SAVE_MAX_BYTES)
        assert b"413 Request Entity Too Large" in start_upload(listener, REPORT_SAVE_PATH, "application/json", REPORT_SAVE_MAX_BYTES)


def test_guards_apply_to_every_listener_and_accept_explicit_none_map():
    with _guarded_loopback(listen="127.0.0.1:0 127.0.0.2:0", map=None,
                           header_timeout=.1) as (listeners, _):
        assert len(listeners) == 2
        for listener in listeners:
            assert _get_health(listener) == (200, b"ok")
            with _connect(listener) as sock:
                time.sleep(.25)
                assert _read_all(sock) == b""


def test_connection_deadlines_are_not_affected_by_wall_clock_corrections(monkeypatch):
    from types import SimpleNamespace
    import waitress.server

    wall_time = time.time
    offset = [3600]
    with _guarded_loopback(header_timeout=.2) as (listeners, _):
        with _connect(listeners[0]) as sock:
            sock.sendall(b"GET / HTTP/1.1\r\nHost: local\r\n")
            monkeypatch.setattr(waitress.server, "time", SimpleNamespace(time=lambda: wall_time() + offset[0]))
            time.sleep(.05)
            sock.sendall(b"Connection: close\r\n\r\n")
            assert b"200 OK" in _read_all(sock)
        offset[0] = -3600
        with _connect(listeners[0]) as sock:
            time.sleep(.4)
            assert _read_all(sock) == b""


def test_pending_budgets_leave_capacity_for_completed_requests():
    from app.services.connection_guard import create_guarded_server

    with pytest.raises(ValueError, match="leave room"):
        create_guarded_server(lambda environ, start_response: [], connection_limit=66)
    with pytest.raises(ValueError, match="leave room"):
        create_guarded_server(lambda environ, start_response: [],
                              listen="127.0.0.1:0 127.0.0.2:0", connection_limit=68)


def _deployment_module(filename):
    spec = importlib.util.spec_from_file_location("deployment_fixture", PROJECT_ROOT / "deploy_client" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_flat_client_package_can_import_shared_mysql_credentials(tmp_path):
    for filename in ("03_init_mysql.py", "backup_db.py", "mysql_credentials.py"):
        shutil.copyfile(PROJECT_ROOT / "deploy_client" / filename, tmp_path / filename)
    env = dict(os.environ, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(
        [sys.executable, "-c", "import runpy; "
         "setup = runpy.run_path('03_init_mysql.py'); backup = runpy.run_path('backup_db.py'); "
         "assert setup['_option_value'].__module__ == 'mysql_credentials'; "
         "assert backup['_restrict_defaults_file'] is setup['_restrict_defaults_file']"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_configure_wizard_preserves_special_characters_without_executing_them(tmp_path, monkeypatch):
    from sqlalchemy.engine import make_url

    module = _deployment_module("04_configure.py")
    instance = tmp_path / "instance"
    monkeypatch.setattr(module, "INSTANCE_DIR", instance)
    injected_file = tmp_path / "must-not-exist"
    payload = f'fixture"; __import__("pathlib").Path({str(injected_file)!r}).touch(); #\\\n'
    api = 'https://fixture.invalid/path?value="quoted"'
    username = 'fixture user:@/%测试'
    password = 'fixture space+@:/%#?"\\\n'
    answers = iter([api, payload, username, payload])
    passwords = iter([password, payload, payload, payload, payload])
    monkeypatch.setattr(module, "ask", lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(module.getpass, "getpass", lambda *args: next(passwords))
    monkeypatch.setattr(module.secrets, "token_hex", lambda count: "fixture-session-key")
    monkeypatch.setattr("builtins.input", lambda *args: "")
    module.main()
    configuration = {}
    exec(compile((instance / "config.py").read_text(encoding="utf-8"), "fixture-config", "exec"), configuration)
    assert not injected_file.exists()
    assert configuration["HWISHAI_API_BASE_URL"] == api
    assert configuration["HWISHAI_API_TOKEN"] == payload
    assert configuration["BOOTSTRAP_ADMIN_USERNAME"] == payload
    assert configuration["BOOTSTRAP_ADMIN_PASSWORD"] == payload
    assert configuration["BOOTSTRAP_SUPERADMIN_PASSWORD"] == payload
    uri = make_url(configuration["SQLALCHEMY_DATABASE_URI"])
    assert uri.username == username and uri.password == password
    assert uri.host == "localhost" and uri.database == "crc_ai"


@pytest.mark.parametrize("outcome", ["success", "mysql_failure", "launch_failure", "acl_failure"])
def test_mysql_initialization_uses_private_option_file_and_always_cleans_it(tmp_path, monkeypatch, capsys, outcome):
    module = _deployment_module("03_init_mysql.py")
    mkstemp = module.tempfile.mkstemp
    monkeypatch.setattr(module.tempfile, "mkstemp", lambda **kwargs: mkstemp(dir=tmp_path, **kwargs))
    monkeypatch.setenv("MYSQL_PWD", "inherited-fixture-password")
    password = 'fixture "quote" \\ slash\n\t#;'
    touched = []
    launched = []

    def restrict(path):
        touched.append(path)
        assert path.is_file() and path.read_bytes() == b""
        if outcome == "acl_failure":
            raise PermissionError("fixture ACL failure")

    def run(command, **kwargs):
        launched.append(command)
        assert command[0] == "mysql-fixture.exe"
        assert command[1].startswith("--defaults-extra-file=")
        assert "-uroot" in command and "--host=localhost" in command
        path = Path(command[1].split("=", 1)[1])
        assert path == touched[0] and path.parent == tmp_path
        assert path.read_text(encoding="utf-8") == '[client]\nuser=root\npassword="fixture \\"quote\\" \\\\ slash\\n\\t#;"\n'
        assert "MYSQL_PWD" not in kwargs["env"]
        assert password not in repr(command)
        assert kwargs["input"] == b"SELECT 1;"
        if outcome == "launch_failure":
            raise OSError("fixture launch failure")
        return subprocess.CompletedProcess(command, int(outcome == "mysql_failure"), b"",
                                           ("ERROR 1064 (42000): " + password).encode())

    monkeypatch.setattr(module, "_restrict_defaults_file", restrict)
    monkeypatch.setattr(module.subprocess, "run", run)
    if outcome == "mysql_failure":
        with pytest.raises(SystemExit) as failure:
            module.run_mysql("mysql-fixture.exe", "", b"SELECT 1;", password)
        assert failure.value.code == 1
        output = capsys.readouterr().out
        assert "ERROR 1064" in output and password not in output
    elif outcome in ("launch_failure", "acl_failure"):
        with pytest.raises(OSError):
            module.run_mysql("mysql-fixture.exe", "", b"SELECT 1;", password)
    else:
        module.run_mysql("mysql-fixture.exe", "", b"SELECT 1;", password)
        assert launched[0][-1] == "--default-character-set=utf8mb4"
    assert bool(launched) is (outcome != "acl_failure")
    assert touched and not touched[0].exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows ACL command contract")
@pytest.mark.parametrize("allowed", [True, False])
def test_mysql_defaults_permissions_are_restricted_before_credentials(tmp_path, monkeypatch, allowed):
    module = _deployment_module("03_init_mysql.py")
    path = tmp_path / "empty.cnf"
    path.touch()
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        assert path.read_bytes() == b""
        assert kwargs["check"] is True
        if command[0] == "whoami":
            return subprocess.CompletedProcess(command, 0, '"fixture\\admin","S-1-5-21-123-456-789-1001"\n', "")
        assert command[0] == "icacls"
        assert "/inheritance:r" in command and "/grant:r" in command
        assert "*S-1-5-21-123-456-789-1001:F" in command
        assert "*S-1-5-18:F" in command
        if not allowed:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(module.subprocess, "run", run)
    if allowed:
        module._restrict_defaults_file(path)
    else:
        with pytest.raises(subprocess.CalledProcessError):
            module._restrict_defaults_file(path)
    assert len(calls) == 2


def test_client_mysql_setup_grants_only_crud_and_first_boot_create_index(monkeypatch):
    module = _deployment_module("03_init_mysql.py")
    statements = []
    passwords = iter(["fixture-root", "FixtureApp123", "FixtureApp123"])
    monkeypatch.setattr(module, "find_mysql", lambda: "fixture-mysql.exe")
    monkeypatch.setattr(module.getpass, "getpass", lambda *args: next(passwords))
    monkeypatch.setattr("builtins.input", lambda *args: "")
    monkeypatch.setattr(module, "run_mysql", lambda binary, database, sql, password: statements.append((database, sql)))
    module.main()
    import re

    grants = re.findall(rb"GRANT (.*?) ON crc_ai\.\* TO '(.*?)'@'(.*?)';", statements[0][1])
    assert len(grants) == 2
    assert {host for _, _, host in grants} == {b"localhost", b"127.0.0.1"}
    assert all(permissions == b"SELECT,INSERT,UPDATE,DELETE,CREATE,INDEX" for permissions, _, _ in grants)
    assert statements[1] == ("crc_ai", module.SCHEMA_FILE.read_bytes())


@pytest.mark.parametrize("outcome", ["success", "dump_failure", "launch_failure", "acl_failure"])
def test_backup_uses_private_escaped_defaults_and_cleans_every_outcome(tmp_path, monkeypatch, outcome):
    monkeypatch.setenv("HWISHAI_APP_ROLE", "client")
    module = _deployment_module("backup_db.py")
    monkeypatch.setattr(module, "BACKUP_DIR", tmp_path)
    monkeypatch.setattr(module, "LOG_FILE", tmp_path / "backup.log")
    monkeypatch.setattr(module, "find_mysqldump", lambda: "fixture-mysqldump.exe")
    monkeypatch.delenv("HWISHAI_BACKUP_DB", raising=False)
    monkeypatch.setenv("MYSQL_PWD", "must-not-inherit")
    user = 'fixture #;"\\\n\tuser'
    password = 'fixture "quote" \\ slash\n\r\t#;'
    monkeypatch.setattr(module, "parse_db_uri", lambda: ("localhost", user, password, "qa_fixture"))
    private_files = []
    launched = []

    def restrict(path):
        private_files.append(path)
        assert path.parent == tmp_path and path.read_bytes() == b""
        if outcome == "acl_failure":
            raise PermissionError(password)

    def run(command, **kwargs):
        launched.append(command)
        path = Path(command[1].split("=", 1)[1])
        assert path == private_files[0]
        assert path.read_text(encoding="utf-8") == (
            '[client]\nuser="fixture #;\\"\\\\\\n\\tuser"\n'
            'password="fixture \\"quote\\" \\\\ slash\\n\\r\\t#;"\n'
        )
        assert command[0] == "fixture-mysqldump.exe"
        assert command[1].startswith("--defaults-extra-file=")
        assert "--no-tablespaces" in command and "--skip-triggers" in command
        assert "--routines" not in command and command[-1] == "qa_fixture"
        assert "MYSQL_PWD" not in kwargs["env"]
        assert user not in repr(command) and password not in repr(command)
        if outcome == "launch_failure":
            raise OSError(password)
        kwargs["stdout"].write(b"-- fixture empty schema\n")
        return subprocess.CompletedProcess(command, int(outcome == "dump_failure"), b"", password.encode())

    monkeypatch.setattr(module, "_restrict_defaults_file", restrict)
    monkeypatch.setattr(module.subprocess, "run", run)
    assert module.main() == int(outcome != "success")
    assert private_files and all(not path.exists() for path in private_files)
    assert bool(launched) is (outcome != "acl_failure")
    backups = list(tmp_path.glob("crc_ai_*.sql"))
    assert len(backups) == int(outcome == "success")
    assert user not in module.LOG_FILE.read_text(encoding="utf-8")
    assert password not in module.LOG_FILE.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name != "nt", reason="Windows batch branch execution")
@pytest.mark.parametrize("show_result,write_result,operation", [(0, 0, "set"), (1, 0, "add"),
                                                               (0, 1, "set"), (1, 1, "add")])
def test_client_firewall_scope_repairs_existing_rules_and_fails_closed(tmp_path, show_result, write_result, operation):
    import re

    source = (PROJECT_ROOT / "deploy_client" / "05_install_service.bat").read_text(encoding="utf-8")
    # Exercise only the actual firewall branch. Replace its OS-command boundary
    # with a local batch subroutine; no installer, netsh, account or ACL runs.
    block = source.split("rem firewall:", 1)[1].split('"%NSSM%" restart', 1)[0]
    block = "rem firewall:" + block
    block = re.sub(r"(?m)^(\s*)netsh\b", r"\1call :fake_netsh", block)
    assert not re.search(r"(?im)^\s*netsh\b", block)
    trace = tmp_path / "commands.txt"
    script = tmp_path / "firewall-branch.cmd"
    script.write_text(
        '@echo off\nsetlocal\ngoto main\n:fake_netsh\n>>"%TRACE%" echo %*\n'
        'if /i "%3"=="show" exit /b %SHOW_RESULT%\nexit /b %WRITE_RESULT%\n'
        ':firewallfail\nexit /b 1\n:main\n' + block + '\nexit /b 0\n', encoding="utf-8",
    )
    env = dict(os.environ, TRACE=str(trace), SHOW_RESULT=str(show_result), WRITE_RESULT=str(write_result))
    result = subprocess.run([os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(script)],
                            env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == int(bool(write_result)), result.stdout + result.stderr
    commands = trace.read_text(encoding="utf-8").splitlines()
    assert len(commands) == 2 and f"firewall {operation} rule" in commands[1]
    for setting in ("profile=domain,private", "remoteip=localsubnet", "enable=yes", "localport=8856"):
        assert setting in commands[1]
