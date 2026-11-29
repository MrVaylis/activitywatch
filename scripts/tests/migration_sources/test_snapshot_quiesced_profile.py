import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "migration" / "snapshot_quiesced_profile.py"
SPEC = importlib.util.spec_from_file_location("snapshot_quiesced_profile", SCRIPT)
snapshot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(snapshot)


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.addCleanup(self.temp.cleanup)
        self.data = self.root / "data"
        self.data.mkdir()
        self.config = self.root / "paths.toml"
        self.config.write_text("[paths]\n", encoding="utf-8")
        with sqlite3.connect(self.data / "sqlite.db") as connection:
            connection.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, value TEXT)")
            connection.execute("INSERT INTO events VALUES (1, 'fixture')")
        connection.close()
        (self.data / "sqlite.db-wal.fixture").write_bytes(b"synthetic sidecar")
        (self.data / "empty").mkdir()
        self.destination = self.root / "backup"
        self.sources = {"data": self.data, "discovery": self.config}

    def create(self):
        return snapshot.create_snapshot(self.sources, self.destination, quiesced=True)

    def test_snapshot_and_reverify_full_payload(self):
        result = self.create()
        self.assertEqual(result["files"], 3)
        self.assertEqual(result, snapshot.verify_snapshot(self.destination))
        self.assertTrue((self.destination / "payload/data/empty").is_dir())
        self.assertEqual((self.destination / "payload/discovery").read_bytes(), self.config.read_bytes())
        with sqlite3.connect(self.destination / "payload/data/sqlite.db") as connection:
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone(), ("ok",))
            self.assertEqual(connection.execute("SELECT * FROM events").fetchall(), [(1, "fixture")])
        connection.close()

    def test_refuses_without_quiescence_and_never_overwrites(self):
        with self.assertRaisesRegex(snapshot.SnapshotError, "quiescence"):
            snapshot.create_snapshot(self.sources, self.destination, quiesced=False)
        self.assertFalse(self.destination.exists())
        self.create()
        with self.assertRaisesRegex(snapshot.SnapshotError, "new absolute path"):
            self.create()

    def test_detects_corruption_and_unexpected_file(self):
        self.create()
        target = self.destination / "payload/discovery"
        target.write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(snapshot.SnapshotError, "payload mismatch"):
            snapshot.verify_snapshot(self.destination)
        target.write_bytes(self.config.read_bytes())
        (self.destination / "payload/data/extra").write_bytes(b"extra")
        with self.assertRaisesRegex(snapshot.SnapshotError, "payload mismatch"):
            snapshot.verify_snapshot(self.destination)

    def test_refuses_nested_backup_and_duplicate_source(self):
        with self.assertRaisesRegex(snapshot.SnapshotError, "disjoint"):
            snapshot.create_snapshot(self.sources, self.data / "backup", quiesced=True)
        with self.assertRaisesRegex(snapshot.SnapshotError, "disjoint"):
            snapshot.create_snapshot({"first": self.data, "second": self.data}, self.destination, quiesced=True)
        with self.assertRaisesRegex(snapshot.SnapshotError, "duplicate"):
            snapshot.parse_sources(["data=a", "data=b"])

    def test_incomplete_snapshot_is_not_accepted(self):
        self.create()
        (self.destination / "COMPLETE").rename(self.destination / "INCOMPLETE")
        with self.assertRaisesRegex(snapshot.SnapshotError, "completion marker"):
            snapshot.verify_snapshot(self.destination)

    def test_symlink_is_rejected_if_platform_allows_creation(self):
        link = self.data / "alias"
        try:
            link.symlink_to(self.config)
        except OSError as error:
            self.skipTest(f"symlink creation unavailable: {type(error).__name__}")
        with self.assertRaisesRegex(snapshot.SnapshotError, "reparse point"):
            self.create()


if __name__ == "__main__":
    unittest.main()
