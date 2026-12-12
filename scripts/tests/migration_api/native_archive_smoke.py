"""08. Linux, Standard, отдельный новый каталог для всех данных и свидетельств."""

import argparse
import calendar
import hashlib
from http.client import HTTPConnection
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "migration"))
import archive_fixtures as fixtures

LIMIT_SECONDS = 900
PREFIX = "/api/v1/profile-bound/archives/"
CASES = ("4095", "4096", "4097", "100000", "large", "multi", "tamper")
SIGNALS = (signal.SIGALRM, signal.SIGTERM, signal.SIGINT, signal.SIGHUP) if sys.platform.startswith("linux") else ()


def check(ok, detail):
    if not ok:
        raise AssertionError(detail)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def nanos(value):
    # Не пропускаем дробную часть через float или datetime.microsecond.
    match = re.fullmatch(r"(.{19})(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)", value)
    check(match, "Формат UTC")
    base, fraction, zone = match.groups()
    stamp = datetime.fromisoformat(base + ("+00:00" if zone == "Z" else zone))
    return calendar.timegm(stamp.utctimetuple()) * fixtures.NS + int((fraction or "").ljust(9, "0"))


def semantic(path):
    buckets = {}
    with path.open("rb") as stream:
        manifest = json.loads(stream.readline())
        check(manifest["format"] == "awarchive-1", "Формат архива")
        check(0 < len(manifest["parts"]) <= fixtures.MAX_PARTS, "Число частей")
        for index, part in enumerate(manifest["parts"]):
            check(0 < part["bytes"] <= fixtures.MAX_PART_BYTES, index)
            raw = stream.read(part["bytes"])
            check(len(raw) == part["bytes"] and sha(raw) == part["sha256"], f"SHA части {index}")
            ((name, meta),) = json.loads(raw)["buckets"].items()
            events = meta.pop("events")
            check(len(events) == part["events"] <= fixtures.MAX_PART_EVENTS, index)
            check(meta["id"] == name, name)
            created = nanos(meta["created"])
            meta["created"] = fixtures._utc(created).replace(".000000000Z", "Z")
            header = fixtures._json(meta, sort=True)
            group = buckets.setdefault(name, dict(header=header, hashes=[], start=None, end=None))
            check(group["header"] == header, "Изменились метаданные")
            for row in events:
                check("id" not in row and "id_str" not in row, "Физический ID")
                start = nanos(row["timestamp"])
                duration = int(row["duration_ns"])
                check(abs(row["duration"] * fixtures.NS - duration) < 0.5, "Длительность")
                entry = fixtures._json([start, duration, row["data"]], sort=True)
                group["hashes"].append(hashlib.sha256(entry).digest())
                if group["start"] is None or start < group["start"]:
                    group["start"] = start
                if group["end"] is None or start + duration > group["end"]:
                    group["end"] = start + duration
        check(not stream.read(1), "Лишние байты")
    digest = hashlib.sha256()
    result = {}
    for name, group in sorted(buckets.items()):
        bucket = hashlib.sha256(group["header"])
        for item in sorted(group["hashes"]):
            bucket.update(item)
        digest.update(bucket.digest())
        result[name] = dict(events=len(group["hashes"]), semantic_sha256=bucket.hexdigest())
        for field in ("start", "end"):
            value = group[field]
            result[name][field] = None if value is None else fixtures._utc(value)
    return dict(buckets=result, semantic_sha256=digest.hexdigest())


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def memory(pid):
    fields = {}
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith(("VmRSS:", "VmHWM:")):
            key, value, unit = line.split()
            check(unit == "kB", unit)
            fields[key[:-1] + "_KiB"] = int(value)
    check(len(fields) == 2, "Нет RSS/HWM")
    return fields


@contextmanager
def defer_interrupt():
    # Не оставляем процесс без владельца между Popen и установкой finally.
    # Маску сигналов менять нельзя, иначе её унаследует Engine.
    pending = []
    previous = {sig: signal.signal(sig, lambda n, _: pending.append(n)) for sig in SIGNALS}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if pending:
            interrupt(pending[0], None)


@contextmanager
def child(binary, directory, stats, *args, profile=None, port=None):
    env = dict(HOME=str(directory), TMPDIR=str(directory), LANG="C.UTF-8",
               TZ="UTC", TOKIO_WORKER_THREADS="2")
    if profile:
        env.update(AW_ENGINE_WRITE_DIR=str(profile), AW_ENGINE_PORT=str(port))
    log = directory / f"{len(stats['processes']):02d}.log"
    item = dict(log=log.name, args=list(map(str, args)), port=port)
    stats["processes"].append(item)
    with log.open("xb") as output:
        proc = None
        try:
            with defer_interrupt():
                proc = subprocess.Popen([binary, *args], cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                        stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
                item["pid"] = proc.pid
            yield proc, item
        finally:
            if proc is not None:
                with defer_interrupt():
                    try:
                        if proc.poll() is None:
                            proc.send_signal(signal.SIGINT)
                            proc.wait(8)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(5)
                        item["exit"] = proc.returncode


class Engine:
    def __init__(self, process, port, item):
        self.proc, self.port, self.item = process, port, item
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            check(process.poll() is None, item["log"])
            try:
                info = self.call("GET", "/info")
                break
            except (ConnectionRefusedError, ConnectionResetError):
                time.sleep(0.05)
        else:
            raise TimeoutError("Старт Engine")
        check(info["mode"] == "durable" and info["durable_writes"] is True, "Режим Engine")
        self.profile = info["profile_id"]
        check(re.fullmatch("[a-f0-9]{32}", self.profile), "ID профиля")
        item.update(version=info["product_version"], profile=self.profile,
                    baseline=memory(process.pid))

    def call(self, method, path, body=None, status=200, *, lose=False, wrong=False):
        headers = {"Content-Type": "application/json"}
        if path.startswith("/"):
            route = "/api/v1" + path
        else:
            route = PREFIX + path
        if route.startswith("/api/v1/profile-bound/"):
            headers["X-AW-Profile-Id"] = self.profile if not wrong else format(int(self.profile, 16) ^ 1, "032x")
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=130)) as http:
            http.request(method, route, body, headers)
            if lose:
                # Контрольная точка инъекции сбоя. Клиенту ответ не передаём.
                prefix = f"HTTP/1.1 {status}".encode()
                check(http.sock.recv(len(prefix), socket.MSG_PEEK | socket.MSG_WAITALL) == prefix,
                      "Нет ожидаемого ответа для сброса")
                self.item["before_crash"] = memory(self.proc.pid)
                self.proc.kill()
                check(self.proc.wait(5) == -signal.SIGKILL, "Не воспроизведён обрыв")
                self.item["lost_response"] = path
                return
            with http.getresponse() as response:
                raw = response.read(fixtures.MAX_PART_BYTES + 1)
                check(response.status == status, (method, path, response.status, raw[:200]))
                if method == "GET" and "/parts/" in path:
                    return raw
                return json.loads(raw) if raw else None

    def receipt(self, digest, exists=True):
        result = self.call("GET", "receipts/" + digest, status=200 if exists else 404)
        if exists:
            check(result == {"durable": True, "receipt": digest}, "Квитанция")

    def upload(self, path, fault=None):
        with path.open("rb") as stream:
            manifest = stream.readline().rstrip(b"\n")
            session = self.call("POST", "import", manifest)
            check(session["manifest"].encode() == manifest and session["research"] is False,
                  "Манифест импорта")
            digest = sha(manifest)
            parts = json.loads(manifest)["parts"]
            for index, part in enumerate(parts):
                route = f"{session['id']}/parts/{index}"
                raw = stream.read(part["bytes"])
                if fault == "tamper" and index == 1:
                    check(sha(raw) != part["sha256"], "Нет подмены")
                    error = self.call("PUT", route, raw, 422)
                    check(error["error"]["code"] == "archive_hash_mismatch", error)
                    self.call("POST", session["id"] + "/commit", status=422)
                    self.empty(digest)
                    return digest
                check(sha(raw) == part["sha256"], route)
                if index == 0:
                    self.call("PUT", route, raw, 409, wrong=True)
                    self.call("PUT", route, raw, 204)
                self.call("PUT", route, raw, 204, lose=fault == "before" and index == len(parts) - 1)
            check(not stream.read(1), "Хвост архива")
        if fault == "before":
            return digest
        result = self.call("POST", session["id"] + "/commit", lose=fault == "after")
        if fault != "after":
            check(result == {"durable": True, "receipt": digest}, "Ответ commit")
            self.receipt(digest)
        return digest

    def empty(self, digest):
        self.receipt(digest, False)
        check(self.call("GET", "/profile-bound/buckets")["buckets"] == {}, "Частичная запись")

    def export(self, path, expected):
        before = memory(self.proc.pid)
        start = time.monotonic()
        session = self.call("POST", "export", b"{}")
        self.item.update(snapshot_prepare_http_s=time.monotonic() - start,
                         snapshot_us=session["snapshot_us"],
                         before_export=before, after_prepare=memory(self.proc.pid))
        check(0 <= self.item["snapshot_us"] <= self.item["snapshot_prepare_http_s"] * 1e6,
              "Время удержания снимка")
        manifest = session["manifest"].encode()
        check(session["research"] is False, "Нужен Standard")
        self.item["export_manifest_sha256"] = sha(manifest)
        with path.open("xb") as stream:
            stream.write(manifest + b"\n")
            for index, part in enumerate(json.loads(manifest)["parts"]):
                route = f"{session['id']}/parts/{index}"
                raw = self.call("GET", route)
                check(len(raw) == part["bytes"] and sha(raw) == part["sha256"], route)
                if not index:
                    check(raw == self.call("GET", route), "Повтор выдачи")
                stream.write(raw)
        self.call("DELETE", session["id"], status=204)
        actual = semantic(path)
        self.item["export"] = actual
        check(all(actual[k] == expected[k] for k in actual), "Семантика экспорта")
        return sha(manifest)


@contextmanager
def serve(binary, profile, stats):
    port = free_port()
    with child(binary, profile.parent, stats, profile=profile, port=port) as (proc, item):
        item["directory"] = profile.name
        engine = Engine(proc, port, item)
        yield engine
        if "lost_response" not in item:
            item["final"] = memory(proc.pid)
    if "lost_response" not in item:
        check(item["exit"] == 0, item)


def integrity(profile, stats, expected, digest):
    # Только после wait(), не создаём БД при ошибке пути.
    db = profile / "engine.sqlite3"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
        result = dict(integrity_check=[r[0] for r in conn.execute("PRAGMA integrity_check")],
                      events=conn.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                      buckets=conn.execute("SELECT COUNT(*) FROM buckets").fetchone()[0],
                      receipts=conn.execute(
                          "SELECT request_id,fingerprint FROM aw_v1_import_receipts").fetchall())
    stats.setdefault("closed", {})[profile.name] = result
    check(result["integrity_check"] == ["ok"], result)
    check(result["events"] == expected["events"] and result["buckets"] == len(expected["buckets"]), result)
    check(result["receipts"] == ([("archive:" + digest, digest)] if digest else []), result)


def run_case(binary, directory, stats):
    directory.mkdir()
    case = directory.name
    source = directory / "source.awarchive"
    exported = directory / "export.awarchive"
    native = directory / "native"
    with source.open("xb") as stream:
        expected = stats["source"] = fixtures.write_fixture(case, stream)
    if case == "tamper":
        with serve(binary, native, stats) as engine:
            engine.upload(source, "tamper")
        integrity(native, stats, dict(events=0, buckets={}), None)
        return

    if case == "4097":
        with serve(binary, native, stats) as engine:
            original = engine.profile
            with child(binary, directory, stats, profile=native, port=free_port()) as (other, item):
                check(other.wait(12) == 1, "Второй writer")
            log = (directory / item["log"]).read_text()
            check(re.search(r"WouldBlock|os error 11|Resource temporarily unavailable", log),
                  "Причина отказа второго writer")
            digest = engine.upload(source, "before")
        with serve(binary, native, stats) as engine:
            check(engine.profile == original, "Смена профиля до commit")
            engine.empty(digest)
            check(engine.upload(source, "after") == digest, "Смена digest")

    with serve(binary, native, stats) as engine:
        if case == "4097":
            check(engine.profile == original, "Смена профиля после commit")
            engine.receipt(digest)
        original = engine.profile
        digest = stats["receipt"] = engine.upload(source)
        exported_digest = engine.export(exported, expected)
    integrity(native, stats, expected, digest)

    fresh = directory / "reimport"
    with serve(binary, fresh, stats) as engine:
        check(engine.profile != original, "Совпадение ID")
        again = engine.upload(exported)
        check(again == exported_digest, "SHA повторного импорта")
        engine.export(directory / "roundtrip.awarchive", expected)
    integrity(fresh, stats, expected, again)

    if case == "4097":
        backup, restored = directory / "backup", directory / "restored"
        for command, src, dest in (("backup-profile", native, backup),
                                   ("restore-profile", backup, restored)):
            check(not dest.exists(), "Занятый каталог")
            with child(binary, directory, stats, command, src, dest) as (proc, item):
                check(proc.wait(60) == 0, item["log"])
        with serve(binary, restored, stats) as engine:
            check(engine.profile != original, "Не обновился ID восстановления")
            engine.receipt(digest)
            check(engine.upload(source) == digest, "Повтор после восстановления")
            engine.export(directory / "restored.awarchive", expected)
        integrity(restored, stats, expected, digest)


class Interrupted(BaseException):
    pass


def interrupt(number, frame):
    raise Interrupted(signal.Signals(number).name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not sys.platform.startswith("linux") or not args.binary.is_absolute() or not args.output.is_absolute():
        parser.error("Нужны Linux и абсолютные пути")
    binary = args.binary.resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        parser.error("Нет исполняемого файла")
    os.umask(0o077)
    args.output.mkdir(exist_ok=False)
    root = args.output.resolve(strict=True)
    tempfile.tempdir = str(root)
    start = time.monotonic()
    report = dict(status="RUNNING", binary=str(binary), limit_s=LIMIT_SECONDS,
                  cases={case: dict(status="NOT_RUN", processes=[]) for case in CASES})

    def save():
        report["elapsed_s"] = time.monotonic() - start
        tmp = root / "results.tmp"
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(root / "results.json")

    for sig in SIGNALS:
        signal.signal(sig, interrupt)
    signal.alarm(LIMIT_SECONDS)
    try:
        save()
        with binary.open("rb") as stream:
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024**2), b""):
                digest.update(chunk)
            report["binary_sha256"] = digest.hexdigest()
        for case, stats in report["cases"].items():
            stats["status"] = "RUNNING"
            save()
            try:
                run_case(binary, root / case, stats)
                stats["status"] = "PASS"
            except BaseException as exc:
                stats.update(status="FAIL", error=traceback.format_exc())
                if not isinstance(exc, Exception):
                    raise
            print(case, stats["status"], flush=True)
            save()
        report["status"] = "PASS" if all(s["status"] == "PASS" for s in report["cases"].values()) else "FAIL"
    except BaseException:
        report.update(status="FAIL", error=traceback.format_exc())
    finally:
        signal.alarm(0)
        save()
    print(root / "results.json")
    return int(report["status"] != "PASS")


if __name__ == "__main__":
    sys.exit(main())
