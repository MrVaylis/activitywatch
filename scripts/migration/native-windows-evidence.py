#!/usr/bin/env python3
"""Собирает проверяемый инвентарь уже построенных native Windows x64 артефактов."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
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
    if (not all(result.values()) or result["rust"] != rust or not rust.startswith("rustc 1.99.0 ")
            or not result["cargo"].startswith("cargo 1.99.0 ")
            or result["bun"] != bun or result["node"] != node
            or TARGET not in result["windows_target"].splitlines()):
        raise ValueError("Unexpected build toolchain")
    result["python"] = sys.version
    result["image_pin_status"] = "unverified-tags-and-apt-packages"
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


def npm_components(path: Path) -> list[dict]:
    components = []
    for key, entry in sorted(bun_lock(path)["packages"].items()):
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


def make_sbom(root: Path, version: str) -> dict:
    # Консервативный полный lock-инвентарь, включая build/dev/другие targets.
    candidates = [*cargo_components(root / LOCKS[0]), *npm_components(root / LOCKS[1])]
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
        toolchain = collect_toolchain(args.rust, args.bun, args.node)
        sbom = make_sbom(args.root, args.version)
        if source_provenance(args.root, args.revision, args.snapshot) != provenance:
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
                "toolchain": toolchain, "binaries": files, "webui": webui,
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
