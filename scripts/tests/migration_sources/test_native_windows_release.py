"""Офлайн-проверки упаковки без запуска проекта, компилятора или реальной подписи."""

import argparse
import contextlib
import hashlib
import io
import json
import runpy
import shutil
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
RELEASE = runpy.run_path(str(ROOT / "scripts/package/native-windows-release.py"))
EVIDENCE = runpy.run_path(str(ROOT / "scripts/migration/native-windows-evidence.py"))
SIGNATURE = runpy.run_path(str(ROOT / "scripts/package/native-manifest-signature.py"))
INNO = runpy.run_path(str(ROOT / "scripts/package/native-windows-inno.py"))
TOOLS = runpy.run_path(str(ROOT / "scripts/package/native-windows-tools.py"))
REVISION = "a" * 40
SNAPSHOT = "b" * 64
AUTHENTICODE = "c" * 64
MANIFEST_KEY = "d" * 64
COMPILER = "e" * 64
VERSION = "v0.1.0"


def fake_pe(path, machine=0x8664, magic=0x20B):
    # Синтетическая структура PE без исполняемого кода.
    header = bytearray(1024)
    pe_offset = 128
    optional_size = 240 if magic == 0x20B else 224
    optional_offset = pe_offset + 24
    section_offset = optional_offset + optional_size
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 60, pe_offset)
    header[pe_offset:pe_offset + 4] = b"PE\0\0"
    struct.pack_into("<HH", header, pe_offset + 4, machine, 1)
    struct.pack_into("<HH", header, pe_offset + 20, optional_size, 0x0022)
    struct.pack_into("<H", header, optional_offset, magic)
    struct.pack_into("<I", header, optional_offset + 16, 0x1000)
    struct.pack_into("<II", header, optional_offset + 56, 0x2000, 0x200)
    struct.pack_into("<I", header, optional_offset + (108 if magic == 0x20B else 92), 16)
    header[section_offset:section_offset + 5] = b".text"
    struct.pack_into("<IIII", header, section_offset + 8, 0x200, 0x1000, 0x200, 0x200)
    struct.pack_into("<I", header, section_offset + 36, 0x60000020)
    if magic == 0x20B:
        struct.pack_into("<II", header, optional_offset + 120, 0x1100, 40)
        struct.pack_into("<I", header, 0x300 + 12, 0x1140)
        header[0x340:0x34d] = b"KERNEL32.dll\0"
    path.write_bytes(header)


def source_fixture(root):
    root.mkdir()
    shutil.copytree(ROOT / EVIDENCE["BUILDER"], root / EVIDENCE["BUILDER"])
    for name in EVIDENCE["BUILD_SCRIPTS"]:
        (root / name).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / name, root / name)
    (root / ".aw-build-source-manifest").write_bytes(
        (f"root_commit={REVISION}\nroot_dirty=false\nroot_status_sha256=none\n"
         f"source_snapshot_sha256={SNAPSHOT}\nsubmodules:\n {'f' * 40} aw-server-rust\n").encode("utf-8")
    )
    (root / "Cargo.lock").write_text('[[package]]\nname = "serde"\nversion = "0.1.0"\n'
                                    'source = "registry+synthetic"\nchecksum = "' + "7" * 64 + '"\n', encoding="utf-8")
    (root / "webui").mkdir()
    (root / "webui/bun.lock").write_text(
        json.dumps({"packages": {"synthetic": ["synthetic@0.1.0", "", {}]}}), encoding="utf-8")
    graph = root / EVIDENCE["GRAPH_PIN"]
    graph.parent.mkdir(parents=True, exist_ok=True)
    graph.write_text("b" * 64 + "\n", encoding="ascii")
    for name, relative in EVIDENCE["PACKAGING_INPUTS"].items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"synthetic {name}", encoding="utf-8")
    return EVIDENCE["source_provenance"](root, REVISION, SNAPSHOT)


def webui_fixture(root):
    path = root / "webui/build/_app/version.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": f"aw-native:{VERSION.removeprefix('v')}:{REVISION}:{SNAPSHOT}"}), encoding="utf-8")
    return EVIDENCE["webui_version_evidence"](root, VERSION, REVISION, SNAPSHOT,
                                              hashlib.sha256(path.read_bytes()).hexdigest())


def toolchain_fixture():
    result = {key: "synthetic" for key in RELEASE["TOOLCHAIN_FIELDS"]}
    result.update({"rust": "rustc 1.99.0 (b940084d7 2026-09-28)", "cargo": "cargo 1.99.0 synthetic",
                   "bun": "1.4.2", "node": "v22.17.0", "windows_target": "x86_64-pc-windows-gnu",
                   "image_pin_status": "locked-inputs-runtime-unattested",
                   "environment": {
                       "lock_sha256": EVIDENCE["BUILDER_LOCK"], "installed_sha256": "1" * 64,
                       "packages": EVIDENCE["builder_lock"](ROOT / EVIDENCE["BUILDER"])["debian"]["packages"],
                       "components": sorted([name + "-x86_64-unknown-linux-gnu"
                                             for name in ("cargo", "rustc", "rust-std", "rustfmt", "clippy")]
                                            + ["rust-std-x86_64-pc-windows-gnu"])},
                   "tool_sha256": {name: "f" * 64 for name in RELEASE["TOOL_HASH_NAMES"]}})
    return result


def build_fixture(root, directory):
    provenance = source_fixture(root)
    webui = webui_fixture(root)
    directory.mkdir()
    for name in RELEASE["BINARIES"]:
        fake_pe(directory / name)
    for name, relative in EVIDENCE["PACKAGING_INPUTS"].items():
        shutil.copyfile(root / relative, directory / name)
    imports = EVIDENCE["pe_inventory"](directory)
    provenance["toolchain"] = toolchain_fixture()
    sbom = EVIDENCE["make_sbom"](root, VERSION, imports)
    RELEASE["write_json"](directory / "sbom.cdx.json", sbom)
    evidence = {
        "schema": 4, "edition": "standard", "target": "x86_64-pc-windows-gnu", "version": VERSION,
        "revision": REVISION, "source_snapshot_sha256": SNAPSHOT, **provenance,
        "source_preflight_sha256": EVIDENCE["source_digest"](provenance), "pe_imports": imports,
        "binaries": {name: RELEASE["sha256"](directory / name) for name in RELEASE["BINARIES"]},
        "webui": webui,
        "sbom_sha256": RELEASE["sha256"](directory / "sbom.cdx.json"),
    }
    RELEASE["write_json"](directory / "native-build-evidence.json", evidence)
    return evidence


def check_fixture(directory, *, digest=None, revision=REVISION, snapshot=SNAPSHOT):
    if digest is None:
        digest = RELEASE["sha256"](directory / "native-build-evidence.json")
    return RELEASE["check_evidence"](directory, digest, revision, snapshot, directory.parent / "source")


def release_args(directory, destination):
    args = argparse.Namespace(input=directory, output=destination, source_root=directory.parent / "source",
                              expected_evidence_sha256=RELEASE["sha256"](directory / "native-build-evidence.json"),
                              expected_revision=REVISION, expected_snapshot=SNAPSHOT,
                              expected_authenticode_sha256=AUTHENTICODE,
                              expected_manifest_key_sha256=MANIFEST_KEY,
                              expected_compiler_sha256=COMPILER)
    for name in ("sign_pe", "verify_pe", "installer_builder", "installer_extractor",
                 "manifest_signer", "manifest_verifier"):
        setattr(args, name, name)
        setattr(args, name + "_arg", [])
    args.repeat_input = directory.parent / "repeat"
    shutil.copytree(directory, args.repeat_input)
    args.review = directory.parent / "review.json"
    review = RELEASE["review_template"](json.loads((directory / "native-build-evidence.json").read_bytes()),
                                        args.expected_evidence_sha256,
                                        json.loads((directory / "sbom.cdx.json").read_bytes()))
    args.review_files = directory.parent / "review-files"
    args.review_files.mkdir()

    def store(content):
        digest = hashlib.sha256(content.encode()).hexdigest()
        (args.review_files / digest).write_bytes(content.encode())
        return digest

    logs = [store(f"aw-native-complete evidence={args.expected_evidence_sha256} "
                  f"cache_before={before} cache_after={'7' * 64}\n") for before in ("missing", "7" * 64)]
    review.update(trust_test_log_sha256=logs, clean_builds_and_cache_reviewed=True,
                  builder_provenance_reviewed=True, runtime_dependencies_and_licenses_approved=True)
    review["license_text_sha256"] = dict.fromkeys(review["license_text_sha256"], store("synthetic license"))
    RELEASE["write_json"](args.review, review)
    args.expected_review_sha256 = RELEASE["sha256"](args.review)
    return args


def simulated_tools(*, fault=None):
    # Все внешние инструменты заменены функцией с синтетическими данными.
    installer_files = {}

    def run(command, name):
        tool, *arguments = command
        if tool == "sign_pe":
            path = Path(arguments[0])
            if fault == "missing-cert":
                return b""
            data = bytearray(path.read_bytes())
            optional = struct.unpack_from("<I", data, 60)[0] + 24
            magic = struct.unpack_from("<H", data, optional)[0]
            security = optional + (112 if magic == 0x20B else 96) + 32
            if fault == "signed-content":
                data[512] ^= 1
            certificate = struct.pack("<IHH", 32, 0x0200, 0x0002) + bytes(24)
            struct.pack_into("<II", data, security, len(data), len(certificate))
            path.write_bytes(data + certificate)
            return b""
        if tool == "verify_pe":
            path, expected = Path(arguments[0]), arguments[1]
            assert expected == AUTHENTICODE
            return json.dumps({"valid": True, "chain_verified": fault != "chain",
                               "timestamp_verified": fault != "timestamp",
                               "signer_sha256": "0" * 64 if fault == "signer" else AUTHENTICODE,
                               "file_sha256": RELEASE["sha256"](path)}).encode()
        if tool == "installer_builder":
            iss, stage, version, output, expected = arguments
            assert version == VERSION and expected == COMPILER
            assert Path(iss).read_text(encoding="utf-8") == "synthetic native-windows.iss"
            for path in Path(stage).iterdir():
                installer_files[path.name] = path.read_bytes()
            fake_pe(Path(output), 0x14C, 0x10B)
            if fault == "stage-extra":
                (Path(stage) / "extra.txt").write_text("extra", encoding="utf-8")
            elif fault == "stage-change":
                (Path(stage) / "LICENSE.txt").write_text("changed", encoding="utf-8")
            return json.dumps({"compiler_sha256": "0" * 64 if fault == "compiler" else COMPILER,
                               "python": "synthetic", "host": "windows"}).encode()
        if tool == "installer_extractor":
            for filename, data in installer_files.items():
                (Path(arguments[1]) / filename).write_bytes(data)
            if fault == "installer":
                (Path(arguments[1]) / "LICENSE.txt").write_text("changed", encoding="utf-8")
            elif fault == "optional-module":
                (Path(arguments[1]) / "aw-sync-native.exe").write_bytes(b"unexpected")
            return b""
        if tool == "manifest_signer":
            manifest, signature, expected = arguments
            assert expected == MANIFEST_KEY
            Path(signature).write_bytes(b"s" * 64)
            if fault == "manifest-change":
                Path(manifest).write_bytes(b"changed")
            return b""
        if tool == "manifest_verifier":
            manifest, signature, expected = arguments
            assert expected == MANIFEST_KEY
            return json.dumps({"valid": True, "key_sha256": "0" * 64 if fault == "manifest-key" else MANIFEST_KEY,
                               "manifest_sha256": RELEASE["sha256"](Path(manifest)),
                               "signature_sha256": RELEASE["sha256"](Path(signature))}).encode()
        raise AssertionError(f"Unexpected synthetic tool: {name}")

    return run


class NativeWindowsReleaseTests(unittest.TestCase):
    def test_locked_builder_sources_and_recipe(self):
        directory = ROOT / EVIDENCE["BUILDER"]
        lock = EVIDENCE["builder_lock"](directory)
        docker = (directory / "Dockerfile").read_text(encoding="utf-8")
        self.assertEqual(lock["platform"], "linux/amd64")
        self.assertEqual(set(lock["images"]), {"rust:1.99.0-bookworm", "node:22.17.0-bookworm-slim", "oven/bun:1.4.2"})
        self.assertEqual([line.split()[1] for line in docker.splitlines() if line.startswith("FROM ")],
                         [name + "@" + lock["images"][name] for name in
                          ("oven/bun:1.4.2", "node:22.17.0-bookworm-slim", "rust:1.99.0-bookworm")])
        debian = lock["debian"]
        self.assertIn(debian["archive"] + " bookworm main", docker)
        self.assertIn(debian["inrelease_sha256"], docker)
        self.assertIn("signed-by=", docker)
        self.assertNotIn("trusted=yes", docker)
        packages = docker.split("apt-get install -y --no-install-recommends", 1)[1].split(";", 1)[0]
        self.assertCountEqual(packages.replace("\\", "").split(),
                              [name + "=" + value for name, value in debian["packages"].items()])
        self.assertEqual(set(lock["rust"]["components"]), {"clippy-preview", "rustfmt-preview", "rust-std"})
        self.assertEqual(lock["rust"]["components"]["rust-std"]["target"], EVIDENCE["TARGET"])
        for component in lock["rust"]["components"].values():
            self.assertRegex(component["sha256"], r"^[0-9a-f]{64}$")
        native = (ROOT / "scripts/migration/build-native-windows.sh").read_text(encoding="utf-8")
        self.assertIn("CARGO_CACHE_AUTO_CLEAN_FREQUENCY=never", native)
        self.assertIn("--no-insert-timestamp", native)
        self.assertIn("strip=symbols", native)
        self.assertNotIn("cargo clean", native)

    def test_bundled_content_must_match_the_reviewed_inventory(self):
        components = EVIDENCE["npm_components"](ROOT / "webui/bun.lock")
        for name, (version, license_id, digest) in EVIDENCE["BUNDLED"].items():
            row, = [c for c in components if c["name"] == name and c["version"] == version]
            self.assertEqual(row["licenses"][0]["license"]["id"], license_id)
            self.assertIn({"name": "aw:treeSha256", "value": digest}, row["properties"])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            oxide = EVIDENCE["OXIDE"]
            (root / "bun.lock").write_text(json.dumps({"packages": {oxide: [oxide + "@4.3.5"]}}))
            parent = root / "node_modules" / oxide
            package = parent / "node_modules" / "tslib"
            package.mkdir(parents=True)
            (parent / "package.json").write_text(json.dumps({"name": oxide, "version": "4.3.5"}))
            (package / "package.json").write_text(json.dumps({"name":"tslib","version":"2.8.1","license":"0BSD"}))
            pins = {"tslib": ("2.8.1", "0BSD", EVIDENCE["bundled_digest"](package))}
            with mock.patch.dict(EVIDENCE["verify_bundled"].__globals__, {"BUNDLED": pins}):
                EVIDENCE["verify_bundled"](root)
                (package / "unexpected.js").write_text("changed")
                with self.assertRaisesRegex(ValueError, "Bundled package mismatch"):
                    EVIDENCE["verify_bundled"](root)

    def test_rust_archive_mismatch_without_installing(self):
        helper = runpy.run_path(str(ROOT / EVIDENCE["BUILDER"] / "install.py"))
        with tempfile.TemporaryDirectory() as temporary, mock.patch(
                "urllib.request.urlopen", return_value=io.BytesIO(b"changed")):
            with self.assertRaisesRegex(ValueError, "distribution digest"):
                helper["download"]("https://example.invalid", Path(temporary) / "archive", "0" * 64)

    def test_runtime_package_and_component_probe(self):
        environment = toolchain_fixture()["environment"]
        rows = [f"{name}:amd64\t{version}\tinstalled" for name, version in environment["packages"].items()]
        components = environment["components"]
        lock = EVIDENCE["builder_lock"](ROOT / EVIDENCE["BUILDER"])
        for fault in ("none", "version", "component"):
            with self.subTest(fault=fault):
                packages = rows if fault != "version" else [*rows[1:], "other\t1\tinstalled",
                                                            rows[0].split("\t")[0] + "\twrong\tinstalled"]
                rust = components if fault != "component" else components[:-1]
                probe = mock.Mock(side_effect=[SimpleNamespace(stdout="\n".join(lines))
                                               for lines in (packages, rust)])
                with mock.patch.dict(EVIDENCE["installed_environment"].__globals__, {
                        "builder_lock": lambda _: lock, "source_file_sha256": lambda _: lock["rust"]["sha256"],
                        "subprocess": SimpleNamespace(run=probe, DEVNULL=None)}):
                    if fault == "none":
                        measured = EVIDENCE["installed_environment"]()
                        self.assertEqual(measured["packages"], environment["packages"])
                        self.assertEqual(measured["components"], components)
                    else:
                        with self.assertRaisesRegex(ValueError, "builder environment"):
                            EVIDENCE["installed_environment"]()

    def test_reject_modified_builder_and_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source, build = base / "source", base / "build"
            evidence = build_fixture(source, build)
            for relative in [*EVIDENCE["BUILD_SCRIPTS"], *(EVIDENCE["BUILDER"] + "/" + name
                             for name in ("Dockerfile", "install.py", "builder.lock.json"))]:
                with self.subTest(relative=relative):
                    path = source / relative
                    saved = path.read_bytes()
                    path.write_bytes(saved + b"\n")
                    with self.assertRaisesRegex(ValueError, "[Bb]uilder"):
                        check_fixture(build)
                    path.write_bytes(saved)
            for field in ("components", "packages", "lock_sha256", "installed_sha256"):
                with self.subTest(field=field):
                    toolchain = toolchain_fixture()
                    toolchain["environment"][field] = "incorrect"
                    provenance = EVIDENCE["source_provenance"](source, REVISION, SNAPSHOT)
                    provenance["toolchain"] = toolchain
                    evidence.update(toolchain=toolchain, source_preflight_sha256=EVIDENCE["source_digest"](provenance))
                    RELEASE["write_json"](build / "native-build-evidence.json", evidence)
                    with self.assertRaisesRegex(ValueError, "builder environment"):
                        check_fixture(build)

    def test_pe_direct_and_delay_imports(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fake.exe"
            fake_pe(path)
            data = bytearray(path.read_bytes())
            struct.pack_into("<II", data, 152 + 112 + 13 * 8, 0x1160, 64)
            struct.pack_into("<II", data, 0x360, 1, 0x11a0)
            data[0x3a0:0x3ab] = b"USER32.DLL\0"
            path.write_bytes(data)
            self.assertEqual(RELEASE["pe_imports"](path), ["kernel32.dll", "user32.dll"])
            for offset, value in ((0x360, 0), (0x364, 0x3000), (0x380, 1), (0x3a0, 47)):
                changed = data.copy()
                struct.pack_into("<I", changed, offset, value)
                path.write_bytes(changed)
                with self.assertRaises(ValueError):
                    RELEASE["pe_imports"](path)

    def test_synthetic_comparison_never_signs(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source, build = base / "source", base / "build"
            evidence = build_fixture(source, build)
            args = release_args(build, base / "release")
            output = io.StringIO()
            with mock.patch.dict(RELEASE["main"].__globals__, {"run_tool": mock.Mock()}) as env:
                with contextlib.redirect_stdout(output):
                    self.assertEqual(RELEASE["main"](["compare", "--input", str(build), "--repeat-input",
                        str(args.repeat_input), "--source-root", str(source), "--expected-revision", REVISION,
                        "--expected-snapshot", SNAPSHOT]), 0)
                template = json.loads(output.getvalue())
                self.assertEqual(set(template["license_text_sha256"]),
                                 {"pkg:cargo/serde@0.1.0", "pkg:npm/synthetic@0.1.0", "windows:kernel32.dll"})
                self.assertFalse(template["builder_provenance_reviewed"])
                RELEASE["write_json"](args.review, template)
                args.expected_review_sha256 = RELEASE["sha256"](args.review)
                with self.assertRaises(ValueError):
                    RELEASE["release"](args)
                env["run_tool"].assert_not_called()
            evidence["pe_imports"]["aw-agent.exe"] = []
            RELEASE["write_json"](build / "native-build-evidence.json", evidence)
            with self.assertRaisesRegex(ValueError, "PE imports"):
                check_fixture(build)

    def test_review_and_repeat_are_required_before_signing(self):
        for fault in ("same", "binary", "extra", "review", "licenses", "logs", "builder", "runtime", "candidate",
                      "license-content", "log-content", "cache"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                build = base / "build"
                build_fixture(base / "source", build)
                args = release_args(build, base / "release")
                review = json.loads(args.review.read_bytes())
                if fault == "same":
                    args.repeat_input = build
                elif fault == "binary":
                    (args.repeat_input / "aw-agent.exe").write_bytes(b"changed")
                elif fault == "extra":
                    (args.repeat_input / "aw-server.exe").write_bytes(b"extra")
                elif fault == "review":
                    args.expected_review_sha256 = "0" * 64
                elif fault == "license-content":
                    (args.review_files / review["license_text_sha256"]["windows:kernel32.dll"]).write_bytes(b"other")
                elif fault == "log-content":
                    (args.review_files / review["trust_test_log_sha256"][0]).write_bytes(b"other")
                else:
                    if fault == "licenses":
                        del review["license_text_sha256"]["windows:kernel32.dll"]
                    elif fault == "logs":
                        review["trust_test_log_sha256"] = ["1" * 64] * 2
                    elif fault == "cache":
                        review["trust_test_log_sha256"].reverse()
                    elif fault == "builder":
                        review["builder_provenance_reviewed"] = False
                    elif fault == "runtime":
                        review["runtime_dependencies_and_licenses_approved"] = False
                    else:
                        review["evidence_sha256"] = "9" * 64
                    RELEASE["write_json"](args.review, review)
                    args.expected_review_sha256 = RELEASE["sha256"](args.review)
                with mock.patch.dict(RELEASE["release"].__globals__, {"run_tool": mock.Mock()}) as env:
                    with self.assertRaises(ValueError):
                        RELEASE["release"](args)
                    env["run_tool"].assert_not_called()
                self.assertFalse(args.output.exists())

    def test_strict_runtime_architecture(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "test.exe"
            fake_pe(path)
            RELEASE["check_pe"](path)
            for machine, magic in [(0xAA64, 0x20B), (0x14C, 0x10B), (0x8664, 0x10B)]:
                fake_pe(path, machine, magic)
                with self.assertRaises(ValueError):
                    RELEASE["check_pe"](path)
            fake_pe(path, 0x14C, 0x10B)
            RELEASE["check_pe"](path, installer=True)
            path.write_bytes(b"not PE")
            with self.assertRaises(ValueError):
                RELEASE["check_pe"](path)

    def test_pe_rejects_truncated_headers_sections_and_dll(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "test.exe"
            fake_pe(path)
            data = path.read_bytes()
            for invalid in (data[:90], data[:512], data[:900]):
                path.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    RELEASE["check_pe"](path)
            for offset, value, fmt in ((128 + 22, 0x2022, "<H"), (128 + 6, 0, "<H"),
                                       (128 + 24 + 16, 0x500, "<I"), (128 + 24 + 240 + 20, 0x400, "<I")):
                changed = bytearray(data)
                struct.pack_into(fmt, changed, offset, value)
                path.write_bytes(changed)
                with self.assertRaises(ValueError):
                    RELEASE["check_pe"](path)

    def test_lock_inventory_is_parseable(self):
        bom = EVIDENCE["make_sbom"](ROOT, VERSION)
        self.assertEqual(bom["bomFormat"], "CycloneDX")
        names = {component["name"] for component in bom["components"]}
        self.assertTrue({"aw-engine", "aw-client-rust", "svelte", "axum"}.issubset(names))
        self.assertGreater(len(names), 100)
        props = {item["name"]: item["value"] for item in bom["metadata"]["properties"]}
        self.assertEqual(props["aw:runtimeDependencyClosure"], "not-verified")
        self.assertEqual(props["aw:licenseAudit"], "not-performed")
        evidence = {
            "version": VERSION, "pe_imports": None, "toolchain": toolchain_fixture(),
            "builder_inputs": EVIDENCE["builder_inputs"](ROOT),
            "native_graph_sha256": (ROOT / EVIDENCE["GRAPH_PIN"]).read_text(encoding="ascii").strip(),
            "locks": {name: RELEASE["sha256"](ROOT / name) for name in EVIDENCE["LOCKS"]},
            "packaging_inputs": {name: RELEASE["sha256"](ROOT / relative)
                                 for name, relative in EVIDENCE["PACKAGING_INPUTS"].items()},
        }
        RELEASE["check_source_inventory"](ROOT, evidence, json.dumps(bom).encode())
        bom["components"].pop()
        with self.assertRaisesRegex(ValueError, "SBOM"):
            RELEASE["check_source_inventory"](ROOT, evidence, json.dumps(bom).encode())

    def test_evidence_rejects_modified_binary_and_sbom(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "build"
            build_fixture(root / "source", path)
            self.assertEqual(check_fixture(path)["revision"], REVISION)
            sbom = path / "sbom.cdx.json"
            original = sbom.read_bytes()
            sbom.write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "SBOM"):
                check_fixture(path)
            sbom.write_bytes(original)
            (path / "aw-agent.exe").write_bytes(b"not PE")
            with self.assertRaises(ValueError):
                check_fixture(path)

    def test_expected_provenance_mismatch_and_dirty_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, path = root / "source", root / "build"
            evidence = build_fixture(source, path)
            for kwargs in ({"digest": "0" * 64}, {"revision": "0" * 40}, {"snapshot": "0" * 64}):
                with self.assertRaises(ValueError):
                    check_fixture(path, **kwargs)
            manifest_path = source / ".aw-build-source-manifest"
            manifest_path.write_bytes(manifest_path.read_bytes().replace(b"root_dirty=false", b"root_dirty=true"))
            with self.assertRaisesRegex(ValueError, "clean"):
                EVIDENCE["source_provenance"](source, REVISION, SNAPSHOT)
            evidence["source_manifest"] = manifest_path.read_bytes().decode("utf-8")
            evidence["source_manifest_sha256"] = hashlib.sha256(evidence["source_manifest"].encode()).hexdigest()
            RELEASE["write_json"](path / "native-build-evidence.json", evidence)
            with self.assertRaisesRegex(ValueError, "clean"):
                check_fixture(path)

    def test_source_preflight_detects_changed_locks_and_packaging_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "source"
            before = EVIDENCE["source_digest"](source_fixture(root))
            (root / "Cargo.lock").write_text("changed lock", encoding="utf-8")
            changed = EVIDENCE["source_digest"](EVIDENCE["source_provenance"](root, REVISION, SNAPSHOT))
            self.assertNotEqual(before, changed)
            (root / "LICENSE.txt").write_text("changed license", encoding="utf-8")
            self.assertNotEqual(changed, EVIDENCE["source_digest"](EVIDENCE["source_provenance"](root, REVISION, SNAPSHOT)))

    def test_native_release_rejects_old_schema_and_two_workspace_locks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "build"
            evidence = build_fixture(root / "source", path)
            self.assertEqual(set(evidence["locks"]), {"Cargo.lock", "webui/bun.lock"})
            evidence["schema"] = 3
            RELEASE["write_json"](path / "native-build-evidence.json", evidence)
            with self.assertRaisesRegex(ValueError, "Incompatible build evidence"):
                check_fixture(path)
            evidence["schema"] = 4
            evidence["locks"]["aw-server-rust/Cargo.lock"] = "0" * 64
            RELEASE["write_json"](path / "native-build-evidence.json", evidence)
            with self.assertRaisesRegex(ValueError, "pinned lockfile evidence"):
                check_fixture(path)

    def test_evidence_generator_matches_release_contract(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, binaries, output = root / "source", root / "binaries", root / "output"
            source_fixture(source)
            binaries.mkdir()
            for name in RELEASE["BINARIES"]:
                fake_pe(binaries / name)
            arguments = ["--root", str(source), "--revision", REVISION, "--snapshot", SNAPSHOT, "--version", VERSION]
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), mock.patch.dict(
                    EVIDENCE["main"].__globals__, {"collect_toolchain": lambda *_: toolchain_fixture()}):
                self.assertEqual(EVIDENCE["main"]([*arguments, "--rust", "synthetic", "--bun", "1.4.2",
                                                   "--node", "v22.17.0", "--preflight"]), 0)
            expected = stdout.getvalue().strip()
            webui = webui_fixture(source)
            with mock.patch.dict(EVIDENCE["main"].__globals__, {"collect_toolchain": lambda *_: toolchain_fixture()}):
                self.assertEqual(EVIDENCE["main"]([
                    *arguments, "--binaries", str(binaries), "--output", str(output),
                    "--rust", "rustc 1.99.0 (b940084d7 2026-09-28)", "--bun", "1.4.2", "--node", "v22.17.0",
                    "--expected-source-sha256", expected,
                    "--expected-webui-manifest-sha256", webui["version_manifest_sha256"],
                    "--expected-native-graph-sha256", "b" * 64,
                ]), 0)
            self.assertEqual(set(RELEASE["inventory"](output, RELEASE["BUILD_FILES"])), RELEASE["BUILD_FILES"])
            self.assertEqual(check_fixture(output)["source_preflight_sha256"], expected)
            self.assertEqual(check_fixture(output)["webui"], webui)

    def test_webui_version_manifest_binds_product_revision_and_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            webui = webui_fixture(root)
            path = root / "webui/build/_app/version.json"
            for identity in (
                f"aw-native:0.2.0:{REVISION}:{SNAPSHOT}",
                f"aw-native:{VERSION.removeprefix('v')}:{'0' * 40}:{SNAPSHOT}",
                f"aw-native:{VERSION.removeprefix('v')}:{REVISION}:{'0' * 64}",
                "unbound-dev-version",
            ):
                with self.subTest(identity=identity):
                    path.write_text(json.dumps({"version": identity}), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "changed"):
                        EVIDENCE["webui_version_evidence"](root, VERSION, REVISION, SNAPSHOT,
                                                            webui["version_manifest_sha256"])
                    with self.assertRaisesRegex(ValueError, "does not match"):
                        EVIDENCE["webui_version_evidence"](root, VERSION, REVISION, SNAPSHOT,
                                                            hashlib.sha256(path.read_bytes()).hexdigest())

    def test_release_evidence_rejects_unbound_or_tampered_webui(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "build"
            evidence = build_fixture(root / "source", path)
            original = evidence["webui"].copy()
            for change in ({"build_id": "other"}, {"version_manifest_sha256": "0" * 64},
                           {"version_manifest": "{}", "version_manifest_sha256": hashlib.sha256(b"{}").hexdigest()}):
                with self.subTest(change=change):
                    evidence["webui"] = {**original, **change}
                    RELEASE["write_json"](path / "native-build-evidence.json", evidence)
                    with self.assertRaisesRegex(ValueError, "WebUI"):
                        check_fixture(path)
            evidence.pop("webui")
            RELEASE["write_json"](path / "native-build-evidence.json", evidence)
            with self.assertRaisesRegex(ValueError, "WebUI"):
                check_fixture(path)

    def test_evidence_rejects_invalid_sbom_and_packaging_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "build"
            evidence = build_fixture(root / "source", path)
            sbom_path = path / "sbom.cdx.json"
            sbom = json.loads(sbom_path.read_bytes())
            for components in ([{}], sbom["components"][:-1], sbom["components"] * 2):
                RELEASE["write_json"](sbom_path, {**sbom, "components": components})
                evidence["sbom_sha256"] = RELEASE["sha256"](sbom_path)
                RELEASE["write_json"](path / "native-build-evidence.json", evidence)
                with self.assertRaisesRegex(ValueError, "SBOM"):
                    check_fixture(path)
            (path / "native-windows.iss").write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Packaging input"):
                check_fixture(path)

    def test_release_checks_snapshot_files_and_standard_edition(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, path = root / "source", root / "build"
            evidence = build_fixture(source, path)
            for relative in (*EVIDENCE["LOCKS"], EVIDENCE["GRAPH_PIN"], *EVIDENCE["PACKAGING_INPUTS"].values()):
                with self.subTest(relative=relative):
                    target = source / relative
                    original = target.read_bytes()
                    target.write_bytes(b"changed")
                    with self.assertRaisesRegex(ValueError, "lockfile|graph pin|Packaging input"):
                        check_fixture(path)
                    target.write_bytes(original)
            for version in ("v1.0.0-research", "1.0.0-Research.1+build", "1.0.0-research+123"):
                RELEASE["write_json"](path / "native-build-evidence.json", {**evidence, "version": version})
                with self.assertRaisesRegex(ValueError, "Incompatible build evidence"):
                    check_fixture(path)

    def test_toolchain_and_version_rejection(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "build"
            evidence = build_fixture(root / "source", path)
            evidence["toolchain"]["mingw_gcc"] = ""
            RELEASE["write_json"](path / "native-build-evidence.json", evidence)
            with self.assertRaisesRegex(ValueError, "toolchain"):
                check_fixture(path)
        for module in (RELEASE, EVIDENCE, INNO):
            for invalid in ("v1.2.3.", "v1.2.3 bad", "v1.2.3/other", "v1.2.3+", "v1.2.3\n"):
                self.assertIsNone(module["VERSION"].fullmatch(invalid))
            for valid in ("1.2.3", "v1.2.3-rc.1+build.2"):
                self.assertIsNotNone(module["VERSION"].fullmatch(valid))

    def test_portable_zip_has_stable_layout(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            stage = path / "stage"
            stage.mkdir()
            (stage / "LICENSE.txt").write_text("synthetic", encoding="utf-8")
            (stage / "aw-agent.exe").write_bytes(b"synthetic")
            first, second = path / "first.zip", path / "second.zip"
            expected = RELEASE["inventory"](stage, {"LICENSE.txt", "aw-agent.exe"})
            RELEASE["zip_stage"](stage, first, expected)
            RELEASE["zip_stage"](stage, second, expected)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            with zipfile.ZipFile(first) as archive:
                self.assertEqual(archive.namelist(), ["ActivityWatch/LICENSE.txt", "ActivityWatch/aw-agent.exe"])
                self.assertTrue(all(info.extract_version < 45 for info in archive.infolist()))
                self.assertIsNone(archive.testzip())
            (stage / "extra.txt").write_text("unexpected", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "file set"):
                RELEASE["zip_stage"](stage, path / "third.zip", expected)

    def test_publish_no_clobber(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, existing, fresh = root / "source", root / "existing", root / "fresh"
            source.mkdir()
            (source / "marker").write_text("new", encoding="utf-8")
            existing.mkdir()
            with self.assertRaises(OSError):
                RELEASE["publish_new_directory"](source, existing)
            self.assertEqual(list(existing.iterdir()), [])
            self.assertTrue((source / "marker").exists())
            RELEASE["publish_new_directory"](source, fresh)
            self.assertFalse(source.exists())
            self.assertEqual((fresh / "marker").read_text(encoding="utf-8"), "new")

    def test_manifest_key_fingerprint(self):
        der = SIGNATURE["ED25519_SPKI_PREFIX"] + b"\x01" * 32
        digest = hashlib.sha256(der).hexdigest()
        self.assertEqual(SIGNATURE["public_key_fingerprint"](der, digest), digest)
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            SIGNATURE["public_key_fingerprint"](der, "0" * 64)
        with self.assertRaisesRegex(ValueError, "Ed25519"):
            SIGNATURE["public_key_fingerprint"](der[:-1], hashlib.sha256(der[:-1]).hexdigest())

    def test_authenticode_report_requires_one_timestamped_signature(self):
        lines = [b"Signature Index: 0  (Primary Signature)", b"Leaf hash match: ok",
                 b"Timestamp Server Signature verification: ok", b"Signature verification: ok",
                 b"Number of verified signatures: 1"]
        check = TOOLS["require_verified_signature"]
        check(b"\r\n".join(lines))
        for index in range(len(lines)):
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    check(b"\n".join(lines[:index] + lines[index + 1:]))
                with self.assertRaises(ValueError):
                    check(b"\n".join([*lines, lines[index]]))
        with self.assertRaises(ValueError):
            check(b"\n".join(lines).replace(b"verification: ok", b"verification: failed"))

    def test_bundled_tools_are_explicit_and_resolve_locally(self):
        arguments = ["--input", "input", "--output", "output", "--expected-evidence-sha256", "0" * 64,
                     "--expected-revision", REVISION, "--expected-snapshot", SNAPSHOT,
                     "--expected-authenticode-sha256", AUTHENTICODE, "--expected-manifest-key-sha256", MANIFEST_KEY,
                     "--repeat-input", "repeat", "--review", "review", "--review-files", "files",
                     "--expected-review-sha256", "1" * 64,
                     "--expected-compiler-sha256", COMPILER]
        with mock.patch.dict(RELEASE["main"].__globals__, {"release": mock.Mock()}) as patched:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                RELEASE["main"](arguments)
            patched["release"].assert_not_called()
            self.assertEqual(RELEASE["main"]([*arguments, "--bundled-tools"]), 0)
            args = patched["release"].call_args.args[0]
            for name, (script, *fixed) in RELEASE["ADAPTERS"].items():
                command = getattr(args, name.replace("-", "_") + "_arg")
                path = ROOT / "scripts/package" / script
                self.assertTrue(path.is_file())
                self.assertEqual(command, ["-I", "-B", "-X", "utf8", str(path), *fixed])

    def test_manifest_adapter_verification_receipt_is_bound_to_frozen_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            manifest, signature = directory / "manifest", directory / "signature"
            manifest.write_bytes(b"synthetic manifest")
            signature.write_bytes(b"s" * 64)
            der = SIGNATURE["ED25519_SPKI_PREFIX"] + b"\x01" * 32
            fingerprint = hashlib.sha256(der).hexdigest()

            def simulated_openssl(command):
                if command[1] == "pkey":
                    return der
                self.assertEqual(command[1:3], ["pkeyutl", "-verify"])
                self.assertEqual(Path(command[command.index("-inkey") + 1]).read_bytes(), der)
                self.assertEqual(Path(command[command.index("-in") + 1]).read_bytes(), manifest.read_bytes())
                self.assertEqual(Path(command[command.index("-sigfile") + 1]).read_bytes(), signature.read_bytes())
                return b""

            mock_os = SimpleNamespace(environ={"AW_NATIVE_MANIFEST_PUBLIC_KEY_FILE": "synthetic-public"})
            stdout = io.StringIO()
            with mock.patch.dict(SIGNATURE["main"].__globals__, {"openssl_output": simulated_openssl, "os": mock_os}):
                with contextlib.redirect_stdout(stdout):
                    self.assertEqual(SIGNATURE["main"](["verify", str(manifest), str(signature), fingerprint]), 0)
            self.assertEqual(json.loads(stdout.getvalue()), {
                "valid": True, "key_sha256": fingerprint,
                "manifest_sha256": RELEASE["sha256"](manifest), "signature_sha256": RELEASE["sha256"](signature),
            })

    def test_installer_source_explicit_payload_and_no_restart(self):
        source = (ROOT / "scripts/package/native-windows.iss").read_text(encoding="utf-8")
        self.assertIn("ArchitecturesAllowed=x64os", source)
        self.assertIn("VersionInfoVersion={#AWNativeNumericVersion}", source)
        self.assertIn("VersionInfoProductTextVersion={#AWNativeVersion}", source)
        self.assertEqual(INNO["windows_version"]("v1.2.3-rc.4+build.8"), "1.2.3.0")
        with self.assertRaises(ValueError):
            INNO["windows_version"]("1.2.65536")
        self.assertIn("CloseApplications=no", source)
        self.assertIn("RestartApplications=no", source)
        self.assertNotIn("[Run]", source)
        self.assertNotIn("[UninstallDelete]", source)
        self.assertEqual(RELEASE["BINARIES"], ("aw-engine.exe", "aw-agent.exe"))
        self.assertEqual(RELEASE["BINARIES"], EVIDENCE["BINARIES"])
        self.assertEqual(source.count('Filename: "{app}\\aw-agent.exe"; Parameters: "{#LaunchArgs}"'), 2)
        self.assertIn('#define LaunchArgs "launch --profile default"', source)
        self.assertIn('#define LaunchArgs "launch --profile research --port 5667"', source)
        self.assertEqual(len(set(line for line in source.splitlines() if line.startswith("AppId="))), 2)
        self.assertEqual(RELEASE["release_edition"]("v1.0.0-research"), "research")
        self.assertIn(b'"%~dp0aw-agent.exe" launch --profile default\r\n', RELEASE["LAUNCH_COMMAND"])
        startup = [line for line in source.splitlines() if line.startswith('Name: "{userstartup}\\')]
        self.assertEqual(len(startup), 1)
        for line in startup:
            self.assertIn("Tasks: startup_paused", line)
            task = next(item for item in source.splitlines() if item.startswith('Name: "startup_paused";'))
            self.assertIn("Flags: unchecked", task)
        files = {line.split("\\", 1)[1].split('"', 1)[0] for line in source.splitlines()
                 if line.startswith('Source: "{#AWNativeStage}\\')}
        self.assertEqual(files, RELEASE["STAGE_FILES"])
        self.assertEqual(files, INNO["STAGE_FILES"])

    def test_research_release_separates_profile_and_portable_directory(self):
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(
                build_fixture.__globals__, {"VERSION": "v1.0.0-research"}):
            root = Path(temporary)
            build, destination = root / "build", root / "research"
            evidence = build_fixture(root / "source", build)
            evidence["edition"] = "research"
            RELEASE["write_json"](build / "native-build-evidence.json", evidence)
            args = release_args(build, destination)
            with mock.patch.dict(RELEASE["release"].__globals__, {"run_tool": simulated_tools()}):
                with self.assertRaisesRegex(ValueError, "Selected edition"):
                    RELEASE["release"](args)
                args.edition = "research"
                RELEASE["release"](args)
            manifest = json.loads((destination / "update-manifest.json").read_bytes())
            self.assertEqual(manifest["edition"], "research")
            with zipfile.ZipFile(next(destination.glob("*.zip"))) as archive:
                self.assertTrue(all(name.startswith("ActivityWatch-Research/") for name in archive.namelist()))
                command = archive.read("ActivityWatch-Research/" + RELEASE["PORTABLE_LAUNCHER"])
                self.assertIn(b"launch --profile research --port 5667", command)

    def test_synthetic_release_verifies_exact_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            build, destination = root / "build", root / "release"
            build_fixture(root / "source", build)
            args = release_args(build, destination)
            with mock.patch.dict(RELEASE["release"].__globals__, {"run_tool": simulated_tools()}):
                RELEASE["release"](args)
            manifest = json.loads((destination / "update-manifest.json").read_bytes())
            self.assertEqual(manifest["schema"], 4)
            self.assertEqual(manifest["native_graph_sha256"], check_fixture(build)["native_graph_sha256"])
            self.assertEqual(manifest["webui"], check_fixture(build)["webui"])
            self.assertEqual(set(manifest["installer_files"]), RELEASE["STAGE_FILES"])
            self.assertEqual(set(manifest["portable_files"]), RELEASE["STAGE_FILES"] | {"ActivityWatch.cmd"})
            with zipfile.ZipFile(next(destination.glob("*.zip"))) as archive:
                self.assertEqual(archive.read("ActivityWatch/ActivityWatch.cmd"), RELEASE["LAUNCH_COMMAND"])
                for name, info in manifest["portable_files"].items():
                    content = archive.read("ActivityWatch/" + name)
                    self.assertEqual(info, {"sha256": hashlib.sha256(content).hexdigest(), "size": len(content)})
                    if name != "ActivityWatch.cmd":
                        self.assertEqual(info, manifest["installer_files"][name])
            self.assertEqual(manifest["authenticode_signer_sha256"], AUTHENTICODE)
            self.assertEqual(manifest["manifest_key_sha256"], MANIFEST_KEY)
            self.assertEqual(manifest["installer_toolchain"]["compiler_sha256"], COMPILER)
            self.assertEqual(len(manifest["pe_signing_integrity"]), 3)
            for name, info in manifest["files"].items():
                self.assertEqual(RELEASE["sha256"](destination / name), info["sha256"])
                self.assertEqual((destination / name).stat().st_size, info["size"])

    def test_synthetic_release_fails_closed(self):
        for fault in ("signer", "chain", "timestamp", "compiler", "stage-extra", "stage-change",
                      "installer", "optional-module", "manifest-change", "manifest-key", "signed-content", "missing-cert"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                build, destination = root / "build", root / "release"
                build_fixture(root / "source", build)
                args = release_args(build, destination)
                with mock.patch.dict(RELEASE["release"].__globals__, {"run_tool": simulated_tools(fault=fault)}):
                    with self.assertRaises(ValueError):
                        RELEASE["release"](args)
                self.assertFalse(destination.exists())


if __name__ == "__main__":
    unittest.main()
