"""Synthetic loopback smoke for native consumers; no existing profiles are opened."""

import argparse
import json
import os
import pathlib
import re
import socket
import subprocess
import tempfile
import time
import urllib.request
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone


def isolated_env(directory):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("AW_")}
    env.update(HOME=str(directory), USERPROFILE=str(directory),
               APPDATA=str(directory / "roaming"), LOCALAPPDATA=str(directory / "local"),
               XDG_CONFIG_HOME=str(directory / "config"),
               XDG_DATA_HOME=str(directory / "data"), XDG_CACHE_HOME=str(directory / "cache"))
    return env


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Engine:
    def __init__(self, binary, directory, stack):
        directory.mkdir()
        self.port = free_port()
        self.identity = None
        env = isolated_env(directory)
        env.update(AW_ENGINE_PORT=str(self.port), AW_ENGINE_WRITE_DIR=str(directory / "native"))
        self.process = subprocess.Popen([str(binary)], cwd=directory, env=env,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        stack.callback(self.close)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError("synthetic engine exited during startup")
            try:
                info = self.request("/info")
                assert info["durable_writes"] is True
                assert re.fullmatch(r"[a-f0-9]{32}", info["profile_id"])
                self.identity = info["profile_id"]
                self.version = info["product_version"]
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("synthetic engine readiness timed out")

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)

    def request(self, path, body=None, method=None):
        payload = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"}
        if self.identity is not None:
            path = "/profile-bound" + path
            headers["X-AW-Profile-Id"] = self.identity
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/v1{path}",
                                         data=payload, headers=headers, method=method)
        with self.opener.open(request, timeout=5) as response:
            result = json.load(response)
            assert result["api_version"] == "v1" and result["mode"] == "durable", path
            return result


def run_command(binary, arguments, directory, success=True, *, expect_conflict=False):
    result = subprocess.run([str(binary), *arguments], cwd=directory,
                            env=isolated_env(directory), capture_output=True, encoding="utf-8", timeout=90)
    if (result.returncode == 0) != success:
        raise AssertionError(f"unexpected consumer exit {result.returncode}: {result.stderr}")
    # Sync возвращает Debug для NativeError, Notify через anyhow выводит Display.
    if expect_conflict and not re.search(r"Http\(409\)|HTTP 409\b", result.stderr):
        raise AssertionError(f"expected HTTP 409, got exit {result.returncode}: {result.stderr}")
    return result.stdout.strip()


def smoke_file_sync(binary, source, destination, work, start, end):
    bucket = "native-file.synthetic"
    source.request(f"/buckets/{bucket}", {"client": "smoke", "type": "synthetic", "hostname": "!local", "data": {}})

    def event(label, minute):
        return {"timestamp": (start + timedelta(minutes=minute)).isoformat(),
                "duration": 30, "data": {"synthetic_label": label}}

    def insert(label, minute, request_id):
        return source.request(f"/buckets/{bucket}/events", {
            "request_id": request_id, "events": [event(label, minute)]
        })["receipt"]["event_ids"][0]

    removed = insert("remove", 1, "file-seed-1")
    changed = insert("before", 2, "file-seed-2")
    files = work / "file-sync"
    command = ["native-file", "--enable-local-sync", "--directory", str(files),
               "--source-profile", source.identity, "--destination-profile", destination.identity,
               "--bucket", bucket, "--start", start.isoformat(), "--end", end.isoformat()]

    def call(*arguments, dry_run=False, success=True):
        flags = ["--dry-run"] if dry_run else []
        result = run_command(binary, [*command, *flags, *arguments], work, success=success,
                             expect_conflict=not success and arguments[0] == "publish")
        return json.loads(result) if success else None

    def capture(generation, name):
        return call("capture", "--source-port", str(source.port),
                    "--generation", str(generation), "--output", name)

    def publish(dry_run=False, success=True):
        return call("publish", "--destination-port", str(destination.port),
                    "--replica", "mirror", dry_run=dry_run, success=success)

    def advance(generation, previous, current, delta):
        capture(generation, current)
        call("delta", "--base", previous, "--next", current, "--output", delta)
        call("apply", "--delta", delta, "--replica", "mirror")

    preview_directory = call("prepare-directory", dry_run=True)
    assert preview_directory["created"] is False and not files.exists()
    prepared = call("prepare-directory")
    assert prepared["created"] is True and files.is_dir()
    call("prepare-directory", success=False)
    capture(1, "initial")
    call("init", "--snapshot", "initial", "--replica", "mirror")
    preview = publish(dry_run=True)
    copied = preview["destination_bucket"]
    assert preview["events"] == 2 and not preview["confirmed"]
    assert copied not in destination.request("/buckets")["buckets"]
    first = publish()
    assert first["generation"] == 1 and first["confirmed"] and first["stored_events"] == 2
    assert first["request_id"] == preview["request_id"] and publish() == first

    def events():
        page = destination.request(f"/buckets/{copied}/events?limit=100")
        rows = page["events"]
        assert page["next_cursor"] is None and len(rows) == 2
        assert len({row["id_str"] for row in rows}) == 2
        return {row["data"]["synthetic_label"]: row["id_str"] for row in rows}

    original = events()
    assert set(original) == {"remove", "before"}
    source.request(f"/buckets/{bucket}/events/delete?force=1", {
        "request_id": "file-delete", "event_ids": [removed]})
    source.request(f"/buckets/{bucket}/events/{changed}", {
        "request_id": "file-update", "event": event("after", 2)}, method="PUT")
    insert("new", 3, "file-seed-3")
    advance(2, "initial", "second", "delta-2")
    second = publish()
    assert second["generation"] == 2 and second["confirmed"] and second["stored_events"] == 2
    assert second["base"]["revision"] == first["revision"] and publish() == second
    updated = events()
    assert set(updated) == {"after", "new"}
    assert updated["after"] == original["before"] and original["remove"] not in updated.values()

    # A local edit in the destination must conflict; a new publication cannot overwrite it.
    destination.request(f"/buckets/{copied}/events/{updated['after']}", {
        "request_id": "destination-edit", "event": event("local-edit", 2)}, method="PUT")
    insert("third", 4, "file-seed-4")
    advance(3, "second", "third", "delta-3")
    publish(success=False)
    assert events() == {"local-edit": updated["after"], "new": updated["new"]}
    print("File Sync v3: dry-run, publication, replay, delta update/delete/insert, conflict PASS")


def smoke(args, directory, stack):
    source = Engine(args.engine, directory / "source", stack)
    destination = Engine(args.engine, directory / "destination", stack)
    assert source.identity != destination.identity
    wrong_profile = next(char * 32 for char in "fed" if char * 32 not in (source.identity, destination.identity))
    work = directory / "consumer"
    work.mkdir()
    bucket = "native-consumer.synthetic"
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    end = start + timedelta(hours=2)
    source.request(f"/buckets/{bucket}", {"client": "smoke", "type": "synthetic", "hostname": "!local", "data": {}})
    for offset in range(0, 105, 16):
        events = [{"timestamp": (start + timedelta(minutes=i)).isoformat(), "duration": 30,
                   "data": {"synthetic": True}} for i in range(offset, min(offset + 16, 105))]
        source.request(f"/buckets/{bucket}/events", {"request_id": f"seed-{offset}", "events": events})
    bounds = ["--bucket", bucket, "--start", start.isoformat(), "--end", end.isoformat()]
    sync = args.sync_native or args.sync
    if sync:
        command = ["native-copy", "--source-port", str(source.port), "--source-profile", source.identity,
                   "--destination-port", str(destination.port), "--destination-profile", destination.identity, *bounds]
        if args.sync_native:
            # Проверяем CLI до вызовов, которые для старого aw-sync могут запустить daemon.
            if run_command(sync, ["product-version"], work) != source.version:
                raise AssertionError("aw-sync-native and aw-engine product versions differ")
            run_command(sync, [], work, success=False)
            run_command(sync, ["daemon"], work, success=False)
            run_command(sync, command, work, success=False)
            assert destination.request("/buckets")["buckets"] == {}
            command.append("--enable-local-sync")
        preview = json.loads(run_command(sync, [*command, "--dry-run"], work))
        assert preview["selected"] == 105 and destination.request("/buckets")["buckets"] == {}
        first = json.loads(run_command(sync, command, work))
        assert first["confirmed"] == 105 and first["stored_receipts"] == 105
        assert json.loads(run_command(sync, command, work)) == first
        copied = first["destination_bucket"]
        assert destination.request(f"/buckets/{copied}/events/count")["count"] == 105
        wrong = command.copy()
        wrong[wrong.index("--destination-profile") + 1] = wrong_profile
        run_command(sync, wrong, work, success=False, expect_conflict=True)
        assert destination.request(f"/buckets/{copied}/events/count")["count"] == 105
        print("Sync: dry-run, 105-event pagination, durable replay without duplicates, wrong-profile rejection PASS")
        smoke_file_sync(sync, source, destination, work, start, end)
    if args.notify:
        command = ["--port", str(source.port), "--output-only", "native-checkin", "--profile-id", source.identity, *bounds]
        assert run_command(args.notify, command, work) == ""
        source.request("/settings/aw-notify.enabled", {"request_id": "enable", "value": True})
        notification = json.loads(run_command(args.notify, command, work))
        assert notification["message"] == "Sum of selected event durations: 52.5 min"
        source.request("/settings/aw-notify.enabled", {"request_id": "disable", "value": False})
        assert run_command(args.notify, command, work) == ""
        wrong = command.copy()
        wrong[wrong.index("--profile-id") + 1] = wrong_profile
        run_command(args.notify, wrong, work, success=False, expect_conflict=True)
        assert not (work / "config").exists() and not (work / "data").exists()
        print("Notify: absent opt-in, explicit enable, 52.5-minute summary, disable, wrong profile PASS")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("smoke checks require Python assertions; disable -O and PYTHONOPTIMIZE")
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("engine", "sync", "sync-native", "notify"):
        parser.add_argument(f"--{name}", type=lambda value: pathlib.Path(value).resolve(strict=True), required=name == "engine")
    options = parser.parse_args()
    if not (options.sync or options.sync_native or options.notify):
        parser.error("specify at least one consumer binary")
    if options.sync and options.sync_native:
        parser.error("test legacy sync and native-only sync in separate synthetic fixtures")
    with tempfile.TemporaryDirectory(prefix="aw-native-consumers-smoke-") as temporary, ExitStack() as cleanup:
        smoke(options, pathlib.Path(temporary), cleanup)
