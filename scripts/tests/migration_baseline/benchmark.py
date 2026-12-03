"""Ограниченный Windows benchmark исходного Python engine на синтетических данных."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import statistics
import subprocess
import sys
import threading
import time

from sample_windows import ProcessTree, sample_row, utc_now


REPO = Path(__file__).resolve().parents[3]
MIB = 1024 ** 2
PROFILE = "m0-baseline"
DATABASE = "peewee-sqlite.v2.db"
FIXTURE = REPO / "scripts/tests/migration_fixtures/generate.py"
WINDOW = "synthetic-currentwindow-0"
INSERT = "synthetic-benchmark-insert"
HEARTBEAT = "synthetic-benchmark-window"
AFK = "synthetic-benchmark-afk"
START = datetime(2025, 2, 1, tzinfo=timezone.utc)
PERIODS = {
    "7d": "2024-10-27T00:00:00+00:00/2024-11-03T00:00:00+00:00",
    "365d": "2024-02-01T00:00:00+00:00/2025-01-31T00:00:00+00:00",
}
SOURCE_MODULES = ("aw-core", "aw-client", "aw-server")
DEFAULT_MAX_RESPONSE = 32 * MIB


def write_json(path, value):
    temporary = path.with_name(path.name + ".part")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def digest_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_info():
    def git(path, *args):
        return subprocess.check_output(["git", "-C", str(path), *args], text=True, timeout=10).strip()

    return {
        "root_sha": git(REPO, "rev-parse", "HEAD"),
        "modules": {name: {"sha": git(REPO / name, "rev-parse", "HEAD"),
                           "dirty": bool(git(REPO / name, "status", "--porcelain"))}
                    for name in SOURCE_MODULES},
        "harness_sha256": digest_file(Path(__file__)),
        "sampler_sha256": digest_file(Path(__file__).with_name("sample_windows.py")),
        "generator_sha256": digest_file(FIXTURE),
    }


def isolated_env(root):
    # Пути задаются до импорта aw_core, включая явный локальный paths.toml.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("AW_")}
    root.mkdir(exist_ok=False)
    paths = root / "paths.toml"
    paths.write_text("[paths]\n", encoding="utf-8")
    for folder in ("home", "local", "roaming", "temp"):
        (root / folder).mkdir()
    env.update({"AW_HOME": str(root), "AW_PATHS_FILE": str(paths), "AW_PROFILE": PROFILE,
                "AW_ALLOW_EMPTY_DATA": "1", "HOME": str(root / "home"),
                "USERPROFILE": str(root / "home"), "APPDATA": str(root / "roaming"),
                "LOCALAPPDATA": str(root / "local"), "TEMP": str(root / "temp"),
                "TMP": str(root / "temp"), "PYTHONDONTWRITEBYTECODE": "1"})
    for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
        env[name] = str(root / name.lower())
    return env


def db_path(root):
    return root / "data" / "profiles" / PROFILE / "aw-server" / DATABASE


def event(ordinal, data):
    return {"timestamp": (START + timedelta(seconds=ordinal)).isoformat(), "duration": 0.25, "data": data}


def event_key(value):
    timestamp = datetime.fromisoformat(value["timestamp"].replace("Z", "+00:00"))
    timestamp = (timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None
                 else timestamp.astimezone(timezone.utc))
    # Match aw_core.models._timestamp_parse, which intentionally stores milliseconds.
    timestamp = timestamp.replace(microsecond=(timestamp.microsecond // 1000) * 1000)
    return json.dumps([timestamp.isoformat(), float(value["duration"]), value["data"]],
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def semantic_events(values):
    return Counter(event_key(value) for value in values)


def export_signature(value):
    result = {}
    for key, bucket in value["buckets"].items():
        events = semantic_events(bucket["events"])
        digest = hashlib.sha256()
        for item, count in sorted(events.items()):
            digest.update(json.dumps([item, count], ensure_ascii=False).encode("utf-8") + b"\n")
        result[key] = {"count": sum(events.values()), "events_sha256": digest.hexdigest(),
                       "metadata": {name: bucket.get(name) for name in ("id", "type", "client", "hostname", "data")}}
    return result


def summary(values):
    ordered = sorted(values)
    if not ordered:
        return {"n": 0}
    # Nearest rank; малая выборка не считается подтверждением p95 gate.
    result = {"n": len(ordered), "min": ordered[0], "p50": ordered[math.ceil(0.50 * len(ordered)) - 1],
              "median": statistics.median(ordered), "mean": statistics.fmean(ordered), "max": ordered[-1],
              "p95": ordered[math.ceil(0.95 * len(ordered)) - 1]}
    if len(ordered) >= 100:
        result["p99"] = ordered[math.ceil(0.99 * len(ordered)) - 1]
    return result


def disk_bytes(root):
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def canonical_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def sqlite_semantic_sha256(path, bucket_ids=None, normalize_milliseconds=False):
    selected = set(bucket_ids) if bucket_ids is not None else None
    digest = hashlib.sha256()
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as connection:
        buckets = connection.execute(
            "SELECT key,id,name,type,client,hostname,created,datastr FROM bucketmodel ORDER BY key"
        )
        for row in buckets:
            key, bucket_id, name, kind, client, hostname, created, data = row
            if selected is not None and bucket_id not in selected:
                continue
            bucket = {"id": bucket_id, "name": name, "type": kind, "client": client,
                      "hostname": hostname, "created": str(created).replace(" ", "T", 1),
                      "data": json.loads(data)}
            digest.update(canonical_json(bucket) + b"\n")
            events = connection.execute(
                "SELECT timestamp,duration,datastr FROM eventmodel WHERE bucket_id=? ORDER BY id",
                (key,),
            )
            for timestamp, duration, payload in events:
                parsed = datetime.fromisoformat(str(timestamp).replace(" ", "T", 1))
                parsed = (parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None
                          else parsed.astimezone(timezone.utc))
                if normalize_milliseconds:
                    parsed = parsed.replace(microsecond=(parsed.microsecond // 1000) * 1000)
                event_value = {"timestamp": parsed.isoformat(),
                               "duration": float(duration), "data": json.loads(payload)}
                digest.update(canonical_json(event_value) + b"\n")
    return digest.hexdigest()


class Server:
    def __init__(self, root, fixture, deadline, private_limit, working_set_limit, disk_limit,
                 run_root, psutil_module, requests_module, max_response_bytes=DEFAULT_MAX_RESPONSE,
                 request_timeout_seconds=30):
        self.root, self.fixture, self.deadline = root, fixture, deadline
        self.private_limit = private_limit
        self.working_set_limit = working_set_limit
        self.disk_limit, self.run_root = disk_limit, run_root
        self.psutil, self.requests = psutil_module, requests_module
        self.max_response_bytes = max_response_bytes
        self.request_timeout_seconds = request_timeout_seconds
        self.proc = None
        self.tree = None
        self.owned = {}
        self.sessions = []
        self.sessions_lock = threading.Lock()
        self.session_local = threading.local()
        self.stop_monitor = threading.Event()
        self.monitor_error = None
        self.phase = "startup"
        self.records = []
        self.samples = []
        self.cleanup_ok = False
        self.url = None

    def processes(self):
        if self.proc is None or self.proc.poll() is not None:
            raise RuntimeError("owned server exited")
        root = self.tree.roots[0]
        processes = [root, *root.children(recursive=True)]
        for proc in processes:
            self.owned[(proc.pid, proc.create_time())] = proc
        return processes

    def session(self):
        session = getattr(self.session_local, "value", None)
        if session is None:
            session = self.requests.Session()
            session.trust_env = False
            self.session_local.value = session
            with self.sessions_lock:
                self.sessions.append(session)
        return session

    def check(self):
        if self.monitor_error:
            raise RuntimeError(self.monitor_error)
        if time.monotonic() >= self.deadline:
            raise TimeoutError("benchmark deadline")
        if self.proc.poll() is not None:
            raise RuntimeError("owned server exited")

    def monitor(self):
        previous = None
        previous_phase = None
        started = time.monotonic()
        try:
            while not self.stop_monitor.is_set():
                self.check()
                phase = self.phase
                current = self.tree.collect(started)
                processes = self.processes()
                if current.private_bytes > self.private_limit:
                    raise RuntimeError("server Private Bytes limit exceeded")
                if current.working_set_bytes > self.working_set_limit:
                    raise RuntimeError("server Working Set limit exceeded")
                if disk_bytes(self.run_root) > self.disk_limit or shutil.disk_usage(self.run_root).free < 64 * MIB:
                    raise RuntimeError("disk budget exceeded")
                row = sample_row(current, previous if phase == previous_phase else None,
                                 self.psutil.cpu_count(logical=True))
                row.update(phase=phase, threads=sum(proc.num_threads() for proc in processes))
                self.samples.append(row)
                previous, previous_phase = current, phase
                self.stop_monitor.wait(max(0, started + len(self.samples) - time.monotonic()))
        except Exception as error:
            self.monitor_error = f"monitor: {type(error).__name__}: {error}"
            # Остановить только процессы, чья identity получена из собственного Popen.
            for proc in list(self.owned.values())[::-1]:
                try:
                    if proc.is_running():
                        proc.terminate()
                except self.psutil.NoSuchProcess:
                    pass

    def __enter__(self):
        env = isolated_env(self.root)
        target = db_path(self.root)
        if self.fixture is not None:
            target.parent.mkdir(parents=True)
            shutil.copyfile(self.fixture, target)
            if digest_file(target) != digest_file(self.fixture):
                raise RuntimeError("fixture copy hash mismatch")
        # -I исключает наследуемый PYTHONPATH, -B исключает запись bytecode в исходники.
        paths = [str(REPO / name) for name in SOURCE_MODULES]
        bootstrap = (
            "import sys,os,runpy; from pathlib import Path; "
            f"sys.path[:0]={paths!r}; "
            "from aw_core import dirs; "
            f"expected=Path({str(self.root)!r}); "
            "assert all(Path(getter()).resolve().is_relative_to(expected) for getter in "
            "(dirs.get_data_dir,dirs.get_config_dir,dirs.get_cache_dir,dirs.get_log_dir)); "
            "import aw_server,aw_core; "
            f"assert Path(aw_server.__file__).is_relative_to(Path({paths[2]!r})); "
            f"assert Path(aw_core.__file__).is_relative_to(Path({paths[0]!r})); "
            "runpy.run_module('aw_server',run_name='__main__')"
        )
        self.command = [sys.executable, "-I", "-B", "-c", bootstrap, "--profile", PROFILE,
                        "--host", "127.0.0.1", "--port", "0", "--storage", "peewee"]
        self.log = (self.root / "server-console.log").open("xb")
        self.started = time.monotonic()
        try:
            self.proc = subprocess.Popen(
                self.command, cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                stdout=self.log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            self.tree = ProcessTree(self.psutil, [self.proc.pid])
            self.processes()
            self.thread = threading.Thread(target=self.monitor, name="baseline-monitor", daemon=True)
            self.thread.start()
            end = min(self.deadline, self.started + 30)
            while time.monotonic() < end:
                self.check()
                listeners = {conn.laddr for proc in self.processes() for conn in proc.net_connections(kind="tcp")
                             if conn.status == self.psutil.CONN_LISTEN}
                if listeners:
                    if len(listeners) != 1:
                        raise RuntimeError("unexpected listener count")
                    address, port = next(iter(listeners))
                    if address != "127.0.0.1" or port in (5600, 5666, 5667):
                        raise RuntimeError("unsafe listener")
                    self.url = f"http://127.0.0.1:{port}"
                    self.request("startup", "GET", "/info")
                    if not target.is_file():
                        raise RuntimeError("database missing from isolated root")
                    self.startup_seconds = time.monotonic() - self.started
                    return self
                time.sleep(0.05)
            raise TimeoutError("server startup timeout")
        except BaseException:
            self.close()
            raise

    def request(self, label, method, route, **kwargs):
        self.check()
        started = time.monotonic()
        status, size, value = None, 0, None
        expected = kwargs.pop("expected", 200)
        try:
            # Не использовать proxy, netrc, redirect или URL пользователя.
            with self.session().request(method, self.url + "/api/0" + route,
                                        timeout=(2, self.request_timeout_seconds),
                                        allow_redirects=False, stream=True, **kwargs) as response:
                status = response.status_code
                body = bytearray()
                for chunk in response.iter_content(65536):
                    self.check()
                    size += len(chunk)
                    if size > self.max_response_bytes:
                        raise RuntimeError("response byte limit exceeded")
                    body.extend(chunk)
                elapsed = time.monotonic() - started
                if status != expected:
                    raise RuntimeError(f"{label}: unexpected HTTP {status}")
                value = json.loads(body) if body else None
            return value
        finally:
            self.records.append({"phase": self.phase, "case": label, "method": method, "status": status,
                                 "expected_status": expected, "bytes": size,
                                 "seconds": locals().get("elapsed", time.monotonic() - started),
                                 "rows": len(value) if isinstance(value, list) else None})

    def pause(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.check()
            time.sleep(min(0.1, max(0, end - time.monotonic())))

    def close(self):
        self.stop_monitor.set()
        if hasattr(self, "thread"):
            self.thread.join(timeout=5)
        if self.proc is not None:
            # Не искать процессы глобально и не завершать процессы по имени/порту.
            if self.proc.poll() is None:
                try:
                    self.processes()
                except (RuntimeError, self.psutil.NoSuchProcess):
                    pass
            for proc in list(self.owned.values())[::-1]:
                try:
                    if proc.is_running():
                        proc.terminate()
                except self.psutil.NoSuchProcess:
                    pass
            _, alive = self.psutil.wait_procs(list(self.owned.values()), timeout=5)
            for proc in alive:
                if proc.is_running():
                    proc.kill()
            _, alive = self.psutil.wait_procs(alive, timeout=5)
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=5)
            self.cleanup_ok = not alive and not (hasattr(self, "thread") and self.thread.is_alive())
        for session in self.sessions:
            session.close()
        self.log.close()
        write_json(self.root / "requests.json", self.records)
        if self.samples:
            with (self.root / "samples.csv").open("x", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(self.samples[0]))
                writer.writeheader()
                writer.writerows(self.samples)
        write_json(self.root / "process.json", {"command": self.command, "owned_identities": list(self.owned),
                   "listener": self.url, "startup_seconds": getattr(self, "startup_seconds", None),
                   "cleanup_ok": self.cleanup_ok, "monitor_error": self.monitor_error})

    def __exit__(self, *_):
        self.close()
        if not self.cleanup_ok or self.monitor_error:
            raise RuntimeError(self.monitor_error or "owned process cleanup incomplete")


def query(server, period, label, cache=True):
    value = server.request(label, "POST", "/query/", json={"query": [f'RETURN = sum_durations(query_bucket("{WINDOW}"));'],
                           "timeperiods": [PERIODS[period]], "cache": cache})
    if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], (float, int)) or not math.isfinite(value[0]):
        raise RuntimeError("unexpected query result")
    return value[0]


def create_bucket(server, name, kind):
    server.request("create-bucket", "POST", f"/buckets/{name}",
                   json={"type": kind, "client": "m0-baseline", "hostname": "synthetic.invalid"})


def run_workload(server, args, manifest):
    server.phase = "correctness-before"
    for bucket in manifest["buckets"]:
        name = bucket["id"]
        count = server.request("fixture-count", "GET", f"/buckets/{name}/events/count")
        if count != bucket["events"]:
            raise RuntimeError("fixture count mismatch")
    server.phase = "idle-warmup"
    server.pause(args.warmup)
    server.phase = "idle"
    server.pause(args.seconds + 1)
    results = {}
    for period in PERIODS:
        server.phase = "query-first-use"
        first = query(server, period, f"{period}-first")
        server.phase = "query-cache-bypass"
        for _ in range(args.uncached_queries):
            if not math.isclose(query(server, period, f"{period}-cache-bypass", False), first,
                                rel_tol=1e-10, abs_tol=1e-10):
                raise RuntimeError("cached/uncached query mismatch")
        server.phase = "query-warm"
        for _ in range(args.queries):
            if query(server, period, f"{period}-warm") != first:
                raise RuntimeError("warm query result drift")
        results[period] = first

    server.phase = "setup"
    for bucket, kind in ((INSERT, "synthetic.custom"), (HEARTBEAT, "currentwindow"), (AFK, "afkstatus")):
        create_bucket(server, bucket, kind)
    server.phase = "scripted-activity"
    heartbeat_expected = {HEARTBEAT: [], AFK: []}
    activity_start = time.monotonic()
    for index in range(args.seconds):
        server.pause(max(0, activity_start + index - time.monotonic()))
        state = (index // 10) % 4
        value = event(index, {"app": f"SyntheticApp{state % 2}",
                              "title": f"Synthetic window {state}", "sample": index})
        heartbeat_expected[HEARTBEAT].append(value)
        server.request("window-heartbeat", "POST", f"/buckets/{HEARTBEAT}/heartbeat?pulsetime=2", json=value)
        if index % 5 == 0:
            value = event(index, {"status": "afk" if (index // 60) % 2 == 0 else "not-afk",
                                  "sample": index // 5})
            heartbeat_expected[AFK].append(value)
            server.request("afk-heartbeat", "POST", f"/buckets/{AFK}/heartbeat?pulsetime=6", json=value)
    server.pause(max(0, activity_start + args.seconds - time.monotonic()))

    expected = []

    burst = {}
    for rate in (1, 10, 100):
        server.phase = f"burst-{rate}rps"
        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=args.burst_concurrency) as pool:
            pending = []
            for ordinal in range(rate * args.burst_seconds):
                server.pause(max(0, started + ordinal / rate - time.monotonic()))
                value = event(len(expected), {"sequence": len(expected), "synthetic": True})
                expected.append(value)
                pending.append(pool.submit(server.request, "insert-event", "POST",
                                           f"/buckets/{INSERT}/events", json=[value]))
                if len(pending) >= args.burst_concurrency:
                    pending.pop(0).result()
            for future in pending:
                future.result()
        server.pause(max(0, started + args.burst_seconds - time.monotonic()))
        elapsed = time.monotonic() - started
        burst[str(rate)] = {"requests": rate * args.burst_seconds, "seconds": elapsed,
                            "achieved_rps": rate * args.burst_seconds / elapsed,
                            "concurrency": args.burst_concurrency}

    server.phase = "query-plus-ingest"
    def concurrent_queries(amount):
        for _ in range(amount):
            if query(server, "7d", "concurrent-query", False) != results["7d"]:
                raise RuntimeError("query result changed in unrelated bucket workload")

    query_workers = min(args.query_concurrency, args.queries)
    query_counts = [args.queries // query_workers + (index < args.queries % query_workers)
                    for index in range(query_workers)]
    ingest_count = args.concurrent_ingest_rps * args.concurrent_ingest_seconds
    ingest_started = time.monotonic()
    with ThreadPoolExecutor(max_workers=query_workers) as pool:
        futures = [pool.submit(concurrent_queries, amount) for amount in query_counts]
        for ordinal in range(ingest_count):
            server.pause(max(0, ingest_started + ordinal / args.concurrent_ingest_rps - time.monotonic()))
            value = event(len(expected), {"sequence": len(expected), "synthetic": True})
            expected.append(value)
            server.request("concurrent-insert", "POST", f"/buckets/{INSERT}/events", json=[value])
        for future in futures:
            future.result()
    server.pause(max(0, ingest_started + args.concurrent_ingest_seconds - time.monotonic()))

    server.phase = "correctness-after"
    for bucket, expected_events in [(INSERT, expected), *heartbeat_expected.items()]:
        actual = server.request("event-readback", "GET", f"/buckets/{bucket}/events?limit=-1")
        if semantic_events(actual) != semantic_events(expected_events):
            raise RuntimeError(f"semantic readback mismatch: {bucket}")
    for bucket in manifest["buckets"]:
        if server.request("fixture-count-after", "GET", f"/buckets/{bucket['id']}/events/count") != bucket["events"]:
            raise RuntimeError("fixture count changed")
    return {"queries": results, "inserted": len(expected),
            "heartbeats": {key: len(value) for key, value in heartbeat_expected.items()},
            "burst": burst, "query_concurrency": query_workers,
            "concurrent_ingest": {"rps": args.concurrent_ingest_rps,
                                  "seconds": args.concurrent_ingest_seconds,
                                  "requests": ingest_count},
            "semantic_readback": True}


def sqlite_check(root, expected_count, fixture_bucket_ids, fixture_semantic_sha256):
    path = db_path(root)
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as connection:
        integrity = connection.execute("PRAGMA integrity_check").fetchall()
        count = connection.execute("SELECT count(*) FROM eventmodel").fetchone()[0]
        page_count = connection.execute("PRAGMA page_count").fetchone()[0]
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        freelist_count = connection.execute("PRAGMA freelist_count").fetchone()[0]
        cache_size = connection.execute("PRAGMA cache_size").fetchone()[0]
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
    semantic_sha256 = sqlite_semantic_sha256(path, fixture_bucket_ids,
                                             normalize_milliseconds=True)
    if (integrity != [("ok",)] or count != expected_count
            or semantic_sha256 != fixture_semantic_sha256):
        raise RuntimeError("SQLite post-stop integrity/count/fixture semantic mismatch")
    wal_path = path.with_name(path.name + "-wal")
    return {"integrity_check": "ok", "events": count, "database_bytes": path.stat().st_size,
            "page_count": page_count, "page_size": page_size, "freelist_count": freelist_count,
            "cache_size_pages": cache_size, "journal_mode": journal_mode,
            "wal_bytes": wal_path.stat().st_size if wal_path.is_file() else 0,
            "fixture_semantic_sha256": semantic_sha256}


def aggregate(server):
    requests_by_case = defaultdict(list)
    for row in server.records:
        requests_by_case[row["case"]].append(row["seconds"] * 1000)
    phases = defaultdict(list)
    for row in server.samples:
        phases[row["phase"]].append(row)
    resources = {phase: {key: summary([row[key] for row in rows if row[key] is not None])
                         for key in ("private_bytes", "working_set_bytes", "cpu_pct_core", "cpu_pct_machine", "process_count", "threads")}
                 for phase, rows in phases.items()}
    return {"latency_ms": {case: summary(values) for case, values in requests_by_case.items()},
            "resources": resources, "requests": len(server.records),
            "response_bytes": sum(row["bytes"] for row in server.records),
            "response_rows": sum(row["rows"] or 0 for row in server.records),
            "unexpected_statuses": sum(row["status"] != row["expected_status"] for row in server.records),
            "cleanup_ok": server.cleanup_ok}


def package_versions():
    names = ("psutil", "requests", "flask", "flask-restx", "flask-cors", "werkzeug",
             "peewee", "platformdirs", "tomlkit")
    versions = {}
    for name in names:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def write_artifact_manifest(root):
    files = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name == "artifacts.json" or path.name.endswith(".part"):
            continue
        files.append({"path": path.relative_to(root).as_posix(),
                      "bytes": path.stat().st_size, "sha256": digest_file(path)})
    write_json(root / "artifacts.json", {"schema_version": 1, "files": files})


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--size", choices=("smoke", "small", "medium", "large"), default="smoke")
    parser.add_argument("--fixture-scenario", choices=("mixed", "dst", "overlap", "arbitrary", "privacy"),
                        default="mixed")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--runs", type=int, choices=(1, 2, 3), default=3)
    parser.add_argument("--startup-runs", type=int, choices=range(0, 101), default=0, metavar="0..100")
    parser.add_argument("--seconds", type=int, choices=range(1, 1801), default=6, metavar="1..1800",
                        help="idle and scripted-activity duration per run")
    parser.add_argument("--warmup", type=int, choices=range(0, 301), default=2, metavar="0..300")
    parser.add_argument("--queries", type=int, choices=range(1, 301), default=6, metavar="1..300")
    parser.add_argument("--uncached-queries", type=int, choices=range(0, 101), default=1, metavar="0..100")
    parser.add_argument("--burst-seconds", type=int, choices=range(1, 61), default=1, metavar="1..60")
    parser.add_argument("--burst-concurrency", type=int, choices=(1, 4, 16), default=1)
    parser.add_argument("--query-concurrency", type=int, choices=(1, 4), default=1)
    parser.add_argument("--concurrent-ingest-rps", type=int, choices=(1, 10), default=1)
    parser.add_argument("--concurrent-ingest-seconds", type=int, choices=range(1, 61), default=1,
                        metavar="1..60")
    parser.add_argument("--max-seconds", type=int, choices=range(30, 86401), default=180,
                        metavar="30..86400")
    parser.add_argument("--max-private-mib", type=int, choices=(256, 512, 768, 1024, 2048), default=512)
    parser.add_argument("--max-working-set-mib", type=int, choices=(512, 1024, 2048, 4096), default=1024)
    parser.add_argument("--max-disk-mib", type=int,
                        choices=(512, 1024, 2048, 4096, 8192, 16384, 32768), default=512)
    parser.add_argument("--max-response-mib", type=int, choices=(32, 64, 128, 256, 512), default=32)
    parser.add_argument("--request-timeout-seconds", type=int, choices=(10, 30, 60, 120, 300), default=30)
    parser.add_argument("--import-export", action="store_true")
    parser.add_argument("--confirm-synthetic", required=True, action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if platform.system() != "Windows":
        raise SystemExit("Windows process counters required")
    try:
        import psutil
        import requests
    except ImportError as error:
        raise SystemExit(f"Missing benchmark runtime dependency: {error.name}") from None
    output = args.output.resolve()
    if output == REPO or REPO in output.parents or not output.parent.is_dir():
        raise SystemExit("new output directory outside repository required")
    if not 0 <= args.seed < 2**64:
        raise SystemExit("seed outside supported range")
    output.mkdir(exist_ok=False)
    started = time.monotonic()
    deadline = started + args.max_seconds
    private_limit = args.max_private_mib * MIB
    working_set_limit = args.max_working_set_mib * MIB
    disk_limit = args.max_disk_mib * MIB
    max_response_bytes = args.max_response_mib * MIB
    report = {"status": "INCOMPLETE", "classification": "exploratory", "started_utc": utc_now(),
              "gate_statuses": {f"G{index}": "NOT_RUN" for index in range(10)},
              "command": [sys.executable, *sys.argv],
              "options": {key: str(value) if isinstance(value, Path) else value
                          for key, value in vars(args).items()},
              "runs": [], "startup_runs": [], "startup_summary": "NOT_RUN",
              "import_export": "NOT_RUN", "component_checks": []}
    try:
        disk = shutil.disk_usage(output)
        report.update(source=source_info(), environment={
            "platform": platform.platform(), "architecture": platform.machine(),
            "processor": platform.processor(), "python": platform.python_version(),
            "physical_cpus": psutil.cpu_count(logical=False),
            "logical_cpus": psutil.cpu_count(logical=True),
            "ram_bytes": psutil.virtual_memory().total, "volume": output.anchor,
            "volume_total_bytes": disk.total, "volume_free_bytes_at_start": disk.free,
            "os_cache": "uncontrolled", "antivirus": "not_captured",
            "background_load": "not_captured", "storage_device": "not_captured",
            "watchers": "not_started", "ui": "closed", "packages": package_versions()})

        for index in range(args.startup_runs):
            server = Server(output / f"startup-{index + 1}", None, deadline, private_limit,
                            working_set_limit, disk_limit, output, psutil, requests,
                            max_response_bytes, args.request_timeout_seconds)
            with server:
                startup_seconds = server.startup_seconds
            report["startup_runs"].append({"run": index + 1, "startup_seconds": startup_seconds,
                                           **aggregate(server)})
            write_json(output / "report.json", report)
        if args.startup_runs:
            report["startup_summary"] = summary(
                [row["startup_seconds"] for row in report["startup_runs"]])
            report["component_checks"].append({"id": "startup-process-readiness",
                                               "status": "PASS",
                                               "samples": args.startup_runs})

        fixture_dir = output / "fixture"
        command = [sys.executable, "-I", "-B", str(FIXTURE), "--output", str(fixture_dir), "--size", args.size,
                   "--seed", str(args.seed), "--scenario", args.fixture_scenario, "--schema", "peewee",
                   "--max-bytes", str(disk_limit * 4 // 5),
                   "--max-seconds", str(min(3600, args.max_seconds))]
        report["fixture_command"] = command
        subprocess.run(command, check=True,
                       timeout=min(3605, max(1, deadline - time.monotonic())))
        manifest = json.loads((fixture_dir / "manifest.json").read_text(encoding="utf-8"))
        if (not manifest["synthetic_only"] or manifest["seed"] != args.seed
                or manifest["scenario"] != args.fixture_scenario):
            raise RuntimeError("non-synthetic fixture")
        for item in manifest["files"]:
            artifact_path = (fixture_dir / item["path"]).resolve()
            if (not artifact_path.is_relative_to(fixture_dir.resolve())
                    or not artifact_path.is_file()
                    or digest_file(artifact_path) != item["sha256"]):
                raise RuntimeError("fixture hash mismatch")
        fixture_bucket_ids = [bucket["id"] for bucket in manifest["buckets"]]
        fixture_raw_semantic_sha256 = sqlite_semantic_sha256(
            fixture_dir / "peewee.sqlite", fixture_bucket_ids)
        if fixture_raw_semantic_sha256 != manifest["semantic_sha256"]:
            raise RuntimeError("fixture SQLite semantic hash mismatch")
        fixture_semantic_sha256 = sqlite_semantic_sha256(
            fixture_dir / "peewee.sqlite", fixture_bucket_ids, normalize_milliseconds=True)
        report["fixture"] = manifest
        report["fixture_manifest_sha256"] = digest_file(fixture_dir / "manifest.json")
        report["fixture_semantic_sha256"] = fixture_semantic_sha256
        report["component_checks"].extend([
            {"id": "fixture-file-hashes", "status": "PASS", "files": len(manifest["files"])},
            {"id": "fixture-generator-sqlite-semantic-parity", "status": "PASS",
             "semantic_sha256": fixture_raw_semantic_sha256},
            {"id": "fixture-activitywatch-millisecond-semantic-hash", "status": "PASS",
             "semantic_sha256": fixture_semantic_sha256},
        ])
        first_queries = None
        for index in range(args.runs):
            server = Server(output / f"run-{index+1}", fixture_dir / "peewee.sqlite", deadline,
                            private_limit, working_set_limit, disk_limit, output, psutil,
                            requests, max_response_bytes, args.request_timeout_seconds)
            with server:
                result = run_workload(server, args, manifest)
            if first_queries is not None and result["queries"] != first_queries:
                raise RuntimeError("independent profile query mismatch")
            first_queries = result["queries"]
            result.update(sqlite=sqlite_check(
                              server.root,
                              manifest["events"] + result["inserted"] + sum(result["heartbeats"].values()),
                              fixture_bucket_ids, fixture_semantic_sha256),
                          startup_seconds=server.startup_seconds, **aggregate(server))
            report["runs"].append(result)
            report["component_checks"].extend([
                {"id": f"run-{index + 1}-process-cleanup", "status": "PASS"},
                {"id": f"run-{index + 1}-http-semantic-readback", "status": "PASS"},
                {"id": f"run-{index + 1}-sqlite-integrity-and-fixture-parity", "status": "PASS"},
            ])
            write_json(output / "report.json", report)
        if args.import_export:
            server = Server(output / "import-export", None, deadline, private_limit,
                            working_set_limit, disk_limit, output, psutil, requests,
                            max_response_bytes, args.request_timeout_seconds)
            with server:
                server.phase = "import-export"
                with (fixture_dir / "export.json").open("rb") as stream:
                    server.request("foreign-origin-import", "POST", "/import", data=stream,
                                   headers={"Content-Type": "application/json", "Origin": "https://synthetic.invalid"}, expected=403)
                if server.request("empty-after-denial", "GET", "/buckets/") != {}:
                    raise RuntimeError("denied import changed state")
                with (fixture_dir / "export.json").open("rb") as stream:
                    server.request("import", "POST", "/import", data=stream, headers={"Content-Type": "application/json"})
                actual = server.request("export", "GET", "/export")
                expected = json.loads((fixture_dir / "export.json").read_text(encoding="utf-8"))
                signature = export_signature(expected)
                if export_signature(actual) != signature:
                    raise RuntimeError("import/export semantic mismatch")
            report["import_export"] = {"signature": signature,
                                       "sqlite": sqlite_check(server.root, manifest["events"],
                                                              fixture_bucket_ids, fixture_semantic_sha256),
                                       **aggregate(server)}
            report["component_checks"].extend([
                {"id": "foreign-origin-import-denied-without-mutation", "status": "PASS"},
                {"id": "import-export-semantic-parity", "status": "PASS"},
            ])
        report["status"] = "COMPLETE"
        report["exit_code"] = 0
        return 0
    except (Exception, KeyboardInterrupt) as error:
        report["error"] = f"{type(error).__name__}: {error}"
        report["exit_code"] = 1
        print(report["error"], file=sys.stderr)
        return 1
    finally:
        report["finished_utc"] = utc_now()
        report["elapsed_seconds"] = time.monotonic() - started
        write_json(output / "report.json", report)
        write_artifact_manifest(output)
        print(f"{report['status']}: {output / 'report.json'}")


if __name__ == "__main__":
    raise SystemExit(main())
