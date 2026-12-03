"""Start aw-server (Python) and aw-server-rust as throwaway test instances.

Both servers run with an explicit testing profile and isolated storage roots.
Only their own loopback listeners receive synthetic test requests.
"""

import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional

import requests

REPO_ROOT = Path(__file__).resolve().parents[3]
RESERVED_PORTS = {5600, 5666, 5667}
REQUEST_TIMEOUT = 60  # seconds, so a stuck server fails the run instead of hanging it


def free_port() -> int:
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in RESERVED_PORTS:
            return port


def split_command(command: str) -> List[str]:
    if os.name != "nt":
        return shlex.split(command)

    # Windows quoting differs from POSIX, especially for paths with spaces.
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL
    count = ctypes.c_int()
    argv = shell32.CommandLineToArgvW(command, ctypes.byref(count))
    if not argv:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return [argv[index] for index in range(count.value)]
    finally:
        kernel32.LocalFree(ctypes.cast(argv, wintypes.HLOCAL))


def python_server_cmd() -> Optional[List[str]]:
    """Command for the Python aw-server, or None if it is not importable."""
    env_cmd = os.environ.get("AW_PARITY_PYTHON_SERVER")
    if env_cmd:
        return split_command(env_cmd)
    try:
        import aw_server  # noqa: F401
    except ImportError:
        return None
    return [sys.executable, "-m", "aw_server"]


def rust_server_cmd() -> Optional[List[str]]:
    """Command for aw-server-rust, or None if no binary is found."""
    env_bin = os.environ.get("AW_PARITY_RUST_SERVER")
    candidates = [Path(env_bin)] if env_bin else []
    target = Path(
        os.environ.get("CARGO_TARGET_DIR", REPO_ROOT / "aw-server-rust" / "target")
    )
    executable = "aw-server.exe" if os.name == "nt" else "aw-server"
    candidates += [target / "release" / executable, target / "debug" / executable]
    for c in candidates:
        if c.is_file():
            return [str(c)]
    return None


class Server:
    def __init__(self, name: str, cmd: List[str], extra_args: List[str]):
        self.name = name
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.tmpdir = Path(tempfile.mkdtemp(prefix=f"aw-parity-{name}-"))
        self.cmd = (
            cmd
            + ["--profile", "testing", "--host", "127.0.0.1", "--port", str(self.port)]
            + [a.format(tmp=self.tmpdir) for a in extra_args]
        )
        self.log = open(self.tmpdir / "server.log", "w+")
        self._closed_logs: Optional[str] = None
        self.proc: Optional[subprocess.Popen] = None
        self.session = requests.Session()
        self.session.trust_env = False

    def _env(self) -> Dict[str, str]:
        env = {
            key: value for key, value in os.environ.items()
            if not key.upper().startswith(("AW_", "ROCKET_"))
        }
        paths = self.tmpdir / "paths.toml"
        paths.write_text("[paths]\n", encoding="utf-8")
        for folder in ("home", "roaming", "local", "temp"):
            (self.tmpdir / folder).mkdir(exist_ok=True)
        env.update({
            "AW_HOME": str(self.tmpdir),
            "AW_PATHS_FILE": str(paths),
            "AW_PROFILE": "testing",
            "AW_ALLOW_EMPTY_DATA": "1",
            "HOME": str(self.tmpdir / "home"),
            "USERPROFILE": str(self.tmpdir / "home"),
            "APPDATA": str(self.tmpdir / "roaming"),
            "LOCALAPPDATA": str(self.tmpdir / "local"),
            "TEMP": str(self.tmpdir / "temp"),
            "TMP": str(self.tmpdir / "temp"),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        for var in (
            "XDG_DATA_HOME",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "XDG_STATE_HOME",
        ):
            env[var] = str(self.tmpdir / var.lower())
        return env

    def _owns_listener(self) -> bool:
        # Fail closed when process ownership cannot be established; a free
        # ephemeral port can be taken between allocation and server startup.
        import psutil

        if self.proc is None or self.proc.poll() is not None:
            return False
        try:
            process = psutil.Process(self.proc.pid)
            listeners = [
                connection.laddr for connection in process.net_connections(kind="tcp4")
                if connection.status == psutil.CONN_LISTEN
                and connection.laddr.port == self.port
            ]
            return (
                listeners == [("127.0.0.1", self.port)]
                and process.is_running()
                and self.proc.poll() is None
            )
        except psutil.Error:
            return False

    def _request(self, method: str, path: str, **kwargs):
        if not self._owns_listener():
            raise RuntimeError(f"{self.name}: owned loopback listener unavailable")
        response = self.session.request(
            method, self.url + path, allow_redirects=False, **kwargs
        )
        if not self._owns_listener():
            raise RuntimeError(f"{self.name}: owned loopback listener lost during request")
        return response

    def start(self, timeout: float = 60) -> None:
        assert self.port not in RESERVED_PORTS
        try:
            self.proc = subprocess.Popen(
                self.cmd, stdin=subprocess.DEVNULL, stdout=self.log,
                stderr=subprocess.STDOUT, env=self._env(),
                cwd=self.tmpdir,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"{self.name} exited early:\n{self.logs()}")
                try:
                    if self._owns_listener():
                        response = self._request("GET", "/api/0/info", timeout=1)
                        if response.status_code == 200:
                            info = response.json()
                            if not isinstance(info, dict) or info.get("profile") != "testing":
                                raise RuntimeError(f"{self.name}: unexpected server profile")
                            return
                except requests.RequestException:
                    # Not listening yet, or accepted the connection but didn't
                    # answer within the poll timeout (ReadTimeout is not a
                    # ConnectionError): retry until the deadline.
                    pass
                time.sleep(0.2)
            raise RuntimeError(
                f"{self.name} did not start within {timeout}s:\n{self.logs()}"
            )
        except BaseException:
            # Снимок журнала сделан до закрытия файла и удаления каталога.
            self.stop()
            raise

    def logs(self) -> str:
        if self.log.closed:
            return self._closed_logs or ""
        self.log.flush()
        return (self.tmpdir / "server.log").read_text(errors="replace")[-5000:]

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        try:
            if not self.log.closed:
                self._closed_logs = self.logs()
        finally:
            self.session.close()
            self.log.close()
            shutil.rmtree(self.tmpdir, ignore_errors=True)

    # --- API helpers ---

    def create_bucket(self, bucket_id: str, btype: str, hostname: str) -> None:
        r = self._request(
            "POST", f"/api/0/buckets/{bucket_id}",
            json={"client": "aw-query-parity", "type": btype, "hostname": hostname},
            timeout=REQUEST_TIMEOUT,
        )
        assert r.status_code in (200, 201, 304), (
            f"{self.name}: {r.status_code} {r.text}"
        )

    def insert_events(self, bucket_id: str, events: List[dict]) -> None:
        if not events:
            return
        r = self._request(
            "POST", f"/api/0/buckets/{bucket_id}/events",
            json=events,
            timeout=REQUEST_TIMEOUT,
        )
        assert 200 <= r.status_code < 300, f"{self.name}: {r.status_code} {r.text}"

    def heartbeat(self, bucket_id: str, event: dict, pulsetime: float) -> None:
        r = self._request(
            "POST", f"/api/0/buckets/{bucket_id}/heartbeat",
            params={"pulsetime": pulsetime},
            json=event,
            timeout=REQUEST_TIMEOUT,
        )
        assert 200 <= r.status_code < 300, f"{self.name}: {r.status_code} {r.text}"

    def events(self, bucket_id: str) -> List[dict]:
        r = self._request(
            "GET", f"/api/0/buckets/{bucket_id}/events",
            params={"limit": -1},
            timeout=REQUEST_TIMEOUT,
        )
        assert 200 <= r.status_code < 300, f"{self.name}: {r.status_code} {r.text}"
        return r.json()

    def query(self, query: str, period: str):
        """Run a query. Returns the result, or {"__error__": status} on failure."""
        r = self._request(
            "POST", "/api/0/query/",
            json={"query": [query], "timeperiods": [period]},
            timeout=REQUEST_TIMEOUT,
        )
        if not 200 <= r.status_code < 300:
            return {"__error__": r.status_code, "__message__": r.text[:500]}
        return r.json()[0]
