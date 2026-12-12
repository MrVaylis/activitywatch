"""Проверки защитных условий CLI smoke без запуска исполняемых файлов."""

import importlib.util
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock


API = Path(__file__).resolve().parents[1] / "migration_api"
with mock.patch.object(sys, "path", [str(API), *sys.path]):
    SPEC = importlib.util.spec_from_file_location("native_agent_cli_smoke", API / "native_agent_cli_smoke.py")
    SMOKE = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(SMOKE)


class NativeAgentCliSmokeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.agent = self.root / "aw-agent.exe"
        self.engine = self.root / "aw-engine.exe"
        self.manifest = self.root / "native-build-evidence.json"
        self.agent.write_bytes(b"synthetic agent, not executable")
        self.engine.write_bytes(b"synthetic engine, not executable")
        self.revision = "a" * 40
        self.metadata = {
            "schema": 4, "edition": "standard", "revision": self.revision,
            "target": "x86_64-pc-windows-gnu",
            "binaries": {p.name: SMOKE.sha256(p) for p in (self.agent, self.engine)},
            "webui": {"build_id": "synthetic-build"},
        }

    def verify(self):
        self.manifest.write_text(json.dumps(self.metadata), encoding="utf-8")
        return SMOKE.build_identity(self.manifest, self.revision, self.agent, self.engine)

    def test_build_identity_binds_both_files(self):
        self.assertEqual(self.verify(), self.metadata)
        for binary in (self.agent, self.engine):
            with self.subTest(binary=binary.name):
                original = binary.read_bytes()
                binary.write_bytes(original + b"modified")
                try:
                    with self.assertRaisesRegex(AssertionError, "hash mismatch"):
                        self.verify()
                finally:
                    binary.write_bytes(original)

    def test_rejects_wrong_build_scope(self):
        for key, value in (("schema", 3), ("edition", "research"), ("revision", "b" * 40),
                           ("target", "x86_64-unknown-linux-gnu"), ("webui", {})):
            with self.subTest(key=key):
                original = self.metadata[key]
                self.metadata[key] = value
                try:
                    with self.assertRaises(AssertionError):
                        self.verify()
                finally:
                    self.metadata[key] = original

    def test_refuses_paths_outside_fixture_before_engine_start(self):
        directory = self.root / "fixture"
        output = json.dumps({"modules": {"aw-engine": {"data": str(self.root / "outside")}}})
        with ExitStack() as stack, mock.patch.object(SMOKE, "free_port", return_value=12345), \
                mock.patch.object(SMOKE.subprocess, "run", return_value=mock.Mock(stdout=output)), \
                mock.patch.object(SMOKE.subprocess, "Popen") as spawn:
            with self.assertRaisesRegex(AssertionError, "escaped fixture"):
                SMOKE.ManagedFixtureEngine(self.engine, directory, stack)
            spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
