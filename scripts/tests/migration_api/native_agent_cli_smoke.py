"""Изолированный Windows smoke CLI Agent и двух независимых native Engine.

Проверка не запускает сборщики, tray, автозапуск или операции с глобальными
профильными блокировками. Она не является полной платформенной приёмкой G4/G5.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

from native_consumers_smoke import Engine, free_port, isolated_env


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def build_identity(manifest: Path, source: str, agent: Path, engine: Path) -> dict:
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    require(metadata.get("schema") == 4 and metadata.get("edition") == "standard",
            "expected Standard native Windows build evidence schema 4")
    require(metadata.get("revision") == source and metadata.get("target") == "x86_64-pc-windows-gnu",
            "build evidence revision or target mismatch")
    for binary in (agent, engine):
        require(metadata.get("binaries", {}).get(binary.name) == sha256(binary),
                f"build evidence hash mismatch: {binary.name}")
    require(bool(metadata.get("webui", {}).get("build_id")), "embedded WebUI build identity missing")
    return metadata


class ManagedFixtureEngine(Engine):
    """Только новый AW_HOME, проверенный native-paths и собственный stdin pipe."""

    def __init__(self, binary: Path, directory: Path, stack: ExitStack):
        directory.mkdir()
        home = directory / "home"
        config = directory / "paths.toml"
        config.write_text("[paths]\n", encoding="utf-8")
        # Windows Known Folder API требует корректный текущий USERPROFILE.
        # Изоляция managed Engine обеспечивается AW_HOME/AW_PATHS_FILE и
        # обязательной проверкой всех разрешённых путей до запуска процесса.
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("AW_")}
        self.port = free_port()
        self.identity = None
        env.update(AW_HOME=str(home), AW_PATHS_FILE=str(config), AW_ENGINE_PORT=str(self.port))
        profile = "synthetic-smoke"
        paths = subprocess.run([str(binary), "native-paths", profile], cwd=directory, env=env,
                               capture_output=True, encoding="utf-8", timeout=15, check=True)
        modules = json.loads(paths.stdout)["modules"]
        require(not home.exists(), "native-paths unexpectedly created the fixture home")
        require(all(Path(path).resolve().is_relative_to(home.resolve())
                    for module in modules.values() for path in module.values()), "native paths escaped fixture")
        expected = modules["aw-engine"]["data"]
        self.process = subprocess.Popen([str(binary), "serve-managed", profile, expected],
                                        cwd=directory, env=env, stdin=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.graceful = False
        stack.callback(self.close)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            require(self.process.poll() is None, "fixture Engine exited during startup")
            try:
                info = self.request("/info")
                require(info.get("durable_writes") is True and re.fullmatch(r"[a-f0-9]{32}", info["profile_id"]),
                        "invalid Engine readiness response")
                self.identity, self.version = info["profile_id"], info["product_version"]
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("fixture Engine readiness timed out")

    def close(self):
        if self.process.stdin is not None:
            self.process.stdin.close()
        try:
            self.graceful = self.process.wait(timeout=20) == 0
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
            self.graceful = False


def run_case(report: dict, agent: Path, work: Path, name: str, args: list[str],
             *, success: bool, expected: str | None = None) -> str:
    started = time.monotonic()
    result = subprocess.run([str(agent), *args], cwd=work, env=isolated_env(work),
                            capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    stdout = result.stdout.strip()
    case = {"id": name, "exit_code": result.returncode,
            "elapsed_ms": round((time.monotonic() - started) * 1000),
            "stdout": stdout, "stderr": result.stderr.strip(), "status": "FAIL"}
    report["cases"].append(case)
    require((result.returncode == 0) == success, f"{name}: unexpected exit code")
    if expected is not None:
        require(expected in (stdout if success else result.stderr), f"{name}: expected diagnostic missing")
    case["status"] = "PASS"
    return stdout


def smoke(agent: Path, engine: Path, output: Path, report: dict) -> None:
    work = output / "fixture"
    work.mkdir()
    good = work / "exclude.json"
    bad = work / "invalid.json"
    good.write_text(json.dumps(["СИНТЕТИЧЕСКИЙ МАРКЕР"], ensure_ascii=False), encoding="utf-8")
    bad.write_text('{"not_an_array": true}', encoding="utf-8")
    absent = work / "must-not-be-created"

    def call(name, *args, success=True, expected=None):
        return run_case(report, agent, work, name, list(args), success=success, expected=expected)

    help_text = call("help", "--help")
    require(all(command in help_text for command in ("capabilities", "launch", "profile", "status", "flush")),
            "CLI help does not expose required commands")
    capabilities = call("capabilities", "capabilities")
    require(all(item in capabilities for item in ("interactive_windows_agent=true", "collection_default=paused",
                "remote_delivery=unsupported", "raw_input=unsupported")), "unsafe or incomplete capabilities")
    version = call("product-version", "product-version")
    require(bool(version) and not version.endswith("-research"), "expected Standard product version")

    base = ("launch", "--check-config", "--profile", "synthetic-smoke")
    checked = "launch_arguments=valid privacy_filters=valid collection_default=paused"
    call("default-paused", *base, expected=checked)
    call("afk-min-boundaries", *base, "--collect-afk", "--threshold-seconds", "15", "--poll-seconds", "2", expected=checked)
    call("activity-max-boundaries", *base, "--collect-activity", "--threshold-seconds", "3600", "--poll-seconds", "30", expected=checked)
    call("window-valid", *base, "--collect-window", "--allow-app", "synthetic-editor.exe",
         "--exclude-title-file", str(good), expected=checked)
    call("deprecated-resume-stays-paused", *base, "--resume-pending", expected=checked)
    call("window-missing-allowlist", *base, "--collect-window", success=False, expected="allowlist")
    call("window-full-path", *base, "--collect-window", "--allow-app", r"C:\synthetic\editor.exe",
         success=False, expected="basenames")
    call("window-exclusion-conflict", *base, "--collect-window", "--allow-app", "synthetic-editor.exe",
         "--exclude-app", "synthetic-editor.exe", success=False, expected="allowlist")
    call("window-filter-without-module", *base, "--allow-app", "synthetic-editor.exe", success=False, expected="window consent")
    call("window-invalid-title-json", *base, "--collect-window", "--allow-app", "synthetic-editor.exe",
         "--exclude-title-file", str(bad), success=False, expected="Invalid title exclusion file")
    call("afk-out-of-range", *base, "--threshold-seconds", "14", success=False)
    call("poll-out-of-range", *base, "--poll-seconds", "31", success=False)
    call("port-zero", *base, "--port", "0", success=False)
    call("reserved-profile", "launch", "--check-config", "--profile", "con", success=False,
         expected="Invalid managed profile name")
    call("missing-queue", "status", "--queue-dir", str(absent), success=False)
    call("invalid-identity", "init", "--queue-dir", str(absent), "--profile-id", "invalid", success=False)
    require(not absent.exists(), "invalid CLI operations created a queue")

    # Клиент только читает identity. Engine принимает private stdin для штатного
    # завершения, а native-paths до запуска проверяется на выход из fixture.
    with ExitStack() as cleanup:
        a = ManagedFixtureEngine(engine, work / "engine-a", cleanup)
        b = ManagedFixtureEngine(engine, work / "engine-b", cleanup)
        report["engine_pids"] = [a.process.pid, b.process.pid]
        require(a.identity != b.identity and a.port != b.port, "isolated Engine identities must differ")
        require(a.version == b.version == version, "Agent and Engine product versions differ")
        for instance in (a, b):
            info = instance.request("/info")
            require(info.get("embedded_webui") is True and info.get("webui_build_id") == report["webui_build_id"],
                    "running embedded WebUI identity differs from build evidence")
        require(call("profile-a", "profile", "--port", str(a.port)) == a.identity, "wrong profile A identity")
        require(call("profile-b", "profile", "--port", str(b.port)) == b.identity, "wrong profile B identity")
        require(a.request("/buckets")["buckets"] == {} and b.request("/buckets")["buckets"] == {},
                "CLI validation or discovery unexpectedly created buckets")
    require(a.process.poll() is not None and b.process.poll() is not None, "fixture Engine processes were not stopped")
    report["fixture_engine_processes_stopped"] = True
    require(a.graceful and b.graceful, "fixture Engine graceful shutdown failed")
    report["fixture_engine_graceful_shutdown"] = True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", type=lambda p: Path(p).resolve(strict=True), required=True)
    parser.add_argument("--engine", type=lambda p: Path(p).resolve(strict=True), required=True)
    parser.add_argument("--source-sha", required=True, help="expected exact native build revision")
    parser.add_argument("--build-evidence", type=lambda p: Path(p).resolve(strict=True), required=True)
    parser.add_argument("--output", type=Path, required=True, help="new evidence directory")
    parser.add_argument("--confirm-synthetic", required=True, action="store_true")
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        parser.error("requires Windows and enabled Python assertions")
    if not re.fullmatch(r"[0-9a-f]{40}", args.source_sha):
        parser.error("expected full source SHA")
    if args.agent.name.lower() != "aw-agent.exe" or args.engine.name.lower() != "aw-engine.exe":
        parser.error("expected the actual aw-agent.exe and aw-engine.exe artifacts")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "status": "INCOMPLETE", "source_sha": args.source_sha,
              "agent_sha256": sha256(args.agent), "engine_sha256": sha256(args.engine),
              "build_evidence_sha256": sha256(args.build_evidence),
              "started_utc": datetime.now(timezone.utc).isoformat(), "cases": [],
              "collection_enabled": False, "autostart_changed": False,
              "scope": "CLI validation and synthetic Engine profile discovery; no tray or live collectors"}
    try:
        metadata = build_identity(args.build_evidence, args.source_sha, args.agent, args.engine)
        report["source_snapshot_sha256"] = metadata["source_snapshot_sha256"]
        report["webui_build_id"] = metadata["webui"]["build_id"]
        smoke(args.agent, args.engine, output, report)
        report["status"] = "PASS"
        return 0
    except Exception as error:
        report["status"] = "FAIL"
        report["error"] = str(error)
        return 1
    finally:
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        (output / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"CLI smoke: {report['status']}; {sum(c['status'] == 'PASS' for c in report['cases'])} cases passed")


if __name__ == "__main__":
    raise SystemExit(main())
