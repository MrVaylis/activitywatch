"""Проверки генератора и его эталонов. Engine и импорт здесь не запускаются."""

import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / "migration" / "archive_fixtures.py"
SPEC = importlib.util.spec_from_file_location("archive_fixtures", SCRIPT)
fixtures = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixtures)


def compact(value, sort=False):
    return json.dumps(value, ensure_ascii=False, sort_keys=sort, separators=(",", ":")).encode()


def nanos(utc):
    whole, fraction = utc.removesuffix("Z").split(".")
    instant = datetime.fromisoformat(whole).replace(tzinfo=timezone.utc)
    return int(instant.timestamp()) * 10**9 + int(fraction.ljust(9, "0"))


class ArchiveFixturesTest(unittest.TestCase):
    def generate(self, case):
        stream = tempfile.TemporaryFile()
        self.addCleanup(stream.close)
        summary = fixtures.write_fixture(case, stream)
        stream.seek(0)
        return summary, stream

    def read_parts(self, stream, summary, bad_sha=None):
        header = stream.readline()
        manifest = json.loads(header.decode("utf-8"))
        self.assertEqual(header, compact(manifest) + b"\n")
        self.assertEqual(list(manifest), ["format", "parts"])
        self.assertEqual(manifest["format"], "awarchive-1")
        parts = manifest["parts"]
        self.assertEqual(len(parts), summary["parts"])
        self.assertTrue(1 <= len(parts) <= 4096)
        metadata = {}
        previous = None
        total = count = 0
        for i, spec in enumerate(parts):
            self.assertEqual(list(spec), ["bytes", "sha256", "events"])
            self.assertRegex(spec["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(0 < spec["bytes"] <= 2 * 1024**2)
            self.assertTrue(0 <= spec["events"] <= 4096)
            raw = stream.read(spec["bytes"])
            self.assertEqual(len(raw), spec["bytes"])
            self.assertEqual(hashlib.sha256(raw).hexdigest() != spec["sha256"], i == bad_sha)
            part = json.loads(raw.decode("utf-8"))
            self.assertEqual(compact(part), raw)
            self.assertEqual(list(part), ["buckets"])
            ((key, bucket),) = part["buckets"].items()
            events = bucket.pop("events")
            self.assertEqual(len(events), spec["events"])
            self.assertEqual(set(bucket), {"id", "type", "client", "hostname", "created",
                                           "data", "metadata", "last_updated"})
            self.assertEqual(bucket["id"], key)
            self.assertEqual(bucket["metadata"], {"start": None, "end": None})
            self.assertIsNone(bucket["last_updated"])
            if key != previous:
                self.assertNotIn(key, metadata)
                metadata[key] = bucket
                previous = key
            self.assertEqual(metadata[key], bucket)
            for event in events:
                self.assertEqual(set(event), {"timestamp", "duration", "duration_ns", "data"})
                self.assertRegex(event["duration_ns"], r"^[1-9][0-9]*$")
                self.assertEqual(event["duration"], int(event["duration_ns"]) / 10**9)
                self.assertRegex(event["timestamp"], r"\.\d{9}Z$")
            total += len(raw)
            count += len(events)
            yield bucket, events, len(raw)
        self.assertEqual(stream.read(1), b"")
        self.assertEqual(total, summary["bytes"])
        self.assertEqual(count, summary["events"])
        self.assertEqual(set(metadata), set(summary["buckets"]))
        self.assertLessEqual(len(metadata), 128)
        self.assertLessEqual(count, 1_000_000)
        self.assertLessEqual(total, 256 * 1024**2)

    def test_counts_exact_bounds_and_semantic_hash(self):
        for count in (4095, 4096, 4097, 100000):
            with self.subTest(count=count):
                summary, stream = self.generate(str(count))
                self.assertEqual(summary["expected"], "accept")
                hashes = []
                sizes = []
                for bucket, events, _ in self.read_parts(stream, summary):
                    sizes.append(len(events))
                    for event in events:
                        index = count - 1 - len(hashes)
                        start = nanos(event["timestamp"])
                        duration = int(event["duration_ns"])
                        self.assertEqual(start, 1704067200123456789 + index * 2000000001)
                        self.assertEqual(duration, 1000000001 + index)
                        self.assertEqual(event["data"]["extra"]["index"], index)
                        row = compact([start, duration, event["data"]], sort=True)
                        hashes.append(hashlib.sha256(row).digest())
                full, rest = divmod(count, 4096)
                self.assertEqual(sizes, [4096] * full + ([rest] if rest else []))
                self.assertEqual(summary["events"], count)
                bounds = summary["buckets"][bucket["id"]]
                self.assertEqual(bounds["events"], count)
                self.assertEqual(bounds["start"], "2024-01-01T00:00:00.123456789Z")
                self.assertEqual(nanos(bounds["end"]),
                                 1704067201123456790 + (count - 1) * 2000000002)
                digest = hashlib.sha256(compact(bucket, sort=True) + b"".join(sorted(hashes)))
                self.assertEqual(bounds["semantic_sha256"], digest.hexdigest())
                self.assertEqual(summary["semantic_sha256"], hashlib.sha256(digest.digest()).hexdigest())

    def test_large_data_and_exact_part_byte_limit(self):
        summary, stream = self.generate("large")
        parts = list(self.read_parts(stream, summary))
        self.assertEqual([len(events) for _, events, _ in parts], [5, 5, 1])
        self.assertEqual([size for _, _, size in parts[:2]], [2097152, 2097152])
        self.assertGreater(summary["bytes"], 4 * 1024**2)
        sizes = [len(compact(event["data"])) for _, events, _ in parts for event in events]
        self.assertEqual(max(sizes), 512 * 1024 - 16 * 1024)

    def test_research_only_last_event_changes_with_valid_checksums(self):
        good, stream = self.generate("research")
        bad, other = self.generate("research-invalid-last")
        self.assertEqual(good["expected"], "accept")
        self.assertEqual(bad["expected"], "reject-research")
        first, second = self.read_parts(stream, good)
        bad_first, bad_second = self.read_parts(other, bad)
        self.assertEqual(first, bad_first)
        self.assertEqual(first[0], second[0])
        self.assertEqual(second[0], bad_second[0])
        self.assertEqual(first[0]["id"], "aw-watcher-window_research-participant")
        self.assertEqual(first[0]["type"], "currentwindow")
        self.assertEqual(first[0]["client"], "aw-watcher-window")
        self.assertEqual(first[0]["data"], {})
        self.assertEqual([len(first[1]), len(second[1])], [4096, 2])
        a, b = {"app": "app-1.exe"}, {"app": "app-2.exe"}
        allowed = (a, b, {"app": "firefox.exe", "title": "excluded"})
        self.assertTrue(all(e["data"] in allowed for e in first[1]))
        self.assertEqual([e["data"] for e in first[1][:2]], [a, b])
        self.assertEqual([e["data"] for e in second[1]], [b, a])
        expected = second[1].copy()
        expected[-1] = dict(expected[-1], data=dict(a, title="synthetic-invalid"))
        self.assertEqual(bad_second[1], expected)
        self.assertNotEqual(good["semantic_sha256"], bad["semantic_sha256"])

    def test_tamper_changes_one_byte_only_without_rehashing(self):
        original, source = self.generate("4097")
        tamper, changed = self.generate("tamper")
        self.assertEqual(tamper["expected"], "reject-sha256")
        self.assertEqual(original["semantic_sha256"], tamper["semantic_sha256"])
        prefix, app, suffix = source.read().rpartition(b"fixture.exe")
        self.assertTrue(app)
        self.assertEqual(changed.read(), prefix + b"fixturE.exe" + suffix)
        changed.seek(0)
        list(self.read_parts(changed, tamper, bad_sha=1))

    def test_multi_empty_and_duplicates(self):
        summary, stream = self.generate("multi")
        first, second, empty, repeated = self.read_parts(stream, summary)
        self.assertEqual(first[0], second[0])
        self.assertEqual(empty[1], [])
        self.assertIsNone(summary["buckets"]["empty"]["start"])
        self.assertIsNone(summary["buckets"]["empty"]["end"])
        self.assertEqual(len(repeated[1]), 2)
        self.assertEqual(repeated[1][0], repeated[1][1])
        self.assertEqual(summary["events"], 4099)

    def test_reproducibility_and_repartition(self):
        first, source = self.generate("4097")
        second, repeat = self.generate("4097")
        self.assertEqual(source.read(), repeat.read())
        self.assertEqual(first, second)
        with patch.object(fixtures, "MAX_PART_EVENTS", 1000):
            smaller, _ = self.generate("4097")
        self.assertEqual(smaller["parts"], 5)
        self.assertEqual(smaller["semantic_sha256"], first["semantic_sha256"])

    def test_cli_writes_one_file_and_preserves_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "пример.awarchive"
            with patch("sys.argv", [str(SCRIPT), "4095", str(path)]), patch("sys.stdout", io.StringIO()) as out:
                fixtures.main()
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["events"], 4095)
            with path.open("rb") as stream:
                list(self.read_parts(stream, summary))
            original = path.read_bytes()
            with patch("sys.argv", [str(SCRIPT), "4096", str(path)]), patch("sys.stderr", io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    fixtures.main()
            self.assertEqual(error.exception.code, 2)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_aggregate_limits_before_output(self):
        self.assertEqual((fixtures.MAX_PARTS, fixtures.MAX_EVENTS, fixtures.MAX_BUCKETS,
                          fixtures.MAX_TOTAL_BYTES), (4096, 1000000, 128, 268435456))
        # Уменьшаем пороги до границ multi без записи сотен МиБ.
        summary, _ = self.generate("multi")
        limits = dict(MAX_PARTS=4, MAX_EVENTS=4099, MAX_BUCKETS=3, MAX_TOTAL_BYTES=summary["bytes"])
        with patch.multiple(fixtures, **limits):
            self.assertEqual(self.generate("multi")[0], summary)
        for name, value in limits.items():
            with self.subTest(limit=name), patch.object(fixtures, name, value - 1):
                output = io.BytesIO()
                with self.assertRaises(ValueError):
                    fixtures.write_fixture("multi", output)
                self.assertEqual(output.getvalue(), b"")


if __name__ == "__main__":
    unittest.main()
