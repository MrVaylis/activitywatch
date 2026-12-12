#!/usr/bin/env python3
"""Формирует подписанные Windows x64 installer/portable из проверенного native build evidence."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import runpy
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


BINARIES = ("aw-engine.exe", "aw-agent.exe")
LOCKS = {"Cargo.lock", "webui/bun.lock"}
BUILD_FILES = {*BINARIES, "native-build-evidence.json", "sbom.cdx.json", "native-windows.iss", "LICENSE.txt"}
STAGE_FILES = (BUILD_FILES - {"native-windows.iss"}) | {"release-info.json"}
PORTABLE_LAUNCHER = "ActivityWatch.cmd"
LAUNCH_COMMAND = b'@echo off\r\nsetlocal DisableDelayedExpansion\r\n"%~dp0aw-agent.exe" launch --profile default\r\nexit /b %errorlevel%\r\n'
ROOT = Path(__file__).resolve().parents[2]
HEX256 = re.compile(r"[0-9a-f]{64}")
REVISION = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"v?[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?(?:\+[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?")
ADAPTERS = {
    "sign-pe": ("native-windows-tools.py", "sign"),
    "verify-pe": ("native-windows-tools.py", "verify"),
    "installer-extractor": ("native-windows-tools.py", "extract"),
    "installer-builder": ("native-windows-inno.py",),
    "manifest-signer": ("native-manifest-signature.py", "sign"),
    "manifest-verifier": ("native-manifest-signature.py", "verify"),
}
TOOLCHAIN_FIELDS = {"rust", "rust_verbose", "cargo", "bun", "node", "mingw_gcc",
                    "mingw_ld", "mingw_ar", "windows_target", "python", "image_pin_status"}
TOOL_HASH_NAMES = {"rustc", "cargo", "bun", "node", "x86_64-w64-mingw32-gcc",
                   "x86_64-w64-mingw32-ld", "x86_64-w64-mingw32-ar", "python3"}


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def regular(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def inventory(directory: Path, names: set[str]) -> dict:
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Invalid package directory")
    if getattr(directory.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("Package directory is a reparse point")
    entries = {path.name: path for path in directory.iterdir()}
    if set(entries) != names or any(not regular(path) for path in entries.values()):
        raise ValueError("Unexpected package file set or non-regular file")
    return {name: {"sha256": sha256(path), "size": path.stat().st_size}
            for name, path in sorted(entries.items())}


def require_inventory(directory: Path, expected: dict) -> None:
    if inventory(directory, set(expected)) != expected:
        raise ValueError("Package files changed after verification")


def check_pe(path: Path, *, installer: bool = False) -> None:
    if not regular(path):
        raise ValueError(f"Missing regular PE file: {path.name}")
    size = path.stat().st_size
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise ValueError(f"Invalid PE file: {path.name}")
        offset = struct.unpack_from("<I", header, 60)[0]
        if offset < 64 or offset > size - 24:
            raise ValueError(f"Invalid PE offset: {path.name}")
        stream.seek(offset)
        pe = stream.read(24)
        machine, count = struct.unpack_from("<HH", pe, 4)
        optional_size, flags = struct.unpack_from("<HH", pe, 20)
        if (pe[:4] != b"PE\0\0" or not 1 <= count <= 96 or not flags & 0x0002
                or flags & 0x2000 or optional_size < 96 or offset + 24 + optional_size + count * 40 > size):
            raise ValueError(f"Invalid executable COFF header: {path.name}")
        optional = stream.read(optional_size)
        magic = struct.unpack_from("<H", optional)[0]
        architectures = {(0x8664, 0x20B)}
        if installer:
            architectures.add((0x14C, 0x10B))
        if (machine, magic) not in architectures:
            raise ValueError(f"Unexpected PE architecture: {path.name}")
        minimum = 112 if magic == 0x20B else 96
        if optional_size < minimum:
            raise ValueError(f"Truncated optional PE header: {path.name}")
        directory_count = struct.unpack_from("<I", optional, minimum - 4)[0]
        entry = struct.unpack_from("<I", optional, 16)[0]
        image_size, header_size = struct.unpack_from("<II", optional, 56)
        if (directory_count > 16 or minimum + directory_count * 8 > optional_size
                or not entry or not image_size or not offset + 24 + optional_size + count * 40 <= header_size <= size):
            raise ValueError(f"Invalid optional PE header: {path.name}")
        ranges = []
        executable_entry = False
        for _ in range(count):
            section = stream.read(40)
            virtual_size, address, raw_size, raw_offset = struct.unpack_from("<IIII", section, 8)
            characteristics = struct.unpack_from("<I", section, 36)[0]
            if address + max(virtual_size, raw_size) > image_size:
                raise ValueError(f"Section exceeds PE image: {path.name}")
            if raw_size:
                end = raw_offset + raw_size
                if raw_offset < header_size or end > size or any(raw_offset < b and a < end for a, b in ranges):
                    raise ValueError(f"Invalid PE section file range: {path.name}")
                ranges.append((raw_offset, end))
            if address <= entry < address + min(raw_size, virtual_size or raw_size) and characteristics & 0x20000000:
                executable_entry = True
        if not executable_entry:
            raise ValueError(f"Missing executable entrypoint: {path.name}")


def pe_imports(path: Path) -> list[str]:
    """Прямые и отложенные импорты PE32+. Динамическая загрузка требует отдельной приёмки."""
    check_pe(path)
    with path.open("rb") as stream:
        stream.seek(60)
        stream.seek(struct.unpack("<I", stream.read(4))[0])
        coff = stream.read(24)
        count = struct.unpack_from("<H", coff, 6)[0]
        optional = stream.read(struct.unpack_from("<H", coff, 20)[0])
        n = struct.unpack_from("<I", optional, 108)[0]
        sections = [struct.unpack_from("<IIII", stream.read(40), 8) for _ in range(count)]

        def read_rva(rva, size, *, string=False):
            matches = [(offset + rva - start, raw - (rva - start))
                       for _, start, raw, offset in sections if start <= rva < start + raw]
            if len(matches) != 1 or (not string and matches[0][1] < size):
                raise ValueError("Invalid PE import address")
            offset, available = matches[0]
            stream.seek(offset)
            data = stream.read(min(size, available))
            if len(data) != min(size, available):
                raise ValueError("Truncated PE import data")
            return data

        names = set()
        for index, stride, name_offset in ((1, 20, 12), (13, 32, 4)):
            if index >= n:
                continue
            address, length = struct.unpack_from("<II", optional, 112 + index * 8)
            if not address and not length:
                continue
            if not address or not stride <= length <= 16 * 1024 * 1024:
                raise ValueError("Invalid PE import directory")
            for pos in range(0, min(length // stride, 4096) * stride, stride):
                entry = read_rva(address + pos, stride)
                if not any(entry):
                    break
                if index == 13 and struct.unpack_from("<I", entry)[0] != 1:
                    raise ValueError("Unsupported delay import format")
                name_rva = struct.unpack_from("<I", entry, name_offset)[0]
                dll, nul, _ = read_rva(name_rva, 256, string=True).partition(b"\0")
                if not nul or not re.fullmatch(rb"[a-z0-9_][a-z0-9_.-]*\.dll", dll.lower()):
                    raise ValueError("Invalid PE DLL name")
                names.add(dll.decode("ascii").lower())
            else:
                raise ValueError("Missing PE import terminator")
        if not names:
            raise ValueError("No native PE imports")
        return sorted(names)


def pe_signing_layout(path: Path, *, installer: bool) -> tuple[int, int, int, int, int]:
    check_pe(path, installer=installer)
    with path.open("rb") as stream:
        stream.seek(60)
        offset = struct.unpack("<I", stream.read(4))[0] + 24
        stream.seek(offset)
        optional = stream.read(152)
    magic = struct.unpack_from("<H", optional)[0]
    minimum = 112 if magic == 0x20B else 96
    if struct.unpack_from("<I", optional, minimum - 4)[0] < 5:
        raise ValueError("PE security directory slot is missing")
    security = minimum + 4 * 8
    cert_offset, cert_size = struct.unpack_from("<II", optional, security)
    return offset + 64, offset + security, cert_offset, cert_size, path.stat().st_size


def normalized_pe_prefix(path: Path, size: int, checksum: int, security: int) -> str:
    # Сравнение исходного payload; это не реализация Authenticode hash.
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for start, end in ((0, checksum), (checksum + 4, security), (security + 8, size)):
            stream.seek(start)
            remaining = end - start
            while remaining:
                data = stream.read(min(remaining, 1024 * 1024))
                if not data:
                    raise ValueError("PE changed while reading")
                digest.update(data)
                remaining -= len(data)
    return digest.hexdigest()


def sign_pe_file(args: argparse.Namespace, path: Path, *, installer: bool = False) -> dict:
    checksum, security, cert_offset, cert_size, size = pe_signing_layout(path, installer=installer)
    if cert_offset or cert_size:
        raise ValueError("Expected unsigned PE input")
    digest = normalized_pe_prefix(path, size, checksum, security)
    run_tool([args.sign_pe, *args.sign_pe_arg, str(path)], f"Sign {path.name}")
    new_checksum, new_security, cert_offset, cert_size, final_size = pe_signing_layout(path, installer=installer)
    if ((new_checksum, new_security) != (checksum, security) or not size <= cert_offset <= size + 7
            or cert_offset % 8 or cert_size < 8 or cert_offset + cert_size != final_size
            or normalized_pe_prefix(path, size, checksum, security) != digest):
        raise ValueError("Signer changed PE payload or did not append certificate table")
    with path.open("rb") as stream:
        stream.seek(size)
        if stream.read(cert_offset - size) != bytes(cert_offset - size):
            raise ValueError("Nonzero padding before PE certificate table")
    return {"unsigned_size": size, "normalized_prefix_sha256": digest}


def release_edition(version: str) -> str:
    if re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+-research", version):
        return "research"
    if "research" in version.lower():
        raise ValueError("Incompatible build evidence for Research Edition")
    return "standard"


def check_evidence(directory: Path, expected_digest: str, expected_revision: str, expected_snapshot: str,
                   source_root: Path = ROOT) -> dict:
    evidence_path = directory / "native-build-evidence.json"
    if not regular(evidence_path) or evidence_path.stat().st_size > 256 * 1024:
        raise ValueError("Invalid build evidence file")
    raw = evidence_path.read_bytes()
    if not HEX256.fullmatch(expected_digest) or hashlib.sha256(raw).hexdigest() != expected_digest:
        raise ValueError("Build evidence does not match independently approved digest")
    evidence = json.loads(raw)
    if not isinstance(evidence, dict):
        raise ValueError("Invalid build evidence object")
    if (evidence.get("schema") != 4 or evidence.get("target") != "x86_64-pc-windows-gnu"
            or len(evidence.get("version", "")) > 96 or not VERSION.fullmatch(evidence.get("version", ""))
            or evidence.get("edition") != release_edition(evidence["version"])
            or not REVISION.fullmatch(expected_revision) or evidence.get("revision") != expected_revision
            or not HEX256.fullmatch(expected_snapshot) or evidence.get("source_snapshot_sha256") != expected_snapshot):
        raise ValueError("Incompatible build evidence")
    webui = evidence.get("webui")
    identity = f"aw-native:{evidence['version'].removeprefix('v')}:{expected_revision}:{expected_snapshot}"
    if (not isinstance(webui, dict) or set(webui) != {"build_id", "version_manifest", "version_manifest_sha256"}
            or webui["build_id"] != identity or not isinstance(webui["version_manifest"], str)
            or not isinstance(webui["version_manifest_sha256"], str)
            or not HEX256.fullmatch(webui["version_manifest_sha256"])):
        raise ValueError("Missing or incompatible WebUI release evidence")
    manifest_bytes = webui["version_manifest"].encode("utf-8")
    if (not 0 < len(manifest_bytes) <= 4096
            or hashlib.sha256(manifest_bytes).hexdigest() != webui["version_manifest_sha256"]
            or json.loads(manifest_bytes) != {"version": identity}):
        raise ValueError("WebUI version manifest does not match release evidence")
    source_manifest = evidence["source_manifest"]
    if not isinstance(source_manifest, str):
        raise ValueError("Invalid source manifest text")
    lines = source_manifest.splitlines()
    if (hashlib.sha256(source_manifest.encode("utf-8")).hexdigest() != evidence["source_manifest_sha256"]
            or lines[:5] != [f"root_commit={expected_revision}", "root_dirty=false", "root_status_sha256=none",
                            f"source_snapshot_sha256={expected_snapshot}", "submodules:"]
            or not lines[5:] or (lines[5:] != ["none"] and
                any(not re.fullmatch(r" [0-9a-f]{40} .+", line) for line in lines[5:]))):
        raise ValueError("Build evidence lacks matching clean source manifest")
    locks = evidence.get("locks", {})
    if set(locks) != LOCKS or any(not HEX256.fullmatch(value) for value in locks.values()):
        raise ValueError("Missing pinned lockfile evidence")
    toolchain = evidence.get("toolchain", {})
    if (set(toolchain) != TOOLCHAIN_FIELDS | {"tool_sha256", "environment"}
            or any(not isinstance(toolchain[key], str) or not toolchain[key].strip() for key in TOOLCHAIN_FIELDS)
            or not isinstance(toolchain["tool_sha256"], dict)
            or set(toolchain["tool_sha256"]) != TOOL_HASH_NAMES
            or any(not isinstance(value, str) or not HEX256.fullmatch(value) for value in toolchain["tool_sha256"].values())
            or toolchain["image_pin_status"] != "locked-inputs-runtime-unattested"
            or toolchain["rust"] != "rustc 1.99.0 (b940084d7 2026-09-28)" or not toolchain["cargo"].startswith("cargo 1.99.0 ")
            or toolchain["bun"] != "1.4.2" or toolchain["node"] != "v22.17.0"
            or "x86_64-pc-windows-gnu" not in toolchain["windows_target"].splitlines()):
        raise ValueError("Missing or incompatible compiler/toolchain evidence")
    inputs = evidence.get("packaging_inputs", {})
    if set(inputs) != {"native-windows.iss", "LICENSE.txt"}:
        raise ValueError("Missing snapshot packaging inputs")
    for name, digest in inputs.items():
        if not regular(directory / name) or not HEX256.fullmatch(digest) or sha256(directory / name) != digest:
            raise ValueError(f"Packaging input digest mismatch: {name}")
    native_graph = evidence.get("native_graph_sha256")
    if not isinstance(native_graph, str) or not HEX256.fullmatch(native_graph):
        raise ValueError("Missing native graph identity")
    provenance = {key: evidence[key] for key in ("source_manifest", "source_manifest_sha256", "locks",
                                                 "native_graph_sha256", "packaging_inputs", "builder_inputs", "toolchain")}
    source_digest = hashlib.sha256(json.dumps(provenance, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    if source_digest != evidence.get("source_preflight_sha256"):
        raise ValueError("Source preflight digest mismatch")
    if set(evidence.get("binaries", {})) != set(BINARIES):
        raise ValueError("Unexpected native binary set")
    for name in BINARIES:
        _, _, cert_offset, cert_size, _ = pe_signing_layout(directory / name, installer=False)
        if cert_offset or cert_size:
            raise ValueError("Expected unsigned PE input")
        if evidence["binaries"][name] != sha256(directory / name):
            raise ValueError(f"Binary digest mismatch: {name}")
    if evidence.get("pe_imports") != {name: pe_imports(directory / name) for name in BINARIES}:
        raise ValueError("PE imports differ from build evidence")
    sbom = directory / "sbom.cdx.json"
    if not regular(sbom) or sbom.stat().st_size > 16 * 1024 * 1024 or evidence.get("sbom_sha256") != sha256(sbom):
        raise ValueError("SBOM digest mismatch or invalid file")
    check_source_inventory(source_root, evidence, sbom.read_bytes())
    return evidence


def check_source_inventory(source_root: Path, evidence: dict, sbom: bytes) -> None:
    # Код генератора берём только из дерева самого упаковщика. Из snapshot
    # читаются данные, включая оба lockfile и pin именно штатного графа.
    generator = runpy.run_path(str(ROOT / "scripts/migration/native-windows-evidence.py"))
    inputs = generator["builder_inputs"](source_root)
    if evidence["builder_inputs"] != inputs or inputs != generator["builder_inputs"](ROOT):
        raise ValueError("Builder inputs differ from trusted packaging checkout")
    generator["check_environment"](inputs["pins"], evidence["toolchain"]["environment"])
    pin = source_root / generator["GRAPH_PIN"]
    if not regular(pin) or pin.read_text(encoding="ascii").strip() != evidence["native_graph_sha256"]:
        raise ValueError("Standard native graph pin mismatch")
    for name, relative in generator["PACKAGING_INPUTS"].items():
        if generator["source_file_sha256"](source_root / relative) != evidence["packaging_inputs"][name]:
            raise ValueError(f"Packaging input differs from source snapshot: {name}")

    def check_locks() -> None:
        for name, digest in evidence["locks"].items():
            if generator["source_file_sha256"](source_root / name) != digest:
                raise ValueError(f"SBOM lockfile digest mismatch: {name}")

    check_locks()
    expected_bom = generator["make_sbom"](source_root, evidence["version"], evidence["pe_imports"])
    check_locks()
    if not expected_bom["components"] or json.loads(sbom) != expected_bom:
        raise ValueError("SBOM does not match the complete pinned lockfile inventory")


def run_tool(command: list[str], name: str) -> bytes:
    # Обёртки подписи получают только путь файла; секреты остаются в среде signer/HSM.
    result = subprocess.run(command, check=False, stdin=subprocess.DEVNULL, capture_output=True, timeout=900)
    if result.returncode:
        raise ValueError(f"{name} failed (exit {result.returncode})")
    return result.stdout


def tool_report(command: list[str], name: str) -> dict:
    report = json.loads(run_tool(command, name))
    if not isinstance(report, dict):
        raise ValueError(f"{name} returned no verification object")
    return report


def verify_pe(args: argparse.Namespace, path: Path) -> None:
    digest = sha256(path)
    report = tool_report([args.verify_pe, *args.verify_pe_arg, str(path),
                          args.expected_authenticode_sha256], "Verify Authenticode")
    if (report.get("valid") is not True or report.get("chain_verified") is not True
            or report.get("timestamp_verified") is not True
            or report.get("signer_sha256") != args.expected_authenticode_sha256
            or report.get("file_sha256") != digest or sha256(path) != digest):
        raise ValueError("Authenticode identity, timestamp or file digest mismatch")


def verify_manifest(args: argparse.Namespace, manifest: Path, signature: Path) -> None:
    digest = sha256(manifest)
    signature_digest = sha256(signature)
    report = tool_report([args.manifest_verifier, *args.manifest_verifier_arg, str(manifest),
                          str(signature), args.expected_manifest_key_sha256], "Verify update manifest")
    if (report.get("valid") is not True or report.get("key_sha256") != args.expected_manifest_key_sha256
            or report.get("manifest_sha256") != digest or report.get("signature_sha256") != signature_digest
            or sha256(manifest) != digest or sha256(signature) != signature_digest):
        raise ValueError("Manifest signer identity or signed bytes mismatch")


def publish_new_directory(source: Path, destination: Path) -> None:
    # Windows rename не заменяет существующий каталог. Linux требует RENAME_NOREPLACE.
    if os.name == "nt":
        source.rename(destination)
        return
    if sys.platform != "linux":
        raise ValueError("Atomic no-clobber directory publication is unavailable")
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, "renameat2", None)
    if rename is None:
        raise ValueError("renameat2 is unavailable")
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def zip_stage(stage: Path, output: Path, expected: dict, edition: str = "standard") -> None:
    folder = {"standard": "ActivityWatch", "research": "ActivityWatch-Research"}[edition]
    require_inventory(stage, expected)
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(expected):
            path = stage / name
            info = zipfile.ZipInfo(f"{folder}/{path.name}", (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            # Размер уже известен. Обычным файлам не нужны заголовки ZIP64.
            info.file_size = expected[name]["size"]
            with path.open("rb") as source, archive.open(info, "w") as destination:
                shutil.copyfileobj(source, destination)
    with zipfile.ZipFile(output) as archive:
        if archive.namelist() != [f"{folder}/{name}" for name in sorted(expected)] or archive.testzip() is not None:
            raise ValueError("Portable archive integrity verification failed")
        for name, entry in expected.items():
            with archive.open(f"{folder}/{name}") as stream:
                if (archive.getinfo(f"{folder}/{name}").file_size != entry["size"]
                        or hashlib.file_digest(stream, "sha256").hexdigest() != entry["sha256"]):
                    raise ValueError("Portable payload digest mismatch")
    require_inventory(stage, expected)


def review_template(evidence: dict, digest: str, sbom: dict) -> dict:
    # По одному отпечатку рассмотренного текста лицензии на пакет и системную DLL.
    licenses = {}
    for component in sbom["components"]:
        if "purl" in component:
            licenses[component["purl"]] = None
        elif component["type"] == "library":
            licenses["windows:" + component["name"]] = None
    return {"schema": 1, "evidence_sha256": digest, "sbom_sha256": evidence["sbom_sha256"],
            "product_license_sha256": evidence["packaging_inputs"]["LICENSE.txt"],
            "builder_lock_sha256": evidence["builder_inputs"]["lock_sha256"],
            "trust_test_log_sha256": [None, None], "license_text_sha256": licenses,
            "clean_builds_and_cache_reviewed": False, "builder_provenance_reviewed": False,
            "runtime_dependencies_and_licenses_approved": False}


def compare_builds(first: Path, second: Path, expected: dict) -> None:
    if first.samefile(second):
        raise ValueError("Two distinct build directories required")
    other = inventory(second, BUILD_FILES)
    changed = [name for name in sorted(expected)
               if other[name] != expected[name] or (first / name).samefile(second / name)]
    if changed:
        raise ValueError("Different or shared unsigned build files: " + ", ".join(changed))


def check_signing_review(args, approved: Path, evidence: dict, expected: dict) -> None:
    compare_builds(args.input, args.repeat_input, expected)
    if (not regular(args.review) or args.review.stat().st_size > 4 * 1024 * 1024
            or not HEX256.fullmatch(args.expected_review_sha256)):
        raise ValueError("Missing signing review")
    raw = args.review.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.expected_review_sha256:
        raise ValueError("Signing review digest mismatch")
    review = json.loads(raw)
    sbom = json.loads((approved / "sbom.cdx.json").read_bytes())
    template = review_template(evidence, args.expected_evidence_sha256, sbom)
    logs = review["trust_test_log_sha256"]
    licenses = review["license_text_sha256"]
    if (not isinstance(logs, list) or len(logs) != 2 or logs[0] == logs[1]
            or not isinstance(licenses, dict) or set(licenses) != set(template["license_text_sha256"])
            or any(not isinstance(value, str) or not HEX256.fullmatch(value) or value == "0" * 64
                   for value in [*logs, *licenses.values()])):
        raise ValueError("Incomplete trust-test or license review")
    template.update(trust_test_log_sha256=logs, license_text_sha256=licenses,
                    clean_builds_and_cache_reviewed=True, builder_provenance_reviewed=True,
                    runtime_dependencies_and_licenses_approved=True)
    if json.dumps(review, sort_keys=True) != json.dumps(template, sort_keys=True):
        raise ValueError("Signing review is not approved for this candidate")
    # Внешние материалы адресуются только по SHA-256 и не попадают в поставку.
    for digest in set(licenses.values()):
        path = args.review_files / digest
        if not regular(path) or not path.stat().st_size or sha256(path) != digest:
            raise ValueError("License text digest mismatch")
    samples = [item["hashes"][0]["content"] for item in sbom["components"]
               if item.get("purl", "").startswith("pkg:cargo/serde@") and item.get("hashes")]
    if len(samples) != 1:
        raise ValueError("Missing or ambiguous Cargo cache sample")
    for index, digest in enumerate(logs):
        path = args.review_files / digest
        if not regular(path) or sha256(path) != digest:
            raise ValueError("Build log digest mismatch")
        sample = samples[0]
        before = sample if index else f"(?:missing|{sample})"
        receipt = re.compile((f"aw-native-complete evidence={args.expected_evidence_sha256} "
                              f"cache_before={before} cache_after={sample}").encode("ascii"))
        with path.open("rb") as stream:
            matches = sum(bool(receipt.fullmatch(line.rstrip(b"\r\n"))) for line in stream)
        if matches != 1 or sha256(path) != digest:
            raise ValueError("Missing or ambiguous build and cache receipt")


def release(args: argparse.Namespace) -> None:
    source = args.input.absolute()
    destination = args.output.absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError("Release output must not already exist")
    if not destination.parent.is_dir():
        raise ValueError("Release parent must exist")
    if any(not HEX256.fullmatch(value) for value in
           (args.expected_authenticode_sha256, args.expected_manifest_key_sha256,
            args.expected_evidence_sha256, args.expected_compiler_sha256)):
        raise ValueError("Expected SHA-256 fingerprints and evidence digest are required")
    source_inventory = inventory(source, BUILD_FILES)
    with tempfile.TemporaryDirectory(prefix="aw-native-stage-", dir=destination.parent) as temp:
        work = Path(temp)
        approved = work / "approved"
        approved.mkdir()
        for filename in sorted(BUILD_FILES):
            shutil.copyfile(source / filename, approved / filename)
        require_inventory(approved, source_inventory)
        evidence = check_evidence(approved, args.expected_evidence_sha256, args.expected_revision,
                                  args.expected_snapshot, args.source_root)
        version = evidence["version"]
        edition = release_edition(version)
        if edition != getattr(args, "edition", "standard"):
            raise ValueError("Selected edition does not match build evidence")
        check_signing_review(args, approved, evidence, source_inventory)
        launch = LAUNCH_COMMAND if edition == "standard" else LAUNCH_COMMAND.replace(
            b"--profile default", b"--profile research --port 5667")
        name = f"activitywatch-native-{version}-windows-x86_64"
        stage = work / "stage"
        stage.mkdir()
        payload = work / "release"
        payload.mkdir()
        for filename in sorted(STAGE_FILES - {"release-info.json"}):
            shutil.copyfile(approved / filename, stage / filename)
        write_json(stage / "release-info.json", {"version": version, "revision": evidence["revision"], "architecture": "x86_64", "edition": edition, "webui_build_id": evidence["webui"]["build_id"]})
        expected = inventory(stage, STAGE_FILES)
        for filename in STAGE_FILES - {"release-info.json"}:
            if expected[filename] != source_inventory[filename]:
                raise ValueError("Approved build input changed during staging")
        pe_integrity = {}
        for filename in BINARIES:
            path = stage / filename
            pe_integrity[filename] = sign_pe_file(args, path)
            expected[filename] = {"sha256": sha256(path), "size": path.stat().st_size}
            require_inventory(stage, expected)
            verify_pe(args, path)
            require_inventory(stage, expected)
        portable = payload / f"{name}.zip"
        installer = payload / f"{name}-setup.exe"
        # Отдельный доверенный extractor должен извлечь весь устанавливаемый payload.
        builder_report = tool_report([args.installer_builder, *args.installer_builder_arg,
                                     str(approved / "native-windows.iss"), str(stage),
                                     version, str(installer), args.expected_compiler_sha256], "Build installer")
        report_fields = {"compiler_sha256", "python", "host"}
        if builder_report.get("host") == "wine":
            report_fields |= {"wine_sha256", "winepath_sha256", "wine_version"}
        if (set(builder_report) != report_fields or builder_report.get("host") not in {"windows", "wine"}
                or builder_report.get("compiler_sha256") != args.expected_compiler_sha256
                or any(not isinstance(value, str) or not value.strip() for value in builder_report.values())
                or any(not HEX256.fullmatch(value) for key, value in builder_report.items() if key.endswith("_sha256"))):
            raise ValueError("Missing or incompatible installer compiler evidence")
        require_inventory(approved, source_inventory)
        require_inventory(stage, expected)
        pe_integrity[installer.name] = sign_pe_file(args, installer, installer=True)
        verify_pe(args, installer)
        installer_digest = sha256(installer)
        extracted = work / "extracted"
        extracted.mkdir()
        run_tool([args.installer_extractor, *args.installer_extractor_arg, str(installer), str(extracted)],
                 "Extract installer payload")
        require_inventory(extracted, expected)
        if sha256(installer) != installer_digest:
            raise ValueError("Installer changed during extraction")
        require_inventory(stage, expected)
        for filename in BINARIES:
            verify_pe(args, stage / filename)
            require_inventory(stage, expected)
        # У агента нет команды по умолчанию. В installer её задаёт ярлык,
        # в portable — относительный launcher с запуском в режиме паузы.
        with (stage / PORTABLE_LAUNCHER).open("xb") as launcher:
            launcher.write(launch)
        portable_files = {**expected, PORTABLE_LAUNCHER: {
            "sha256": hashlib.sha256(launch).hexdigest(), "size": len(launch),
        }}
        zip_stage(stage, portable, portable_files, edition)
        shutil.copyfile(stage / "sbom.cdx.json", payload / "sbom.cdx.json")
        shutil.copyfile(stage / "native-build-evidence.json", payload / "native-build-evidence.json")
        manifest = payload / "update-manifest.json"
        release_files = inventory(payload, {portable.name, installer.name, "sbom.cdx.json", "native-build-evidence.json"})
        if release_files[installer.name]["sha256"] != installer_digest or any(
            release_files[filename] != expected[filename] for filename in ("sbom.cdx.json", "native-build-evidence.json")
        ):
            raise ValueError("Final release files do not match verified payload")
        write_json(manifest, {
            "schema": 4, "version": version, "revision": evidence["revision"],
            "platform": "windows", "architecture": "x86_64", "edition": edition,
            "source_snapshot_sha256": evidence["source_snapshot_sha256"],
            "native_graph_sha256": evidence["native_graph_sha256"],
            "webui": evidence["webui"],
            "authenticode_signer_sha256": args.expected_authenticode_sha256,
            "manifest_key_sha256": args.expected_manifest_key_sha256,
            "signing_review_sha256": args.expected_review_sha256,
            "installer_toolchain": builder_report,
            "pe_signing_integrity": pe_integrity,
            "files": release_files,
            "installer_files": expected,
            "portable_files": portable_files,
        })
        release_files[manifest.name] = {"sha256": sha256(manifest), "size": manifest.stat().st_size}
        signature = payload / "update-manifest.sig"
        run_tool([args.manifest_signer, *args.manifest_signer_arg, str(manifest), str(signature),
                  args.expected_manifest_key_sha256], "Sign update manifest")
        if not regular(signature) or signature.stat().st_size != 64:
            raise ValueError("Manifest signer did not produce a signature")
        release_files[signature.name] = {"sha256": sha256(signature), "size": signature.stat().st_size}
        require_inventory(payload, release_files)
        verify_manifest(args, manifest, signature)
        require_inventory(payload, release_files)
        publish_new_directory(payload, destination)


def compare(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Сравнить две сборки, вывести незаполненный JSON для ревью без подписи")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--repeat-input", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, default=ROOT)
    parser.add_argument("--expected-revision", required=True)
    parser.add_argument("--expected-snapshot", required=True)
    args = parser.parse_args(argv)
    try:
        expected = inventory(args.input, BUILD_FILES)
        digest = expected["native-build-evidence.json"]["sha256"]
        evidence = check_evidence(args.input, digest, args.expected_revision, args.expected_snapshot, args.source_root)
        compare_builds(args.input, args.repeat_input, expected)
        result = review_template(evidence, digest, json.loads((args.input / "sbom.cdx.json").read_bytes()))
        require_inventory(args.input, expected)
        print(json.dumps(result, sort_keys=True, indent=2))
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"Native Windows comparison failed: {error}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["compare"]:
        return compare(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__, epilog="Для сравнения без подписи используйте compare --help")
    parser.add_argument("--edition", choices=["standard", "research"], default="standard")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, default=ROOT,
                        help="Matching source snapshot for lockfiles, standard graph pin, ISS and license")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-evidence-sha256", required=True, help="Independently approved build evidence SHA-256")
    parser.add_argument("--expected-revision", required=True)
    parser.add_argument("--expected-snapshot", required=True)
    parser.add_argument("--repeat-input", type=Path, required=True, help="Second clean unsigned build directory")
    parser.add_argument("--review", type=Path, required=True, help="Completed independent signing review JSON")
    parser.add_argument("--review-files", type=Path, required=True,
                        help="Directory of license texts and two ordered trust-test logs named by SHA-256")
    parser.add_argument("--expected-review-sha256", required=True, help="Independently approved signing review digest")
    parser.add_argument("--expected-authenticode-sha256", required=True, help="Approved SHA-256 fingerprint of signer certificate (DER)")
    parser.add_argument("--expected-manifest-key-sha256", required=True, help="Approved SHA-256 fingerprint of Ed25519 public key (DER SPKI)")
    parser.add_argument("--expected-compiler-sha256", required=True, help="Approved SHA-256 of Inno Setup compiler")
    parser.add_argument("--bundled-tools", action="store_true",
                        help="Use repository adapters for unspecified tools (osslsigncode, ISCC, innoextract, OpenSSL)")
    parser.add_argument("--sign-pe", help="Trusted signer executable; argument: absolute PE path (in-place)")
    parser.add_argument("--verify-pe", help="Trusted Authenticode verifier; arguments: PE, expected fingerprint; stdout: JSON valid, chain_verified, timestamp_verified, signer_sha256, file_sha256")
    parser.add_argument("--installer-builder", help="Trusted installer builder executable; arguments: ISS, stage, version, output, approved compiler SHA-256")
    parser.add_argument("--installer-extractor", help="Trusted offline extractor; arguments: signed installer, empty output directory; extract exact installed payload")
    parser.add_argument("--manifest-signer", help="Trusted detached signature executable; arguments: manifest, signature output, expected fingerprint")
    parser.add_argument("--manifest-verifier", help="Trusted verifier; arguments: manifest, signature, expected fingerprint; stdout: JSON valid, key_sha256, manifest_sha256, signature_sha256")
    for tool in ADAPTERS:
        parser.add_argument(f"--{tool}-arg", action="append", default=[], help="Repeat for non-secret fixed tool arguments")
    args = parser.parse_args(argv)
    for tool, (script, *fixed) in ADAPTERS.items():
        field = tool.replace("-", "_")
        if getattr(args, field):
            continue
        if not args.bundled_tools or getattr(args, field + "_arg"):
            parser.error(f"Specify --{tool} explicitly or select --bundled-tools without custom tool arguments")
        setattr(args, field, sys.executable)
        setattr(args, field + "_arg", ["-I", "-B", "-X", "utf8", str(Path(__file__).resolve().with_name(script)), *fixed])
    try:
        release(args)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        print(f"Native Windows release failed: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
