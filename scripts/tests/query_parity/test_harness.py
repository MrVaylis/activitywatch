"""Tests for the parity harness itself (no aw-server needed)."""

import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from conftest import record_report
from servers import Server, python_server_cmd, rust_server_cmd

# Listens on --port and answers /api/0/info, but only after 1.5 s the first
# time (longer than Server.start's 1 s poll timeout), like a server that
# accepts connections before it's ready. Each request is counted in
# $HOME/requests (HOME is the server's tmpdir).
SLOW_SERVER = """
import os, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer

port = int(sys.argv[sys.argv.index("--port") + 1])
first = [True]

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        with open(os.path.join(os.environ["HOME"], "requests"), "a") as f:
            f.write("x")
        if first[0]:
            first[0] = False
            time.sleep(1.5)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"profile":"testing"}')

    def log_message(self, *args):
        pass

HTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


def test_start_retries_on_read_timeout():
    """A ReadTimeout while polling /api/0/info is retried, not raised"""
    server = Server("slow", [sys.executable, "-c", SLOW_SERVER], [])
    try:
        server.start(timeout=20)
        # The first poll timed out and start() polled again: without a retry
        # (or with a poll timeout above 1.5 s) there would be one request.
        requests = (server.tmpdir / "home" / "requests").read_text()
        assert len(requests) >= 2, (
            f"expected a retried poll, got {len(requests)} request(s)"
        )
    finally:
        server.stop()


def test_start_timeout_preserves_diagnostics_and_cleans_up():
    server = Server("timeout", [], [])
    server.log.write("synthetic startup diagnostics")
    with patch("servers.subprocess.Popen") as popen:
        popen.return_value.poll.return_value = None
        with pytest.raises(RuntimeError, match="synthetic startup diagnostics"):
            server.start(timeout=0)
        popen.return_value.terminate.assert_called_once()
        popen.return_value.wait.assert_called_once_with(10)
    assert server.log.closed
    assert not server.tmpdir.exists()
    assert "synthetic startup diagnostics" in server.logs()


def test_early_exit_preserves_diagnostics_and_cleans_up():
    server = Server("early", [], [])
    server.log.write("synthetic early exit")
    with patch("servers.subprocess.Popen") as popen:
        popen.return_value.poll.return_value = 1
        with pytest.raises(RuntimeError, match="synthetic early exit"):
            server.start()
        popen.return_value.terminate.assert_not_called()
    assert server.log.closed
    assert not server.tmpdir.exists()
    assert "synthetic early exit" in server.logs()


def test_isolated_environment_and_explicit_startup_arguments(monkeypatch):
    for name in ("AW_HOME", "AW_DATA_DIR", "AW_PATHS_FILE", "AW_PROFILE", "ROCKET_ADDRESS"):
        monkeypatch.setenv(name, "outside-test-root")
    server = Server("environment", [], [])
    try:
        env = server._env()
        assert env["AW_HOME"] == str(server.tmpdir)
        assert env["AW_PATHS_FILE"] == str(server.tmpdir / "paths.toml")
        assert env["AW_PROFILE"] == "testing"
        assert env["AW_ALLOW_EMPTY_DATA"] == "1"
        assert "AW_DATA_DIR" not in env
        assert "ROCKET_ADDRESS" not in env
        assert env["LOCALAPPDATA"] == str(server.tmpdir / "local")
        assert env["APPDATA"] == str(server.tmpdir / "roaming")
        assert (server.tmpdir / "paths.toml").read_text() == "[paths]\n"
        assert server.cmd == ["--profile", "testing", "--host", "127.0.0.1", "--port", str(server.port)]
        assert server.session.trust_env is False
    finally:
        server.stop()


def test_foreign_listener_is_never_contacted():
    server = Server("foreign", [], [])
    try:
        with patch.object(server, "_owns_listener", return_value=False):
            with patch.object(server.session, "request") as request:
                with pytest.raises(RuntimeError, match="owned loopback listener unavailable"):
                    server.create_bucket("fixture", "test", "fixture")
                request.assert_not_called()
    finally:
        server.stop()


def test_wrong_profile_fails_readiness_and_cleans_up():
    server = Server("wrong-profile", [], [])
    with patch("servers.subprocess.Popen") as popen:
        popen.return_value.poll.return_value = None
        with patch.object(server, "_owns_listener", return_value=True):
            with patch.object(server.session, "request") as request:
                request.return_value.status_code = 200
                request.return_value.json.return_value = {"profile": "default"}
                with pytest.raises(RuntimeError, match="unexpected server profile"):
                    server.start(timeout=1)
                request.assert_called_once_with("GET", f"{server.url}/api/0/info", allow_redirects=False, timeout=1)
        assert popen.call_args.kwargs["stdin"] == subprocess.DEVNULL
        assert popen.call_args.kwargs["creationflags"] == (subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        popen.return_value.terminate.assert_called_once()
    assert not server.tmpdir.exists()


def test_quoted_command_and_platform_binary(monkeypatch, tmp_path):
    python_path = str(tmp_path / "python path" / "python")
    monkeypatch.setenv("AW_PARITY_PYTHON_SERVER", f'"{python_path}" -m aw_server')
    assert python_server_cmd() == [python_path, "-m", "aw_server"]
    monkeypatch.delenv("AW_PARITY_RUST_SERVER", raising=False)
    monkeypatch.setenv("CARGO_TARGET_DIR", str(tmp_path))
    executable = tmp_path / "release" / ("aw-server.exe" if os.name == "nt" else "aw-server")
    executable.parent.mkdir()
    executable.touch()
    assert rust_server_cmd() == [str(executable)]


def _report(when, outcome, nodeid):
    return SimpleNamespace(
        when=when,
        nodeid=nodeid,
        skipped=outcome == "skipped",
        failed=outcome == "failed",
    )


def test_record_report_ignores_skipped_calls():
    t = "scripts/tests/query_parity/test_query_parity.py::test_parity"
    ran, failed = [], []
    record_report(_report("call", "passed", f"{t}[a]"), ran, failed)
    record_report(_report("call", "failed", f"{t}[b]"), ran, failed)
    # pytest.skip() inside the test body: a call-phase report with skipped=True
    record_report(_report("call", "skipped", f"{t}[c]"), ran, failed)
    record_report(_report("setup", "failed", f"{t}[d]"), ran, failed)
    # A failing parametrized test elsewhere isn't a parity case
    helper = "scripts/tests/query_parity/test_attribute.py::test_refuses[missing]"
    record_report(_report("call", "failed", helper), ran, failed)
    assert ran == ["a", "b"]
    assert failed == ["b"]


def test_heartbeat_and_event_helpers_use_the_collection_endpoints():
    """The differential suite must exercise heartbeat ingestion, not insert_events."""
    calls = []

    class Session:
        def request(self, method, url, **kwargs):
            calls.append((method.lower(), url, kwargs))
            return SimpleNamespace(ok=True, status_code=200, text="ok", json=lambda: [])

        def close(self):
            pass

    server = Server("helper", [], [])
    server.session = Session()
    event = {"timestamp": "2026-01-05T09:00:00+00:00", "duration": 0, "data": {}}
    try:
        with patch.object(server, "_owns_listener", return_value=True):
            server.heartbeat("bucket", event, 10)
            assert server.events("bucket") == []
        method, url, kwargs = calls[0]
        assert method == "post"
        assert url == f"{server.url}/api/0/buckets/bucket/heartbeat"
        assert kwargs["params"] == {"pulsetime": 10}
        assert kwargs["json"] == event
        assert kwargs["allow_redirects"] is False
        assert calls[1][0:2] == ("get", f"{server.url}/api/0/buckets/bucket/events")
        assert calls[1][2]["params"] == {"limit": -1}
    finally:
        server.stop()
