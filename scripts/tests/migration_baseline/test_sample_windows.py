import importlib.util
import csv
import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def load_sampler():
    spec = importlib.util.spec_from_file_location("sample_windows", Path(__file__).with_name("sample_windows.py"))
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sampler = load_sampler()


def test_stable_tree_cpu_is_delta_over_wall_time():
    key = (10, 1.0)
    old = sampler.Snapshot(2.0, 100, 70, {key: 10.0})
    new = sampler.Snapshot(4.0, 120, 80, {key: 11.0})
    row = sampler.sample_row(new, old, 4)
    assert row["private_bytes"] == 120
    assert row["process_count"] == 1
    assert json.loads(row["process_identities"]) == [[10, 1.0]]
    assert row["cpu_seconds_delta"] == 1.0
    assert row["cpu_pct_core"] == 50.0
    assert row["cpu_pct_machine"] == 12.5
    assert row["process_set_stable"] is True


def test_pid_reuse_and_churn_do_not_report_complete_cpu():
    old = sampler.Snapshot(1.0, 100, 70, {(10, 1.0): 3.0})
    new = sampler.Snapshot(2.0, 100, 70, {(10, 2.0): 0.1})
    row = sampler.sample_row(new, old, 4)
    assert row["process_set_stable"] is False
    assert row["cpu_pct_machine"] is None
    assert row["cpu_seconds_delta"] is None


def test_first_sample_has_no_cpu_interval():
    current = sampler.Snapshot(1.0, 100, 70, {(10, 1.0): 3.0})
    row = sampler.sample_row(current, None, 4)
    assert row["cpu_pct_core"] is None
    assert row["process_set_stable"] is None


def test_nonmonotonic_counters_are_rejected():
    key = (10, 1.0)
    old = sampler.Snapshot(1.0, 100, 70, {key: 3.0})
    new = sampler.Snapshot(2.0, 100, 70, {key: 2.0})
    with pytest.raises(ValueError, match="backwards"):
        sampler.sample_row(new, old, 4)
    with pytest.raises(ValueError, match="clock"):
        sampler.sample_row(old, new, 4)


def test_root_that_exits_during_enumeration_invalidates_sample():
    checks = iter((True, False))
    root = SimpleNamespace(pid=42, create_time=lambda: 1.0, is_running=lambda: next(checks))
    tree = sampler.ProcessTree(SimpleNamespace(Process=lambda pid: root), [42])
    with pytest.raises(RuntimeError, match="root disappeared"):
        tree.collect(0.0)


def test_discovered_child_that_exits_invalidates_sample():
    child = SimpleNamespace(pid=43, create_time=lambda: 2.0, is_running=lambda: False)
    root = SimpleNamespace(pid=42, create_time=lambda: 1.0, is_running=lambda: True, children=lambda recursive: [child])
    tree = sampler.ProcessTree(SimpleNamespace(Process=lambda pid: root), [42])
    with pytest.raises(RuntimeError, match="exited during enumeration"):
        tree.collect(0.0)


@pytest.mark.skipif(platform.system() != "Windows", reason="requires Windows process counters")
def test_windows_sampler_smoke(tmp_path):
    psutil = pytest.importorskip("psutil")
    output = tmp_path / "run"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    root = psutil.Process(child.pid)
    try:
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("sample_windows.py")),
             "--pid", str(child.pid), "--source-sha", "0" * 40,
             "--fixture-sha256", hashlib.sha256(b"sampler-smoke").hexdigest(),
             "--scenario", "sampler-smoke", "--confirm-synthetic",
             "--output", str(output), "--samples", "4", "--interval", "0.3",
             "--warmup", "0.1"],
            timeout=10,
            check=False,
        )
        assert result.returncode == 0
        metadata = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
        with (output / "samples.csv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert metadata["status"] == "COMPLETE" and metadata["samples_written"] == 4
        assert metadata["schema_version"] == 2
        assert metadata["root_identities"] == [[child.pid, root.create_time()]]
        assert len(rows) == 4
        expected_processes = 1 + len(root.children(recursive=True))
        assert all(int(row["process_count"]) == expected_processes for row in rows)
        assert all(len(json.loads(row["process_identities"])) == expected_processes for row in rows)
        assert all(int(row["private_bytes"]) > 0 for row in rows)
        assert all(row["process_set_stable"] == "True" for row in rows[1:])
        assert all(float(row["cpu_pct_machine"]) >= 0 for row in rows[1:])
    finally:
        descendants = root.children(recursive=True) if root.is_running() else []
        for proc in reversed(descendants):
            if proc.is_running():
                proc.terminate()
        if root.is_running():
            root.terminate()
        child.wait(timeout=5)
        _, alive = psutil.wait_procs(descendants, timeout=5)
        assert not alive, "synthetic sampler smoke left processes running"
