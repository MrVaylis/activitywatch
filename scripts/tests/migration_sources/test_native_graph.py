import copy
import importlib.util
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "migration" / "check_native_graph.py"
SPEC = importlib.util.spec_from_file_location("check_native_graph", SCRIPT)
graph = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(graph)


class NativeGraphTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        packages = []
        nodes = []
        for name, manifest in graph.LOCAL_PACKAGES.items():
            path = self.root / manifest
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            targets = []
            if name in {"aw-engine", "aw-agent", "aw-sync-native"}:
                entry = self.root / ("aw-server-rust/aw-client-rust/src/bin/aw-agent.rs" if name == "aw-agent" else
                                     f"apps/{name}/src/main.rs")
                entry.parent.mkdir(parents=True, exist_ok=True)
                entry.touch()
                targets.append({"name": name, "kind": ["bin"], "src_path": str(entry)})
                if name == "aw-sync-native":
                    targets[0]["required-features"] = ["local-sync"]
            packages.append({"id": name, "name": name, "version": "0.1.0", "source": None,
                             "manifest_path": str(path), "targets": targets})
            nodes.append({"id": name, "features": sorted(graph.EXPECTED_FEATURES.get(name, set())),
                          "deps": [{"name": dep, "pkg": dep, "dep_kinds": [{"kind": None, "target": None}]}
                                   for dep in sorted(graph.REQUIRED_EDGES.get(name, set()))]})
        self.metadata = {"version": 1, "workspace_root": str(self.root), "packages": packages,
                         "workspace_members": sorted(graph.MEMBERS),
                         "workspace_default_members": sorted(graph.DEFAULT_MEMBERS), "resolve": {"nodes": nodes}}

    def test_native_graph_accepts_shared_local_packages(self):
        self.assertEqual(graph.validate(self.metadata, self.root), len(graph.LOCAL_PACKAGES))

    def test_notify_requires_explicit_feature_and_local_dependencies(self):
        packages, nodes = [], []
        entry = "aw-notify-rs"
        for name, manifest in graph.NOTIFY_PACKAGES.items():
            path = self.root / manifest
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            packages.append({"id": name, "manifest_path": str(path), "name": name,
                             "version": "0.1.0", "source": None, "targets": []})
            nodes.append({"id": name, "features": [], "deps": []})
        binary = self.root / "aw-notify/src/main.rs"
        binary.parent.mkdir()
        binary.touch()
        next(p for p in packages if p["id"] == entry)["targets"].append(
            {"kind": ["bin"], "name": "aw-notify", "src_path": str(binary)})
        node = next(n for n in nodes if n["id"] == entry)
        node["features"] = ["native-only"]
        node["deps"] = [{"name": name, "pkg": name, "dep_kinds": [{"kind": None, "target": None}]}
                        for name in ("aw-config", "aw-client-rust", "aw-models")]
        data = {"version": 1, "workspace_root": str(binary.parents[1]), "packages": packages,
                "workspace_members": [entry], "workspace_default_members": [entry], "resolve": {"nodes": nodes}}
        self.assertEqual(len(graph.graph_digest(data, self.root, "notify")), 64)
        node["features"].append("legacy")
        with self.assertRaises(ValueError):
            graph.validate(data, self.root, "notify")
        node["features"].pop()
        node["deps"].pop()
        with self.assertRaises(ValueError):
            graph.validate(data, self.root, "notify")

    def test_digest_covers_all_features_edges_and_is_order_independent(self):
        original = graph.graph_digest(self.metadata, self.root)
        reversed_data = copy.deepcopy(self.metadata)
        reversed_data["packages"].reverse()
        reversed_data["workspace_members"].reverse()
        reversed_data["workspace_default_members"].reverse()
        reversed_data["resolve"]["nodes"].reverse()
        for node in reversed_data["resolve"]["nodes"]:
            node["features"].reverse()
            node["deps"].reverse()
        self.assertEqual(graph.graph_digest(reversed_data, self.root), original)
        for change in ("feature", "edge", "version", "target"):
            with self.subTest(change=change):
                data = copy.deepcopy(self.metadata)
                node = next(n for n in data["resolve"]["nodes"] if n["id"] == "aw-query")
                if change == "feature":
                    node["features"].append("unexpected")
                elif change == "edge":
                    node["deps"].append({"name": "extra", "pkg": "aw-models", "dep_kinds": [{"kind": None, "target": None}]})
                elif change == "version":
                    next(p for p in data["packages"] if p["id"] == "aw-query")["version"] = "0.1.1"
                else:
                    next(n for n in data["resolve"]["nodes"] if n["id"] == "aw-agent")["deps"][0]["dep_kinds"][0]["target"] = "cfg(windows)"
                self.assertNotEqual(graph.graph_digest(data, self.root), original)

    def test_optional_sync_has_separate_graph_and_cannot_enter_default_members(self):
        standard = graph.graph_digest(self.metadata, self.root)
        data = copy.deepcopy(self.metadata)
        sync = next(n for n in data["resolve"]["nodes"] if n["id"] == "aw-sync-native")
        sync["features"] = ["local-sync"]
        sync["deps"] = [{"name": name.replace("-", "_"), "pkg": name, "dep_kinds": [{"kind": None, "target": None}]}
                        for name in ("aw-client-rust", "aw-models")]
        self.assertNotEqual(graph.graph_digest(data, self.root, "sync"), standard)
        with self.assertRaisesRegex(ValueError, "inactive"):
            graph.validate(data, self.root)
        with self.assertRaisesRegex(ValueError, "Incomplete optional"):
            graph.validate(self.metadata, self.root, "sync")
        data["workspace_default_members"].append("aw-sync-native")
        with self.assertRaisesRegex(ValueError, "default native workspace"):
            graph.validate(data, self.root, "sync")

    def test_optional_sync_cannot_be_built_without_feature(self):
        data = copy.deepcopy(self.metadata)
        sync = next(p for p in data["packages"] if p["name"] == "aw-sync-native")
        sync["targets"][0].pop("required-features")
        with self.assertRaisesRegex(ValueError, "explicit feature"):
            graph.validate(data, self.root)

    def test_rejects_mixed_sources_and_optional_legacy_runtime(self):
        for name, source in (("aw-models", "git+https://example.invalid/repo"),
                             ("rocket", "registry+https://github.com/rust-lang/crates.io-index"),
                             ("other", "git+https://example.invalid/repo")):
            with self.subTest(name=name):
                data = copy.deepcopy(self.metadata)
                data["packages"].append({"id": "extra", "name": name, "source": source})
                data["resolve"]["nodes"].append({"id": "extra"})
                with self.assertRaises(ValueError):
                    graph.validate(data, self.root)

    def test_rejects_missing_agent_feature_and_non_runtime_dependency(self):
        for kind in ("feature", "edge", "encryption"):
            with self.subTest(kind=kind):
                data = copy.deepcopy(self.metadata)
                nodes = {node["id"]: node for node in data["resolve"]["nodes"]}
                if kind == "feature":
                    nodes["aw-client-rust"]["features"] = ["cli"]
                elif kind == "edge":
                    nodes["aw-agent"]["deps"][0]["dep_kinds"][0]["kind"] = "dev"
                else:
                    nodes["aw-datastore"]["features"].append("encryption")
                with self.assertRaises(ValueError):
                    graph.validate(data, self.root)

    def test_rejects_missing_package_and_wrong_agent_entrypoint(self):
        data = copy.deepcopy(self.metadata)
        data["packages"] = [p for p in data["packages"] if p["name"] != "aw-agent"]
        with self.assertRaises(ValueError):
            graph.validate(data, self.root)
        data = copy.deepcopy(self.metadata)
        package = next(p for p in data["packages"] if p["name"] == "aw-agent")
        package["targets"][0]["src_path"] = str(self.root / "apps/aw-engine/src/main.rs")
        with self.assertRaises(ValueError):
            graph.validate(data, self.root)


if __name__ == "__main__":
    unittest.main()
