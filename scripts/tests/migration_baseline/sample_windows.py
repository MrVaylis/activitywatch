"""Сбор сырых метрик Q1/Q3 для явно заданного дерева тестовых процессов Windows."""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class Snapshot:
    elapsed: float
    private_bytes: int
    working_set_bytes: int
    cpu_seconds: dict[tuple[int, float], float]


def sample_row(current: Snapshot, previous: Snapshot | None, logical_cpus: int) -> dict:
    if logical_cpus < 1:
        raise ValueError("logical_cpus must be positive")
    row = {
        "elapsed_seconds": current.elapsed,
        "process_count": len(current.cpu_seconds),
        "process_identities": json.dumps(sorted(current.cpu_seconds), separators=(",", ":")),
        "private_bytes": current.private_bytes,
        "working_set_bytes": current.working_set_bytes,
        "process_set_stable": None,
        "cpu_seconds_delta": None,
        "cpu_pct_core": None,
        "cpu_pct_machine": None,
    }
    if previous is None:
        return row
    elapsed = current.elapsed - previous.elapsed
    if elapsed <= 0:
        raise ValueError("sample clock must increase")
    stable = current.cpu_seconds.keys() == previous.cpu_seconds.keys()
    row["process_set_stable"] = stable
    # При смене состава дерева CPU за интервал недоступен полностью.
    if not stable:
        return row
    deltas = [current.cpu_seconds[k] - previous.cpu_seconds[k] for k in current.cpu_seconds]
    if any(delta < 0 for delta in deltas):
        raise ValueError("process CPU counter went backwards")
    total = sum(deltas)
    row["cpu_seconds_delta"] = total
    row["cpu_pct_core"] = total / elapsed * 100
    row["cpu_pct_machine"] = row["cpu_pct_core"] / logical_cpus
    return row


class ProcessTree:
    def __init__(self, psutil, pids: list[int]):
        self.psutil = psutil
        self.roots = [psutil.Process(pid) for pid in pids]
        self.root_identities = {(proc.pid, proc.create_time()) for proc in self.roots}
        self.known: dict[tuple[int, float], object] = {}

    def collect(self, started: float) -> Snapshot:
        for root in self.roots:
            if not root.is_running():
                raise RuntimeError("a required root process exited or its PID was reused")
        # Сохраняем ранее обнаруженных потомков, даже если их родитель завершился.
        alive = {key: proc for key, proc in self.known.items() if proc.is_running()}
        parents = [*self.roots, *alive.values()]
        for parent in parents:
            if not parent.is_running():
                raise RuntimeError("a required root disappeared during enumeration" if parent in self.roots else "a measured process exited during enumeration")
            for proc in [parent, *parent.children(recursive=True)]:
                if not proc.is_running():
                    raise RuntimeError("a measured process exited during enumeration")
                alive[(proc.pid, proc.create_time())] = proc
        if not self.root_identities.issubset(alive):
            raise RuntimeError("a required root disappeared during enumeration")
        if any(proc.pid == os.getpid() for proc in alive.values()):
            raise RuntimeError("the measured tree includes the sampler itself")
        self.known = alive
        private_bytes = 0
        working_set_bytes = 0
        cpu_seconds = {}
        for identity, proc in alive.items():
            # Любая гонка завершения или ошибка доступа прерывает run: неполный
            # снимок нельзя использовать как валидный суммарный замер.
            if not proc.is_running():
                raise RuntimeError("a measured process exited during collection")
            with proc.oneshot():
                memory = proc.memory_info()
                cpu = proc.cpu_times()
            if not proc.is_running():
                raise RuntimeError("a measured process exited during collection")
            private_bytes += memory.private
            working_set_bytes += memory.rss
            cpu_seconds[identity] = cpu.user + cpu.system
        if any(not root.is_running() for root in self.roots):
            raise RuntimeError("a required root exited during collection")
        return Snapshot(time.monotonic() - started, private_bytes, working_set_bytes, cpu_seconds)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hex_digest(length: int):
    def validate(value: str) -> str:
        if not re.fullmatch(rf"[0-9a-fA-F]{{{length}}}", value):
            raise argparse.ArgumentTypeError(f"expected {length} hexadecimal characters")
        return value.lower()
    return validate


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, action="append", required=True)
    parser.add_argument("--source-sha", type=hex_digest(40), required=True)
    parser.add_argument("--fixture-sha256", type=hex_digest(64), required=True)
    parser.add_argument("--scenario", choices=("idle", "activity", "afk", "ingest", "query", "import", "soak", "sampler-smoke"), required=True)
    parser.add_argument("--output", type=Path, required=True, help="new directory for CSV and metadata")
    parser.add_argument("--confirm-synthetic", action="store_true", required=True, help="assert all supplied PIDs belong to an isolated synthetic run")
    parser.add_argument("--samples", type=int, default=1800)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--warmup", type=float, default=300.0)
    args = parser.parse_args()
    if len(set(args.pid)) != len(args.pid) or any(pid <= 0 or pid == os.getpid() for pid in args.pid):
        parser.error("PIDs must be positive, unique and different from the sampler PID")
    if not 2 <= args.samples <= 259201 or not 0.1 <= args.interval <= 60 or not 0 <= args.warmup <= 3600:
        parser.error("samples/interval/warmup outside supported ranges")
    return args


def main() -> int:
    args = parse_args()
    if platform.system() != "Windows":
        raise SystemExit("This sampler requires Windows process counters")
    try:
        import psutil
    except ImportError:
        raise SystemExit("Install psutil in an isolated environment (see baseline/BENCHMARKS.md)") from None
    tree = ProcessTree(psutil, args.pid)
    logical_cpus = psutil.cpu_count(logical=True)
    if not logical_cpus:
        raise SystemExit("Logical CPU count unavailable")
    args.output.mkdir(parents=True, exist_ok=False)
    metadata = {
        "schema_version": 2,
        "status": "INCOMPLETE",
        "source_sha": args.source_sha,
        "fixture_sha256": args.fixture_sha256,
        "scenario": args.scenario,
        "started_utc": utc_now(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "psutil": psutil.__version__,
        "logical_cpus": logical_cpus,
        "root_pids": args.pid,
        "root_identities": sorted(tree.root_identities),
        "samples_requested": args.samples,
        "interval_seconds": args.interval,
        "warmup_seconds": args.warmup,
        "samples_written": 0,
        "unstable_intervals": 0,
    }
    meta_path = args.output / "metadata.json"
    meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    try:
        time.sleep(args.warmup)
        started = time.monotonic()
        previous = None
        with (args.output / "samples.csv").open("x", encoding="utf-8", newline="") as stream:
            writer = None
            for index in range(args.samples):
                delay = started + index * args.interval - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                current = tree.collect(started)
                row = sample_row(current, previous, logical_cpus)
                if writer is None:
                    writer = csv.DictWriter(stream, fieldnames=list(row))
                    writer.writeheader()
                writer.writerow(row)
                stream.flush()
                metadata["samples_written"] += 1
                if row["process_set_stable"] is False:
                    metadata["unstable_intervals"] += 1
                previous = current
        metadata["status"] = "COMPLETE"
    except (Exception, KeyboardInterrupt) as error:
        # Не сохраняем произвольный текст исключения: он может содержать локальные пути.
        metadata["error_type"] = type(error).__name__
        print(f"Sampling incomplete: {type(error).__name__}")
        return 1
    finally:
        metadata["finished_utc"] = utc_now()
        meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
