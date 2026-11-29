"""Детерминированные синтетические fixtures для M0.4; только стандартная библиотека."""

from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import time


PRESETS = {"smoke": 24, "small": 100_000, "medium": 1_000_000, "large": 10_000_000}
SCENARIOS = ("mixed", "empty", "empty-bucket", "dst", "overlap", "arbitrary", "privacy", "damaged")
SCHEMAS = ("python-sqlite", "peewee")
REPO = Path(__file__).resolve().parents[3]
BATCH = 1000
MIB = 1024**2
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
SPRING = datetime(2024, 3, 31, 1, tzinfo=timezone.utc)
AUTUMN = datetime(2024, 10, 27, 1, tzinfo=timezone.utc)
CREATED = "2024-01-01T00:00:00+00:00"
BUCKET_TYPES = ("currentwindow", "afkstatus", "web.tab.current", "synthetic.custom")

SQLITE_SCHEMA = """
CREATE TABLE buckets (
    rowid INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
    name TEXT, type TEXT NOT NULL, client TEXT NOT NULL, hostname TEXT NOT NULL,
    created TEXT NOT NULL, datastr TEXT NOT NULL
);
CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, bucketrow INTEGER NOT NULL,
    starttime INTEGER NOT NULL, endtime INTEGER NOT NULL, datastr TEXT NOT NULL,
    FOREIGN KEY (bucketrow) REFERENCES buckets(rowid)
);
CREATE INDEX event_index_id ON events(id);
CREATE INDEX event_index_starttime ON events(bucketrow, starttime);
CREATE INDEX event_index_endtime ON events(bucketrow, endtime);
"""

PEEWEE_SCHEMA = """
CREATE TABLE bucketmodel (
    key INTEGER NOT NULL PRIMARY KEY, id VARCHAR(255) NOT NULL,
    created DATETIME NOT NULL, name VARCHAR(255), type VARCHAR(255) NOT NULL,
    client VARCHAR(255) NOT NULL, hostname VARCHAR(255) NOT NULL, datastr VARCHAR(255)
);
CREATE UNIQUE INDEX bucketmodel_id ON bucketmodel(id);
CREATE TABLE eventmodel (
    id INTEGER NOT NULL PRIMARY KEY, bucket_id INTEGER NOT NULL,
    timestamp DATETIME NOT NULL, duration DECIMAL(10, 5) NOT NULL,
    datastr VARCHAR(255) NOT NULL, FOREIGN KEY (bucket_id) REFERENCES bucketmodel(key)
);
CREATE INDEX eventmodel_bucket_id_timestamp ON eventmodel(bucket_id, timestamp);
"""


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def micros(value):
    delta = value - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


DST_WINDOWS = (micros(SPRING), micros(AUTUMN))


def metadata(index, seed):
    kind = BUCKET_TYPES[index % len(BUCKET_TYPES)]
    return {
        "id": f"synthetic-{kind}-{index}", "name": f"Synthetic {index}",
        "type": kind, "client": "synthetic-fixture", "hostname": "synthetic.invalid",
        "created": CREATED, "data": {"synthetic": True, "seed": seed, "timezone": "Europe/Berlin"},
    }


def make_event(seed, bucket, ordinal, scenario):
    # Хеш вместо глобального PRNG: событие не зависит от размера batch и порядка вызовов.
    number = int.from_bytes(hashlib.blake2b(f"{seed}:{bucket}:{ordinal}".encode("ascii"), digest_size=8).digest(), "big")
    if scenario in ("mixed", "dst") and ordinal < 4:
        stamp = (SPRING - timedelta(seconds=1), SPRING, AUTUMN - timedelta(minutes=30), AUTUMN + timedelta(minutes=30))[ordinal]
    elif scenario == "dst":
        anchor = SPRING if ordinal % 2 == 0 else AUTUMN
        stamp = anchor + timedelta(seconds=(ordinal % 7200) - 3600)
    elif scenario == "overlap" or (scenario == "mixed" and ordinal % 17 == 0):
        stamp = AUTUMN + timedelta(seconds=ordinal * 5)
    else:
        stamp = AUTUMN + timedelta(seconds=ordinal * 30, microseconds=number % 1_000_000)

    duration_us = (number % 481) * 250_000
    if scenario == "overlap" or (scenario == "mixed" and ordinal < 2):
        duration_us = 120_000_000
    if scenario == "mixed" and ordinal == 4:
        duration_us = 0

    kind = BUCKET_TYPES[bucket % len(BUCKET_TYPES)]
    if kind == "currentwindow":
        data = {"app": f"SyntheticApp{number % 12}", "title": f"Synthetic window {number % 80}"}
    elif kind == "afkstatus":
        data = {"status": "afk" if number % 5 == 0 else "not-afk"}
    elif kind == "web.tab.current":
        data = {"url": f"https://synthetic.invalid/{number % 200}", "title": "Synthetic page", "audible": bool(number % 2), "incognito": False}
    else:
        data = {"value": number % 1000}
    if scenario == "arbitrary" or (scenario == "mixed" and ordinal % 13 == 0):
        data.update({"extra": {"items": [None, True, -7, 2.5, "синтетика"], "empty": {}}, "unknown.key": "x" * (number % 129), "empty_list": []})
    if scenario == "privacy":
        data["synthetic_sensitive_marker"] = "SYNTHETIC_PRIVATE_DO_NOT_LEAK"
    event = {"timestamp": stamp.isoformat(), "duration": duration_us / 1_000_000, "data": data}
    return event, micros(stamp), duration_us


class Budget:
    def __init__(self, directory, max_bytes, max_seconds):
        self.directory = directory
        self.max_bytes = max_bytes
        self.deadline = time.monotonic() + max_seconds

    def check(self):
        if time.monotonic() > self.deadline:
            raise RuntimeError("Превышен лимит времени")
        size = sum(path.stat().st_size for path in self.directory.iterdir() if path.is_file())
        if size > self.max_bytes:
            raise RuntimeError("Превышен лимит размера fixtures")
        if shutil.disk_usage(self.directory).free < 64 * MIB:
            raise RuntimeError("Свободное место ниже резерва 64 MiB")


def open_db(path, schema, budget):
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA page_size=4096")
        conn.execute("PRAGMA cache_size=-8192")
        conn.execute("PRAGMA temp_store=FILE")
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(f"PRAGMA max_page_count={budget.max_bytes // 4096}")
        conn.executescript(SQLITE_SCHEMA if schema == "python-sqlite" else PEEWEE_SCHEMA)
        return conn
    except BaseException:
        conn.close()
        raise


def insert_bucket(conn, schema, row, bucket):
    payload = encoded(bucket["data"]).decode("utf-8")
    created = bucket["created"] if schema == "python-sqlite" else bucket["created"].replace("T", " ", 1)
    values = (row, bucket["id"], bucket["name"], bucket["type"], bucket["client"], bucket["hostname"], created, payload)
    table = "buckets(rowid,id,name,type,client,hostname,created,datastr)" if schema == "python-sqlite" else "bucketmodel(key,id,name,type,client,hostname,created,datastr)"
    conn.execute(f"INSERT INTO {table} VALUES (?,?,?,?,?,?,?,?)", values)


def insert_event(conn, schema, row, start, duration, event, payload):
    if schema == "python-sqlite":
        conn.execute("INSERT INTO events(bucketrow,starttime,endtime,datastr) VALUES (?,?,?,?)", (row, start, start + duration, payload))
    else:
        # Peewee binds datetime values with a space separator; range predicates compare SQLite text.
        timestamp = event["timestamp"].replace("T", " ", 1)
        conn.execute("INSERT INTO eventmodel(bucket_id,timestamp,duration,datastr) VALUES (?,?,?,?)", (row, timestamp, event["duration"], payload))


def artifact(path, budget, kind, events, buckets):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(MIB):
            digest.update(chunk)
            if time.monotonic() > budget.deadline:
                raise RuntimeError("Превышен лимит времени при хешировании")
    return {"path": path.name, "kind": kind, "bytes": path.stat().st_size, "sha256": digest.hexdigest(), "events": events, "buckets": buckets}


def generate(output, *, seed=42, count=24, scenario="mixed", schemas=SCHEMAS, max_bytes=32 * 1024**3, max_seconds=600):
    if scenario not in SCENARIOS or not schemas or len(set(schemas)) != len(schemas) or any(s not in SCHEMAS for s in schemas):
        raise ValueError("Неизвестный сценарий или схема")
    if not 0 <= count <= PRESETS["large"] or not 0 <= seed < 2**64:
        raise ValueError("Недопустимое число событий или seed")
    if scenario in ("empty", "empty-bucket") and count != 0:
        raise ValueError("Пустой сценарий требует 0 событий")
    if scenario == "damaged" and not 1 <= count <= 1000:
        raise ValueError("Повреждённый сценарий требует 1–1000 событий")
    if max_bytes < MIB or not 1 <= max_seconds <= 86400:
        raise ValueError("Недопустимый ресурсный лимит")
    output = Path(output).resolve()
    if output == REPO or REPO in output.parents:
        raise ValueError("Fixtures разрешено создавать только вне репозитория")
    # Консервативный резерв для БД, индексов и JSON. Проверяется до любой записи.
    estimate = 2 * MIB + count * (768 + 768 * len(schemas))
    if estimate > max_bytes or shutil.disk_usage(output.parent).free < estimate + 64 * MIB:
        raise ValueError("Недостаточный бюджет размера или свободного места")
    output.mkdir(exist_ok=False)
    budget = Budget(output, max_bytes, max_seconds)
    bucket_count = 0 if scenario == "empty" else 1 if scenario == "empty-bucket" else 5
    populated = min(bucket_count, 4)
    semantic = hashlib.sha256()
    bucket_stats = []
    with ExitStack() as stack:
        dbs = {schema: stack.enter_context(closing(open_db(output / f"{schema}.sqlite", schema, budget))) for schema in schemas}
        export = stack.enter_context((output / "export.json").open("xb", buffering=64 * 1024))
        export.write(b'{"buckets":{')
        for index in range(bucket_count):
            bucket = metadata(index, seed)
            amount = (count // populated + (index < count % populated)) if index < populated else 0
            for schema, conn in dbs.items():
                insert_bucket(conn, schema, index + 1, bucket)
            semantic.update(encoded(bucket) + b"\n")
            if index:
                export.write(b",")
            export.write(encoded(bucket["id"]) + b":" + encoded(bucket)[:-1] + b',"events":[')
            stats = {"id": bucket["id"], "type": bucket["type"], "events": amount, "payload_bytes": 0, "payload_min_bytes": None, "payload_max_bytes": None, "min_start_us": None, "max_end_us": None, "duration_us": 0, "zero_duration_events": 0,
                     "start_period_counts": {"spring_dst_1h": 0, "autumn_dst_1h": 0, "other": 0},
                     "duration_counts": {"zero": 0, "up_to_30s": 0, "over_30s": 0}}
            for ordinal in range(amount):
                event, start, duration = make_event(seed, index, ordinal, scenario)
                payload = encoded(event["data"])
                event_bytes = encoded(event)
                if ordinal:
                    export.write(b",")
                export.write(event_bytes)
                semantic.update(event_bytes + b"\n")
                for schema, conn in dbs.items():
                    insert_event(conn, schema, index + 1, start, duration, event, payload.decode("utf-8"))
                stats["payload_bytes"] += len(payload)
                stats["payload_min_bytes"] = min(stats["payload_min_bytes"] if stats["payload_min_bytes"] is not None else len(payload), len(payload))
                stats["payload_max_bytes"] = max(stats["payload_max_bytes"] or 0, len(payload))
                stats["min_start_us"] = min(stats["min_start_us"] if stats["min_start_us"] is not None else start, start)
                stats["max_end_us"] = max(stats["max_end_us"] or 0, start + duration)
                stats["duration_us"] += duration
                stats["zero_duration_events"] += duration == 0
                period = "spring_dst_1h" if abs(start - DST_WINDOWS[0]) < 3_600_000_000 else "autumn_dst_1h" if abs(start - DST_WINDOWS[1]) < 3_600_000_000 else "other"
                stats["start_period_counts"][period] += 1
                duration_class = "zero" if duration == 0 else "up_to_30s" if duration <= 30_000_000 else "over_30s"
                stats["duration_counts"][duration_class] += 1
                if (ordinal + 1) % BATCH == 0:
                    for conn in dbs.values():
                        conn.commit()
                    export.flush()
                    budget.check()
            export.write(b"]}")
            for conn in dbs.values():
                conn.commit()
            export.flush()
            budget.check()
            bucket_stats.append(stats)
        export.write(b"}}\n")
        for conn in dbs.values():
            conn.commit()
    files = [artifact(output / f"{schema}.sqlite", budget, schema, count, bucket_count) for schema in schemas]
    files.append(artifact(output / "export.json", budget, "export", count, bucket_count))
    if scenario == "damaged":
        # Повреждения создаются исключительно из только что сгенерированных файлов.
        source_db = output / f"{schemas[0]}.sqlite"
        with source_db.open("rb") as source:
            page = source.read(4096)
        (output / "corrupt.sqlite").write_bytes(b"SYNTHETIC BAD DB" + page[16:])
        malformed = output / "malformed-data.sqlite"
        shutil.copyfile(source_db, malformed)
        table = "events" if schemas[0] == "python-sqlite" else "eventmodel"
        with closing(sqlite3.connect(malformed)) as conn:
            conn.execute(f"UPDATE {table} SET datastr=? WHERE id=1", ("{broken",))
            conn.commit()
        files.append(artifact(malformed, budget, f"{schemas[0]}-invalid-payload", count, bucket_count))
        with (output / "export.json").open("rb") as source:
            (output / "truncated.json").write_bytes(source.read(80))
        invalid_bucket = metadata(0, seed)
        invalid_bucket["events"] = [{"timestamp": "invalid", "duration": -1, "data": None}]
        (output / "invalid-data.json").write_bytes(encoded({"buckets": {invalid_bucket["id"]: invalid_bucket}}) + b"\n")
        for name, kind in (("corrupt.sqlite", "invalid-sqlite-header"), ("truncated.json", "invalid-json"), ("invalid-data.json", "invalid-event-fields")):
            files.append(artifact(output / name, budget, kind, None, None))
    budget.check()
    manifest = {"format_version": 1, "synthetic_only": True, "seed": seed, "scenario": scenario, "events": count, "bucket_count": bucket_count, "buckets": bucket_stats, "semantic_sha256": semantic.hexdigest(), "sqlite_version": sqlite3.sqlite_version, "python_version": sys.version.split()[0], "files": files}
    data = encoded(manifest) + b"\n"
    if sum(item["bytes"] for item in files) + len(data) > max_bytes:
        raise RuntimeError("Manifest превышает лимит размера")
    pending = output / "manifest.json.part"
    with pending.open("xb") as stream:
        stream.write(data)
    pending.rename(output / "manifest.json")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Новый каталог вне репозитория")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--size", choices=PRESETS)
    size.add_argument("--events", type=int)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scenario", choices=SCENARIOS, default="mixed")
    parser.add_argument("--schema", choices=(*SCHEMAS, "both"), default="both")
    parser.add_argument("--max-bytes", type=int, default=32 * 1024**3)
    parser.add_argument("--max-seconds", type=int, default=600)
    args = parser.parse_args()
    count = args.events if args.events is not None else PRESETS[args.size] if args.size else 0 if args.scenario in ("empty", "empty-bucket") else PRESETS["smoke"]
    try:
        manifest = generate(args.output, seed=args.seed, count=count, scenario=args.scenario, schemas=SCHEMAS if args.schema == "both" else (args.schema,), max_bytes=args.max_bytes, max_seconds=args.max_seconds)
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as error:
        parser.exit(1, f"Ошибка генерации: {error}\n")
    print(f"events={manifest['events']} buckets={manifest['bucket_count']} semantic_sha256={manifest['semantic_sha256']}")


if __name__ == "__main__":
    main()
