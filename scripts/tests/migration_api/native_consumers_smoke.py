"""Synthetic loopback smoke for native consumers; no existing profiles are opened."""

import argparse
import json
import os
import pathlib
import socket
import subprocess
import tempfile
import time
import urllib.request
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone


def isolated_env(directory):
    env = {key: value for key, value in os.environ.items() if not key.startswith("AW_")}
    env.update(HOME=str(directory), USERPROFILE=str(directory),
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
                assert info["mode"] == "durable"
                self.identity = info["profile_id"]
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

    def request(self, path, body=None):
        payload = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/v1{path}",
                                         data=payload, headers={"Content-Type": "application/json"})
        with self.opener.open(request, timeout=5) as response:
            return json.load(response)


def run_command(binary, arguments, directory, success=True):
    result = subprocess.run([str(binary), *arguments], cwd=directory,
                            env=isolated_env(directory), capture_output=True, text=True, timeout=90)
    if (result.returncode == 0) != success:
        raise AssertionError(f"unexpected consumer exit {result.returncode}: {result.stderr}")
    return result.stdout.strip()


def smoke(args, directory, stack):
    source = Engine(args.engine, directory / "source", stack)
    destination = Engine(args.engine, directory / "destination", stack)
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
    if args.sync:
        command = ["native-copy", "--source-port", str(source.port), "--source-profile", source.identity,
                   "--destination-port", str(destination.port), "--destination-profile", destination.identity, *bounds]
        preview = json.loads(run_command(args.sync, [*command, "--dry-run"], work))
        assert preview["selected"] == 105 and destination.request("/buckets")["buckets"] == {}
        first = json.loads(run_command(args.sync, command, work))
        assert first["confirmed"] == 105 and first["stored_receipts"] == 105
        assert json.loads(run_command(args.sync, command, work)) == first
        copied = first["destination_bucket"]
        assert destination.request(f"/buckets/{copied}/events/count")["count"] == 105
        wrong = command.copy()
        wrong[wrong.index("--destination-profile") + 1] = "f" * 32
        run_command(args.sync, wrong, work, success=False)
        assert destination.request(f"/buckets/{copied}/events/count")["count"] == 105
        print("Sync: dry-run, 105-event pagination, durable replay without duplicates, wrong-profile rejection PASS")
    if args.notify:
        command = ["--port", str(source.port), "--output-only", "native-checkin", "--profile-id", source.identity, *bounds]
        assert run_command(args.notify, command, work) == ""
        source.request("/settings/aw-notify.enabled", {"request_id": "enable", "value": True})
        notification = json.loads(run_command(args.notify, command, work))
        assert notification["message"] == "Sum of selected event durations: 52.5 min"
        source.request("/settings/aw-notify.enabled", {"request_id": "disable", "value": False})
        assert run_command(args.notify, command, work) == ""
        wrong = command.copy()
        wrong[wrong.index("--profile-id") + 1] = "f" * 32
        run_command(args.notify, wrong, work, success=False)
        assert not (work / "config").exists() and not (work / "data").exists()
        print("Notify: absent opt-in, explicit enable, 52.5-minute summary, disable, wrong profile PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("engine", "sync", "notify"):
        parser.add_argument(f"--{name}", type=lambda value: pathlib.Path(value).resolve(strict=True), required=name == "engine")
    options = parser.parse_args()
    if not (options.sync or options.notify):
        parser.error("specify at least one consumer binary")
    with tempfile.TemporaryDirectory(prefix="aw-native-consumers-smoke-") as temporary, ExitStack() as cleanup:
        smoke(options, pathlib.Path(temporary), cleanup)
