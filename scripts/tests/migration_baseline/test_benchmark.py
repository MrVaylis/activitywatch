import hashlib
import importlib.util
import json
from datetime import datetime
from pathlib import Path
import sqlite3
import subprocess
import sys


BASELINE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASELINE_DIR))
import benchmark


def load_fixture_generator():
    path = BASELINE_DIR.parent / "migration_fixtures" / "generate.py"
    spec = importlib.util.spec_from_file_location("migration_baseline_fixture_generator", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


fixture_generator = load_fixture_generator()


def test_event_key_matches_activitywatch_millisecond_precision():
    event = {
        "timestamp": "2024-10-27T01:02:00.953582+00:00",
        "duration": 1.25,
        "data": {"marker": "synthetic"},
    }
    same_millisecond = {
        **event,
        "timestamp": "2024-10-27T03:02:00.953999+02:00",
    }
    next_millisecond = {
        **event,
        "timestamp": "2024-10-27T01:02:00.954000+00:00",
    }

    assert benchmark.event_key(event) == benchmark.event_key(same_millisecond)
    assert benchmark.event_key(event) != benchmark.event_key(next_millisecond)


def test_event_key_treats_naive_timestamps_as_utc():
    naive = {"timestamp": "2024-10-27T01:02:00.953582", "duration": 1.25,
             "data": {"marker": "synthetic"}}
    aware = {**naive, "timestamp": "2024-10-27T01:02:00.953582+00:00"}

    assert benchmark.event_key(naive) == benchmark.event_key(aware)


def test_summary_reports_nearest_rank_percentiles():
    small = benchmark.summary(list(range(1, 11)))
    assert small == {"n": 10, "min": 1, "p50": 5, "median": 5.5,
                     "mean": 5.5, "max": 10, "p95": 10}

    large = benchmark.summary(list(range(1, 101)))
    assert large["p95"] == 95
    assert large["p99"] == 99


def test_isolated_environment_discards_inherited_activitywatch_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("AW_HOME", str(tmp_path / "personal"))
    monkeypatch.setenv("AW_DATA_DIR", str(tmp_path / "personal-data"))
    root = tmp_path / "isolated-run"

    env = benchmark.isolated_env(root)

    assert env["AW_HOME"] == str(root)
    assert env["AW_PROFILE"] == benchmark.PROFILE
    assert env["AW_PATHS_FILE"] == str(root / "paths.toml")
    assert "AW_DATA_DIR" not in env
    assert Path(env["USERPROFILE"]) == root / "home"
    assert Path(env["APPDATA"]) == root / "roaming"
    assert Path(env["LOCALAPPDATA"]) == root / "local"
    assert (root / "paths.toml").read_text(encoding="utf-8") == "[paths]\n"


def test_sqlite_semantic_hash_matches_seeded_fixture(tmp_path):
    fixture = tmp_path / "fixture"
    manifest = fixture_generator.generate(
        fixture, seed=42, count=24, scenario="mixed", schemas=("peewee",),
        max_bytes=64 * 1024 * 1024, max_seconds=30,
    )
    bucket_ids = [bucket["id"] for bucket in manifest["buckets"]]

    assert benchmark.sqlite_semantic_sha256(fixture / "peewee.sqlite", bucket_ids) == manifest["semantic_sha256"]


def test_millisecond_semantic_hash_survives_activitywatch_timestamp_normalization(tmp_path):
    fixture = tmp_path / "fixture"
    manifest = fixture_generator.generate(
        fixture, seed=7, count=24, scenario="mixed", schemas=("peewee",),
        max_bytes=64 * 1024 * 1024, max_seconds=30,
    )
    database = fixture / "peewee.sqlite"
    bucket_ids = [bucket["id"] for bucket in manifest["buckets"]]
    expected = benchmark.sqlite_semantic_sha256(database, bucket_ids, normalize_milliseconds=True)

    with sqlite3.connect(database) as connection:
        rows = connection.execute("SELECT id,timestamp FROM eventmodel").fetchall()
        for event_id, timestamp in rows:
            parsed = datetime.fromisoformat(timestamp.replace(" ", "T", 1))
            parsed = parsed.replace(microsecond=(parsed.microsecond // 1000) * 1000)
            connection.execute("UPDATE eventmodel SET timestamp=? WHERE id=?",
                               (parsed.isoformat(sep=" "), event_id))

    actual = benchmark.sqlite_semantic_sha256(database, bucket_ids, normalize_milliseconds=True)
    assert actual == expected


def test_report_and_artifact_manifest_include_file_hashes(tmp_path):
    report = tmp_path / "report.json"
    raw = tmp_path / "samples.csv"
    raw.write_text("sample\n1\n", encoding="utf-8")

    benchmark.write_json(report, {"status": "COMPLETE"})
    benchmark.write_artifact_manifest(tmp_path)

    manifest = json.loads((tmp_path / "artifacts.json").read_text(encoding="utf-8"))
    entries = {item["path"]: item for item in manifest["files"]}
    assert json.loads(report.read_text(encoding="utf-8")) == {"status": "COMPLETE"}
    assert entries["samples.csv"]["sha256"] == hashlib.sha256(raw.read_bytes()).hexdigest()
    assert entries["report.json"]["sha256"] == hashlib.sha256(report.read_bytes()).hexdigest()
    assert not (tmp_path / "report.json.part").exists()


def test_cli_help_does_not_require_runtime_dependencies():
    result = subprocess.run(
        [sys.executable, str(BASELINE_DIR / "benchmark.py"), "--help"],
        capture_output=True, timeout=10, check=False,
    )

    assert result.returncode == 0
    assert b"--startup-runs" in result.stdout
    assert b"--fixture-scenario" in result.stdout


def test_protocol_arguments_accept_full_reference_ranges(tmp_path):
    args = benchmark.parse_args([
        "--output", str(tmp_path / "run"), "--confirm-synthetic",
        "--size", "large", "--seconds", "1800", "--warmup", "300",
        "--queries", "300", "--uncached-queries", "100", "--burst-seconds", "60",
        "--burst-concurrency", "16", "--query-concurrency", "4",
        "--concurrent-ingest-rps", "10", "--concurrent-ingest-seconds", "60",
        "--startup-runs", "100", "--max-seconds", "86400", "--max-disk-mib", "32768",
        "--request-timeout-seconds", "120",
    ])

    assert args.size == "large"
    assert args.seconds == 1800
    assert args.warmup == 300
    assert args.queries == 300
    assert args.uncached_queries == 100
    assert args.burst_concurrency == 16
    assert args.query_concurrency == 4
    assert args.startup_runs == 100
    assert args.request_timeout_seconds == 120
