"""Узкие проверки синтетических fixtures без запуска ActivityWatch."""

import hashlib
import json
from contextlib import closing
from datetime import datetime, timedelta
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from generate import AUTUMN, EPOCH, PRESETS, REPO, SPRING, encoded, generate, micros


class FixtureTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("AW_FIXTURES_100K") == "1", "явный запуск 100k")
    def test_100k_streaming_readback(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "small"
            manifest = generate(root, count=PRESETS["small"], max_bytes=512 * 1024**2, max_seconds=90)
            semantic = hashlib.sha256()
            with closing(sqlite3.connect(root / "python-sqlite.sqlite")) as sql, closing(sqlite3.connect(root / "peewee.sqlite")) as peewee, (root / "export.json").open("rb") as export:
                for conn in (sql, peewee):
                    conn.execute("PRAGMA query_only=ON")
                    conn.execute("PRAGMA cache_size=-8192")
                    conn.execute("PRAGMA temp_store=FILE")
                    self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                    self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(sql.execute("SELECT count(*) FROM events").fetchone(), (100_000,))
                self.assertEqual(peewee.execute("SELECT count(*) FROM eventmodel").fetchone(), (100_000,))
                self.assertEqual(sql.execute("SELECT count(*) FROM buckets").fetchone(), (5,))
                self.assertEqual(peewee.execute("SELECT count(*) FROM bucketmodel").fetchone(), (5,))

                def expect(fragment):
                    self.assertEqual(export.read(len(fragment)), fragment)

                expect(b'{"buckets":{')
                for index, stats in enumerate(manifest["buckets"], 1):
                    row = sql.execute("SELECT id,name,type,client,hostname,created,datastr FROM buckets WHERE rowid=?", (index,)).fetchone()
                    other = peewee.execute("SELECT id,name,type,client,hostname,created,datastr FROM bucketmodel WHERE key=?", (index,)).fetchone()
                    self.assertEqual(row, (*other[:5], other[5].replace(" ", "T", 1), other[6]))
                    bucket = dict(zip(("id", "name", "type", "client", "hostname", "created", "data"), row, strict=True))
                    bucket["data"] = json.loads(bucket["data"])
                    semantic.update(encoded(bucket) + b"\n")
                    if index > 1:
                        expect(b",")
                    expect(encoded(bucket["id"]) + b":" + encoded(bucket)[:-1] + b',"events":[')
                    rows = sql.execute("SELECT starttime,endtime,datastr FROM events WHERE bucketrow=? ORDER BY id", (index,))
                    other_rows = peewee.execute("SELECT timestamp,duration,datastr FROM eventmodel WHERE bucket_id=? ORDER BY id", (index,))
                    count = 0
                    for (start, end, data), other_event in zip(rows, other_rows, strict=True):
                        event = {"timestamp": (EPOCH + timedelta(microseconds=start)).isoformat(), "duration": (end - start) / 1_000_000, "data": json.loads(data)}
                        self.assertEqual(other_event, (event["timestamp"].replace("T", " ", 1), event["duration"], data))
                        fragment = encoded(event)
                        semantic.update(fragment + b"\n")
                        if count:
                            expect(b",")
                        expect(fragment)
                        count += 1
                    self.assertEqual(count, stats["events"])
                    expect(b"]}")
                expect(b"}}\n")
                self.assertEqual(export.read(1), b"")
            self.assertEqual(semantic.hexdigest(), manifest["semantic_sha256"])
            for item in manifest["files"]:
                path = root / item["path"]
                self.assertEqual(path.stat().st_size, item["bytes"])
                with path.open("rb") as stream:
                    self.assertEqual(hashlib.file_digest(stream, "sha256").hexdigest(), item["sha256"])
            print("100k evidence:", json.dumps({"events": manifest["events"], "buckets": [b["events"] for b in manifest["buckets"]], "semantic_sha256": manifest["semantic_sha256"], "files": manifest["files"]}, ensure_ascii=False))

    def test_equivalence_and_reproducibility(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            first = generate(root / "first", seed=7, count=103)
            second = generate(root / "second", seed=7, count=103)
            self.assertEqual(first, second)
            self.assertEqual(first, json.loads((root / "first/manifest.json").read_bytes()))
            self.assertNotEqual(first["semantic_sha256"], generate(root / "different", seed=8, count=103)["semantic_sha256"])
            self.assertEqual(first["bucket_count"], 5)
            self.assertEqual([b["events"] for b in first["buckets"]], [26, 26, 26, 25, 0])
            for stats in first["buckets"]:
                self.assertEqual(sum(stats["start_period_counts"].values()), stats["events"])
                self.assertEqual(sum(stats["duration_counts"].values()), stats["events"])
            digest = hashlib.sha256()
            buckets = json.loads((root / "first/export.json").read_bytes())["buckets"]
            with closing(sqlite3.connect(root / "first/python-sqlite.sqlite")) as sql, closing(sqlite3.connect(root / "first/peewee.sqlite")) as peewee:
                for conn in (sql, peewee):
                    self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                    self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                for row, bucket in enumerate(buckets.values(), 1):
                    events = bucket.pop("events")
                    digest.update(encoded(bucket) + b"\n")
                    for conn, table, key in ((sql, "buckets", "rowid"), (peewee, "bucketmodel", "key")):
                        values = conn.execute(f"SELECT id,name,type,client,hostname,created,datastr FROM {table} WHERE {key}=?", (row,)).fetchone()
                        created = bucket["created"] if table == "buckets" else bucket["created"].replace("T", " ", 1)
                        self.assertEqual(values, (bucket["id"], bucket["name"], bucket["type"], bucket["client"], bucket["hostname"], created, encoded(bucket["data"]).decode()))
                    expected_sql = []
                    expected_peewee = []
                    for event in events:
                        digest.update(encoded(event) + b"\n")
                        start = micros(datetime.fromisoformat(event["timestamp"]))
                        payload = encoded(event["data"]).decode()
                        expected_sql.append((start, start + int(event["duration"] * 1_000_000), payload))
                        expected_peewee.append((event["timestamp"].replace("T", " ", 1), event["duration"], payload))
                    self.assertEqual(sql.execute("SELECT starttime,endtime,datastr FROM events WHERE bucketrow=? ORDER BY id", (row,)).fetchall(), expected_sql)
                    self.assertEqual(peewee.execute("SELECT timestamp,duration,datastr FROM eventmodel WHERE bucket_id=? ORDER BY id", (row,)).fetchall(), expected_peewee)
            self.assertEqual(digest.hexdigest(), first["semantic_sha256"])
            for item in first["files"]:
                data = (root / "first" / item["path"]).read_bytes()
                self.assertEqual(item["bytes"], len(data))
                self.assertEqual(item["sha256"], hashlib.sha256(data).hexdigest())

    def test_peewee_datetime_range(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "fixture"
            generate(root, count=24, scenario="dst")
            lower = AUTUMN - timedelta(hours=1)
            upper = AUTUMN + timedelta(hours=1)
            buckets = json.loads((root / "export.json").read_bytes())["buckets"]
            first = next(iter(buckets.values()))["events"]
            expected = sorted((str(datetime.fromisoformat(event["timestamp"])),) for event in first if lower <= datetime.fromisoformat(event["timestamp"]) < upper)
            self.assertGreater(len(expected), 0)
            with closing(sqlite3.connect(root / "peewee.sqlite")) as db:
                actual = db.execute("SELECT timestamp FROM eventmodel WHERE bucket_id=1 AND timestamp >= ? AND timestamp < ? ORDER BY timestamp", (str(lower), str(upper))).fetchall()
            self.assertEqual(actual, expected)

    def test_edge_cases(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for scenario, count, buckets in (("empty", 0, 0), ("empty-bucket", 0, 1), ("dst", 24, 5), ("overlap", 24, 5), ("arbitrary", 24, 5), ("privacy", 24, 5), ("damaged", 24, 5)):
                with self.subTest(scenario=scenario):
                    manifest = generate(root / scenario, scenario=scenario, count=count)
                    self.assertEqual(manifest["events"], count)
                    self.assertEqual(manifest["bucket_count"], buckets)
                    values = list(json.loads((root / scenario / "export.json").read_bytes())["buckets"].values())
                    self.assertEqual(sum(len(b["events"]) for b in values), count)
                    if count == 0:
                        with closing(sqlite3.connect(root / scenario / "python-sqlite.sqlite")) as db:
                            self.assertEqual(db.execute("SELECT COUNT(*) FROM buckets").fetchone(), (buckets,))
                            self.assertEqual(db.execute("SELECT COUNT(*) FROM events").fetchone(), (0,))
                        continue
                    events = values[0]["events"]
                    if scenario == "dst":
                        self.assertEqual([datetime.fromisoformat(e["timestamp"]) for e in events[:4]], [SPRING - timedelta(seconds=1), SPRING, AUTUMN - timedelta(minutes=30), AUTUMN + timedelta(minutes=30)])
                    if scenario == "overlap":
                        self.assertGreater(datetime.fromisoformat(events[0]["timestamp"]) + timedelta(seconds=events[0]["duration"]), datetime.fromisoformat(events[1]["timestamp"]))
                    if scenario == "arbitrary":
                        self.assertEqual(events[0]["data"]["extra"]["items"], [None, True, -7, 2.5, "синтетика"])
                    if scenario == "privacy":
                        self.assertEqual(events[0]["data"]["synthetic_sensitive_marker"], "SYNTHETIC_PRIVATE_DO_NOT_LEAK")
                    if scenario == "damaged":
                        with closing(sqlite3.connect(root / scenario / "corrupt.sqlite")) as db:
                            with self.assertRaises(sqlite3.DatabaseError):
                                db.execute("PRAGMA integrity_check").fetchall()
                        with self.assertRaises(json.JSONDecodeError):
                            json.loads((root / scenario / "truncated.json").read_bytes())
                        with closing(sqlite3.connect(root / scenario / "malformed-data.sqlite")) as db:
                            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                            with self.assertRaises(json.JSONDecodeError):
                                json.loads(db.execute("SELECT datastr FROM events WHERE id=1").fetchone()[0])
                        invalid = json.loads((root / scenario / "invalid-data.json").read_bytes())
                        invalid_bucket = next(iter(invalid["buckets"].values()))
                        self.assertEqual(invalid_bucket["type"], "currentwindow")
                        self.assertEqual(invalid_bucket["events"][0]["duration"], -1)

    def test_bounds_and_output_safety(self):
        self.assertEqual([PRESETS[k] for k in ("small", "medium", "large")], [100_000, 1_000_000, 10_000_000])
        with TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "refused"
            for options in ({"count": 10_000_001}, {"count": -1}, {"seed": -1}, {"scenario": "empty", "count": 1}, {"scenario": "damaged", "count": 1001}, {"count": 100_000, "max_bytes": 2 * 1024**2}, {"max_seconds": 0}):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    generate(target, **options)
                self.assertFalse(target.exists())
            with self.assertRaises(ValueError):
                generate(REPO / "never-created")
            target.mkdir()
            marker = target / "existing.txt"
            marker.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                generate(target)
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
