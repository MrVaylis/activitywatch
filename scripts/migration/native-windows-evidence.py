#!/usr/bin/env python3
"""Собирает проверяемый инвентарь уже построенных native Windows x64 артефактов."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import runpy
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from urllib.parse import quote


TARGET = "x86_64-pc-windows-gnu"
LOCKS = ("Cargo.lock", "webui/bun.lock")
GRAPH_PIN = "scripts/migration/native-windows-graph.sha256"
BINARIES = ("aw-engine.exe", "aw-agent.exe")
PACKAGING_INPUTS = {"LICENSE.txt": "LICENSE.txt", "native-windows.iss": "scripts/package/native-windows.iss"}
SHA256 = re.compile(r"[0-9a-f]{64}")
REVISION = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"v?[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?(?:\+[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?")
INVENTORY_SCOPE = "native-root-cargo-and-bun-lockfiles-including-build-dev-and-other-targets"
TOOL_HASH_NAMES = ("rustc", "cargo", "bun", "node", "x86_64-w64-mingw32-gcc",
                   "x86_64-w64-mingw32-ld", "x86_64-w64-mingw32-ar", "python3")


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_file_sha256(path: Path) -> str:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Expected regular build input: {path.name}")
    return sha256(path)


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


BUILDER = "scripts/migration/rust-builder/native-windows"
BUILDER_LOCK = "7b3690cdd174040695ad7b2aa8d453d72c493142ba6c83ff99c0e5115d0347e3"
BUILD_SCRIPTS = ("scripts/migration/build-native-windows.sh", "scripts/migration/build-trust-test.sh",
                 "scripts/migration/cargo-cache.sh", "scripts/migration/check_native_graph.py",
                 "scripts/migration/native-windows-evidence.py", "scripts/package/native-windows-release.py")


def builder_lock(directory: Path) -> dict:
    path = directory / "builder.lock.json"
    if source_file_sha256(path) != BUILDER_LOCK:
        raise ValueError("Unexpected builder lockfile")
    lock = json.loads(path.read_bytes())
    for name, digest in lock["files"].items():
        if source_file_sha256(directory / name) != digest:
            raise ValueError(f"Builder input changed: {name}")
    return lock


def builder_inputs(root: Path) -> dict:
    lock = builder_lock(root / BUILDER)
    return {"lock_sha256": BUILDER_LOCK, "pins": lock,
            "scripts": {name: source_file_sha256(root / name) for name in BUILD_SCRIPTS}}


def check_environment(lock: dict, environment: dict) -> None:
    if (not isinstance(environment, dict)
            or set(environment) != {"packages", "installed_sha256", "components", "lock_sha256"}
            or environment["lock_sha256"] != BUILDER_LOCK
            or environment["packages"] != lock["debian"]["packages"]
            or not SHA256.fullmatch(environment["installed_sha256"])
            or environment["components"] != sorted(
                ["cargo-x86_64-unknown-linux-gnu", "rustc-x86_64-unknown-linux-gnu",
                 "rust-std-x86_64-unknown-linux-gnu", "rust-std-" + TARGET,
                 "clippy-x86_64-unknown-linux-gnu", "rustfmt-x86_64-unknown-linux-gnu"])):
        raise ValueError("Unexpected builder environment")


def installed_environment(directory: Path = Path("/opt/aw-builder")) -> dict:
    lock = builder_lock(directory)
    if source_file_sha256(directory / "channel.toml") != lock["rust"]["sha256"]:
        raise ValueError("Unexpected Rust distribution manifest")

    def lines(*command):
        return subprocess.run(command, check=True, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=30).stdout.splitlines()

    installed = sorted(lines("dpkg-query", "-W", "-f=${binary:Package}\\t${Version}\\t${db:Status-Status}\\n"))
    packages = {}
    for entry in installed:
        name, version, status = entry.split("\t")
        if status == "installed":
            packages[name.removesuffix(":amd64")] = version
    result = {"lock_sha256": BUILDER_LOCK, "installed_sha256": source_digest({"dpkg": installed}),
              "packages": {name: packages[name] for name in lock["debian"]["packages"]},
              "components": sorted(lines("rustup", "component", "list", "--installed"))}
    check_environment(lock, result)
    return result


def source_provenance(root: Path, revision: str, snapshot: str) -> dict:
    manifest_path = root / ".aw-build-source-manifest"
    info = manifest_path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size > 64 * 1024
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("Invalid source manifest")
    with manifest_path.open("rb") as stream:
        raw = stream.read(64 * 1024 + 1)
    if len(raw) > 64 * 1024:
        raise ValueError("Invalid source manifest size")
    manifest = raw.decode("utf-8")
    lines = manifest.splitlines()
    expected = [f"root_commit={revision}", "root_dirty=false", "root_status_sha256=none",
                f"source_snapshot_sha256={snapshot}", "submodules:"]
    if lines[:5] != expected or not lines[5:] or (
        lines[5:] != ["none"] and any(not re.fullmatch(r" [0-9a-f]{40} .+", line) for line in lines[5:])
    ):
        raise ValueError("Expected clean matching source snapshot with pinned submodules")
    graph_path = root / GRAPH_PIN
    source_file_sha256(graph_path)
    graph = graph_path.read_text(encoding="ascii").strip()
    if not SHA256.fullmatch(graph):
        raise ValueError("Invalid native graph pin")
    return {
        "source_manifest": manifest,
        "builder_inputs": builder_inputs(root),
        "source_manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "locks": {name: source_file_sha256(root / name) for name in LOCKS},
        "native_graph_sha256": graph,
        "packaging_inputs": {name: source_file_sha256(root / path) for name, path in PACKAGING_INPUTS.items()},
    }


def source_digest(provenance: dict) -> str:
    return hashlib.sha256(json.dumps(provenance, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def webui_version_evidence(root: Path, version: str, revision: str, snapshot: str, expected_digest: str) -> dict:
    path = root / "webui/build/_app/version.json"
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 4096
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("Invalid WebUI version manifest")
    with path.open("rb") as stream:
        raw = stream.read(4097)
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) > 4096 or not SHA256.fullmatch(expected_digest) or digest != expected_digest:
        raise ValueError("WebUI version manifest changed after UI build")
    identity = f"aw-native:{version.removeprefix('v')}:{revision}:{snapshot}"
    manifest = raw.decode("utf-8")
    if json.loads(manifest) != {"version": identity}:
        raise ValueError("WebUI version does not match product release and source snapshot")
    return {"build_id": identity, "version_manifest": manifest, "version_manifest_sha256": digest}


def collect_toolchain(rust: str, bun: str, node: str) -> dict:
    commands = {
        "rust": ["rustc", "--version"],
        "rust_verbose": ["rustc", "-vV"],
        "cargo": ["cargo", "--version"],
        "bun": ["bun", "--version"],
        "node": ["node", "--version"],
        "mingw_gcc": ["x86_64-w64-mingw32-gcc", "--version"],
        "mingw_ld": ["x86_64-w64-mingw32-ld", "--version"],
        "mingw_ar": ["x86_64-w64-mingw32-ar", "--version"],
        "windows_target": ["rustup", "target", "list", "--installed"],
    }
    result = {name: subprocess.run(command, check=True, capture_output=True, text=True,
                                   stdin=subprocess.DEVNULL, timeout=30).stdout.strip()
              for name, command in commands.items()}
    if (not all(result.values()) or result["rust"] != rust or rust != "rustc 1.99.0 (b940084d7 2026-09-28)"
            or not result["cargo"].startswith("cargo 1.99.0 ")
            or result["bun"] != bun or result["node"] != node or bun != "1.4.2" or node != "v22.17.0"
            or TARGET not in result["windows_target"].splitlines()):
        raise ValueError("Unexpected build toolchain")
    result["python"] = sys.version
    result["environment"] = installed_environment()
    result["image_pin_status"] = "locked-inputs-runtime-unattested"
    paths = {}
    for name in TOOL_HASH_NAMES:
        if name in {"rustc", "cargo"}:
            path = subprocess.run(["rustup", "which", name], check=True, capture_output=True,
                                  text=True, stdin=subprocess.DEVNULL, timeout=30).stdout.strip()
        else:
            path = sys.executable if name == "python3" else shutil.which(name)
        if not path:
            raise ValueError(f"Missing tool identity: {name}")
        paths[name] = sha256(Path(path).resolve(strict=True))
    result["tool_sha256"] = paths
    return result


def bun_lock(path: Path) -> dict:
    # Bun допускает trailing commas; удаляем их только вне строк.
    text = path.read_text(encoding="utf-8")
    text = re.sub(r'"(?:[^"\\]|\\.)*"|,(?=\s*[}\]])', lambda match: "" if match.group() == "," else match.group(), text)
    return json.loads(text)


def cargo_components(path: Path) -> list[dict]:
    with path.open("rb") as stream:
        packages = tomllib.load(stream)["package"]
    components = []
    for package in packages:
        name, version = package["name"], package["version"]
        component = {"type": "library", "name": name, "version": version,
                     "purl": f"pkg:cargo/{quote(name, safe='')}@{quote(version, safe='')}"}
        source = package.get("source", "")
        checksum = package.get("checksum")
        if source.startswith("registry+") and (not isinstance(checksum, str) or not SHA256.fullmatch(checksum)):
            raise ValueError(f"Missing registry checksum for {name}")
        if checksum:
            if not isinstance(checksum, str) or not SHA256.fullmatch(checksum):
                raise ValueError(f"Invalid Cargo checksum for {name}")
            component["hashes"] = [{"alg": "SHA-256", "content": checksum}]
        component["properties"] = [{"name": "aw:source", "value": source or "workspace/path"}]
        if source.startswith("git+"):
            revision = source.rsplit("#", 1)[-1]
            if not REVISION.fullmatch(revision):
                raise ValueError(f"Missing locked Git revision for {name}")
            component["properties"].append({"name": "aw:gitRevision", "value": revision})
        components.append(component)
    return components


# В tarball oxide присутствуют вложенные зависимости других версий, чем
# перечисленные Bun в lockfile. Учитываем обе группы с разным происхождением.
OXIDE = "@tailwindcss/oxide-wasm32-wasi"
BUNDLED = {
    "@napi-rs/wasm-runtime": ("1.2.2", "MIT", "b8a7e8c0b83ec738c7fe87fcdd9154a2983516ed6a1c8201cb02b0aabd9fcba9"),
    "@tybys/wasm-util": ("0.10.3", "MIT", "3ec0628f72360431325dc5b8c0bb4f0825b7de91dc3d1c0d8b733924b11b1541"),
    "tslib": ("2.8.1", "0BSD", "f414f8f906210261e010c6393a42d144efa6b1e303e89aa8a340b27a3f20cc1a"),
}


def bundled_digest(directory: Path) -> str:
    rows = []
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError("Unexpected bundled link")
        if not path.is_dir():
            rows.append([path.relative_to(directory).as_posix(), source_file_sha256(path)])
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode("ascii")).hexdigest()


def verify_bundled(webui: Path) -> None:
    entry = bun_lock(webui / "bun.lock")["packages"].get(OXIDE)
    if entry is None:
        return
    directory = webui / "node_modules" / OXIDE
    manifest = json.loads((directory / "package.json").read_bytes())
    if (entry[0] != OXIDE + "@4.3.5" or manifest["name"] != OXIDE or manifest["version"] != "4.3.5"):
        raise ValueError("Unreviewed bundled package")
    for name, (version, license_id, digest) in BUNDLED.items():
        package = directory / "node_modules" / name
        data = json.loads((package / "package.json").read_bytes())
        if (data["name"] != name or data["version"] != version or data["license"] != license_id
                or bundled_digest(package) != digest):
            raise ValueError(f"Bundled package mismatch: {name}")


def npm_components(path: Path) -> list[dict]:
    components = []
    packages = bun_lock(path)["packages"]
    if OXIDE in packages:
        if packages[OXIDE][0] != OXIDE + "@4.3.5":
            raise ValueError("Unreviewed bundled package version")
        for name, (version, license_id, digest) in BUNDLED.items():
            components.append({
                "type": "library", "name": name, "version": version,
                "purl": f"pkg:npm/{quote(name, safe='/')}@{version}",
                "licenses": [{"license": {"id": license_id}}],
                "properties": [{"name": "aw:bundledIn", "value": packages[OXIDE][0]},
                               {"name": "aw:treeSha256", "value": digest}],
            })
    for key, entry in sorted(packages.items()):
        if not isinstance(entry, list) or not entry or not isinstance(entry[0], str):
            raise ValueError(f"Unexpected Bun lock entry: {key}")
        name, separator, version = entry[0].rpartition("@")
        if not separator or not name or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+.A-Za-z0-9]*)", version):
            raise ValueError(f"Non-versioned Bun lock entry: {key}")
        component = {"type": "library", "name": name, "version": version,
                     "purl": f"pkg:npm/{quote(name, safe='/')}@{quote(version, safe='')}"}
        integrity = entry[-1]
        component["properties"] = [{"name": "aw:lockEntry", "value": key}]
        if isinstance(integrity, str) and integrity.startswith("sha512-"):
            digest = base64.b64decode(integrity.removeprefix("sha512-"), validate=True)
            if len(digest) != 64:
                raise ValueError(f"Invalid Bun integrity: {key}")
            component["hashes"] = [{"alg": "SHA-512", "content": digest.hex()}]
        else:
            component["properties"].append({"name": "aw:integrityStatus", "value": "not-recorded-or-unsupported"})
        components.append(component)
    return components


def pe_inventory(directory: Path) -> dict:
    # Читаем таблицы PE без запуска бинарников. Один разборщик для сборки и упаковки.
    reader = runpy.run_path(str(Path(__file__).resolve().parents[1] / "package/native-windows-release.py"))
    return {name: reader["pe_imports"](directory / name) for name in BINARIES}


def make_sbom(root: Path, version: str, imports: dict | None = None) -> dict:
    # Консервативный полный lock-инвентарь, включая build/dev/другие targets.
    candidates = [*cargo_components(root / LOCKS[0]), *npm_components(root / LOCKS[1])]
    if imports is not None:
        for name in BINARIES:
            candidates.append({"type": "application", "name": name, "version": version,
                               "properties": [{"name": "aw:peImport", "value": dll} for dll in imports[name]]})
        for dll in sorted(set().union(*imports.values())):
            candidates.append({"type": "library", "name": dll,
                               "properties": [{"name": "aw:source", "value": "pe-import-table"}]})
    unique = {json.dumps(item, sort_keys=True): item for item in candidates}
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
        "metadata": {"component": {"type": "application", "name": "ActivityWatch Native", "version": version},
                     "properties": [{"name": "aw:inventoryScope", "value": INVENTORY_SCOPE},
                                    {"name": "aw:runtimeDependencyClosure", "value": "not-verified"},
                                    {"name": "aw:licenseAudit", "value": "not-performed"}]},
        "components": [unique[key] for key in sorted(unique)],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--binaries", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--rust")
    parser.add_argument("--bun")
    parser.add_argument("--node")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--expected-source-sha256")
    parser.add_argument("--expected-webui-manifest-sha256")
    parser.add_argument("--expected-native-graph-sha256")
    args = parser.parse_args(argv)
    try:
        if (not REVISION.fullmatch(args.revision) or not SHA256.fullmatch(args.snapshot)
                or len(args.version) > 96 or not VERSION.fullmatch(args.version)):
            raise ValueError("Invalid revision, source digest or version")
        research = bool(re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+-research", args.version))
        if ("research" in args.version.lower()) != research or research != (os.environ.get("AW_RESEARCH_EDITION") == "true"):
            raise ValueError("Research Edition does not match product version")
        provenance = source_provenance(args.root, args.revision, args.snapshot)
        if any((args.rust, args.bun, args.node)):
            if not all((args.rust, args.bun, args.node)):
                raise ValueError("Incomplete preflight toolchain")
            provenance["toolchain"] = collect_toolchain(args.rust, args.bun, args.node)
        digest = source_digest(provenance)
        if args.preflight:
            print(digest)
            return 0
        if not all((args.binaries, args.output, args.rust, args.bun, args.node, args.expected_webui_manifest_sha256)) or digest != args.expected_source_sha256:
            raise ValueError("Missing or changed preflight source inputs")
        if args.expected_native_graph_sha256 != provenance["native_graph_sha256"]:
            raise ValueError("Resolved native graph digest differs from approved source pin")
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("Output must be a new directory")
        files = {name: source_file_sha256(args.binaries / name) for name in BINARIES}
        webui = webui_version_evidence(args.root, args.version, args.revision, args.snapshot,
                                       args.expected_webui_manifest_sha256)
        imports = pe_inventory(args.binaries)
        verify_bundled(args.root / "webui")
        sbom = make_sbom(args.root, args.version, imports)
        if source_provenance(args.root, args.revision, args.snapshot) != {
                key: value for key, value in provenance.items() if key != "toolchain"}:
            raise ValueError("Source inputs changed while generating evidence")
        if webui_version_evidence(args.root, args.version, args.revision, args.snapshot,
                                  args.expected_webui_manifest_sha256) != webui:
            raise ValueError("WebUI version manifest changed while generating evidence")
        args.output.mkdir(parents=False)
        try:
            for name in BINARIES:
                shutil.copyfile(args.binaries / name, args.output / name)
                if sha256(args.output / name) != files[name]:
                    raise ValueError("Binary changed while copying")
            for name, path in PACKAGING_INPUTS.items():
                shutil.copyfile(args.root / path, args.output / name)
                if sha256(args.output / name) != provenance["packaging_inputs"][name]:
                    raise ValueError("Packaging source changed while copying")
            write_json(args.output / "sbom.cdx.json", sbom)
            write_json(args.output / "native-build-evidence.json", {
                "schema": 4, "edition": "research" if research else "standard", "version": args.version, "target": TARGET,
                "revision": args.revision, "source_snapshot_sha256": args.snapshot,
                **provenance, "source_preflight_sha256": digest,
                "pe_imports": imports, "binaries": files, "webui": webui,
                "sbom_sha256": sha256(args.output / "sbom.cdx.json"),
            })
        except (OSError, ValueError, KeyError):
            shutil.rmtree(args.output)
            raise
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"native Windows evidence: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
