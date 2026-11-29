import importlib.util
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "migration" / "check_dependency_sources.py"
SPEC = importlib.util.spec_from_file_location("check_dependency_sources", SCRIPT)
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)
REV = "a" * 40


class DependencySourcesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_manifest_target_and_workspace_and_patch(self):
        path = self.write("Cargo.toml", f'''
[dependencies]
normal = {{ path = "local" }}
[workspace.dependencies]
aw-server = {{ git = "https://github.com/ActivityWatch/aw-server-rust.git", branch = "master" }}
[target.'cfg(windows)'.build-dependencies]
other = {{ git = "https://github.com/example/other", rev = "{REV}" }}
[patch.crates-io]
third = {{ git = "https://github.com/example/third", rev = "abc1234" }}
''')
        rows = {row["package"]: row for row in audit.manifest_rows(path, self.root)}
        self.assertEqual(set(rows), {"aw-server", "other", "third"})
        self.assertEqual(rows["other"]["findings"], [])
        self.assertEqual(rows["third"]["findings"], ["short_or_missing_revision"])
        self.assertIn("floating_selector", rows["aw-server"]["findings"])
        self.assertIn("upstream_server", rows["aw-server"]["findings"])

    def test_lock_groups_packages_and_checks_exact_revision(self):
        source = f"git+https://github.com/example/repo?rev={REV}#{REV}"
        path = self.write("Cargo.lock", f'''
[[package]]
name = "a"
source = "{source}"
[[package]]
name = "b"
source = "{source}"
[[package]]
name = "c"
source = "git+https://github.com/example/repo?rev={REV}#{'b' * 40}"
''')
        rows = audit.lock_rows(path, self.root)
        self.assertEqual(len(rows), 2)
        good = next(row for row in rows if row["packages"] == ["a", "b"])
        self.assertEqual(good["findings"], [])
        bad = next(row for row in rows if row["packages"] == ["c"])
        self.assertEqual(bad["findings"], ["locked_revision_mismatch"])

    def test_missing_lock_fails_and_generated_manifests_are_ignored(self):
        self.write("Cargo.toml", "[workspace]\nmembers = []\n")
        self.write("crates/example/target/foo/Cargo.toml", "not valid toml")
        report = audit.audit(self.root, "workspace")
        self.assertEqual(report["missing"], ["Cargo.lock"])
        self.assertEqual(report["finding_count"], 1)

    def test_url_credentials_are_not_reported(self):
        path = self.write("Cargo.toml", '''
[dependencies]
example = { git = "https://secret:password@github.com/example/repo?token=private", rev = "private" }
''')
        row = audit.manifest_rows(path, self.root)[0]
        self.assertEqual(row["source"], "github.com/example/repo")
        self.assertIsNone(row["revision"])
        self.assertNotIn("secret", repr(row))
        self.assertNotIn("private", repr(row))


if __name__ == "__main__":
    unittest.main()
