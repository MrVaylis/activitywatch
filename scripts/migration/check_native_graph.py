#!/usr/bin/env python3
"""Проверка разрешённого Cargo-графа штатной native Windows поставки."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


TARGET = "x86_64-pc-windows-gnu"
GRAPH_PINS = {"standard": "scripts/migration/native-windows-graph.sha256",
              "tauri": "scripts/migration/native-windows-tauri-graph.sha256",
              "notify": "scripts/migration/native-windows-notify-graph.sha256",
              "sync": "scripts/migration/native-windows-sync-graph.sha256"}
LOCAL_PACKAGES = {
    "aw-engine": "apps/aw-engine/Cargo.toml",
    "aw-agent": "apps/aw-agent/Cargo.toml",
    "aw-sync-native": "apps/aw-sync-native/Cargo.toml",
    "aw-config": "crates/aw-config/Cargo.toml",
    "aw-contracts": "crates/aw-contracts/Cargo.toml",
    **{name: f"aw-server-rust/{name}/Cargo.toml" for name in (
        "aw-models", "aw-transform", "aw-datastore", "aw-query", "aw-client-rust")},
}
DEFAULT_MEMBERS = {"aw-engine", "aw-agent", "aw-config", "aw-contracts"}
MEMBERS = DEFAULT_MEMBERS | {"aw-sync-native"}
FORBIDDEN = {"aw-server", "aw-sync", "aw-notify-rs", "aw-tauri", "rocket", "rocket_http", "rocket_codegen", "tauri"}
EXPECTED_FEATURES = {"aw-engine": {"embedded-webui"}, "aw-client-rust": {"agent", "cli"},
                     "aw-datastore": {"bundled"}}
REQUIRED_EDGES = {"aw-engine": {"aw-config", "aw-datastore", "aw-models", "aw-query"},
                  "aw-agent": {"aw-client-rust", "aw-models"},
                  "aw-client-rust": {"aw-models", "aw-transform"}}


def index(items):
    result = {}
    for item in items:
        identity = item["id"]
        if identity in result:
            raise ValueError("Duplicate Cargo package or node identity")
        result[identity] = item
    return result


SHARED_PACKAGES = {name: LOCAL_PACKAGES[name] for name in
                   ("aw-config", "aw-client-rust", "aw-models", "aw-transform")}
NOTIFY_PACKAGES = {**SHARED_PACKAGES, "aw-notify-rs": "aw-notify/Cargo.toml"}
TAURI_PACKAGES = {**SHARED_PACKAGES, "aw-tauri": "aw-tauri/src-tauri/Cargo.toml"}
OPTIONAL = {"notify": (NOTIFY_PACKAGES, "aw-notify-rs", "aw-notify"),
            "tauri": (TAURI_PACKAGES, "aw-tauri", "aw-tauri")}


def validate_optional(metadata, root, variant):
    manifests, owner, binary = OPTIONAL[variant]
    workspace = (root / manifests[owner]).parent
    forbidden = (FORBIDDEN - {owner}) | {"tiny_http", "aw-notify-client"}
    required = {"aw-config", "aw-client-rust"}
    if variant == "tauri":
        forbidden.remove("tauri")
    else:
        required.add("aw-models")
    packages = index(metadata["packages"])
    nodes = index(metadata["resolve"]["nodes"])
    if (metadata["version"] != 1 or set(packages) != set(nodes)
            or Path(metadata["workspace_root"]).resolve(strict=True) != workspace):
        raise ValueError(f"Incomplete native {variant} workspace")
    local = {}
    for identity, package in packages.items():
        name, source = package["name"], package["source"]
        if name in forbidden:
            raise ValueError(f"Legacy service in native {variant} graph")
        if source is None:
            if name not in manifests or name in local or (
                    Path(package["manifest_path"]).resolve(strict=True) != (root / manifests[name]).resolve(strict=True)):
                raise ValueError(f"Unexpected local {variant} package")
            local[name] = identity
        elif source != "registry+https://github.com/rust-lang/crates.io-index" or name in manifests:
            raise ValueError(f"Unexpected {variant} dependency source")
    if set(local) != set(manifests):
        raise ValueError(f"Missing canonical {variant} dependency")
    entry = local[owner]
    binaries = [t for t in packages[entry]["targets"] if "bin" in t["kind"]]
    deps = {edge["pkg"] for edge in nodes[entry]["deps"]
            if any(k["kind"] is None for k in edge["dep_kinds"])}
    if (metadata["workspace_members"] != [entry] or metadata["workspace_default_members"] != [entry]
            or nodes[entry]["features"] != ["native-only"]
            or not {local[n] for n in required} <= deps
            or len(binaries) != 1 or binaries[0]["name"] != binary
            or Path(binaries[0]["src_path"]).resolve(strict=True) != workspace / "src/main.rs"):
        raise ValueError(f"Invalid native {variant} feature or entrypoint")
    return len(packages)


def validate(metadata, root, variant="standard"):
    if variant not in GRAPH_PINS:
        raise ValueError("Unknown native graph variant")
    root = root.resolve(strict=True)
    if variant in OPTIONAL:
        return validate_optional(metadata, root, variant)
    if metadata["version"] != 1 or Path(metadata["workspace_root"]).resolve(strict=True) != root:
        raise ValueError("Expected the native root workspace")
    packages = index(metadata["packages"])
    nodes = index(metadata["resolve"]["nodes"])
    if set(packages) != set(nodes):
        raise ValueError("Incomplete Cargo resolution")
    local = {}
    for identity, package in packages.items():
        name, source = package["name"], package["source"]
        if name in FORBIDDEN:
            raise ValueError(f"Legacy or optional package in standard native graph: {name}")
        if name in LOCAL_PACKAGES:
            expected = root / LOCAL_PACKAGES[name]
            if source is not None or name in local or Path(package["manifest_path"]).resolve(strict=True) != expected.resolve(strict=True):
                raise ValueError(f"Unexpected source or duplicate native package: {name}")
            local[name] = identity
        elif source != "registry+https://github.com/rust-lang/crates.io-index":
            raise ValueError(f"Unapproved dependency source: {name}")
    if set(local) != set(LOCAL_PACKAGES) or set(metadata["workspace_members"]) != {local[name] for name in MEMBERS}:
        raise ValueError("Incomplete native root package inventory")
    if set(metadata["workspace_default_members"]) != {local[name] for name in DEFAULT_MEMBERS}:
        raise ValueError("Unexpected default native workspace members")

    for name in ("aw-engine", "aw-agent"):
        targets = packages[local[name]]["targets"]
        binaries = [target for target in targets if "bin" in target["kind"]]
        expected = (root / "apps/aw-engine/src/main.rs" if name == "aw-engine" else
                    root / "aw-server-rust/aw-client-rust/src/bin/aw-agent.rs")
        if (len(binaries) != 1 or binaries[0]["name"] != name
                or Path(binaries[0]["src_path"]).resolve(strict=True) != expected.resolve(strict=True)):
            raise ValueError(f"Unexpected native binary entrypoint: {name}")
    sync = packages[local["aw-sync-native"]]
    sync_binaries = [target for target in sync["targets"] if "bin" in target["kind"]]
    if (len(sync_binaries) != 1 or sync_binaries[0]["name"] != "aw-sync-native"
            or sync_binaries[0].get("required-features") != ["local-sync"]
            or Path(sync_binaries[0]["src_path"]).resolve(strict=True) != (root / "apps/aw-sync-native/src/main.rs").resolve(strict=True)):
        raise ValueError("Optional native sync must require its explicit feature")
    sync_node = nodes[local["aw-sync-native"]]
    sync_runtime = {edge["pkg"] for edge in sync_node["deps"]
                    if any(kind["kind"] != "dev" for kind in edge["dep_kinds"])}
    if variant == "standard":
        if sync_node["features"] or sync_runtime:
            raise ValueError("Optional native sync must be inactive in the standard graph")
    elif (set(sync_node["features"]) != {"local-sync"}
          or not {local["aw-client-rust"], local["aw-models"]}.issubset(sync_runtime)):
        raise ValueError("Incomplete optional native sync graph")
    for name, required in EXPECTED_FEATURES.items():
        if not required.issubset(nodes[local[name]]["features"]):
            raise ValueError(f"Missing native features: {name}")
    if {"encryption", "encryption-vendored"} & set(nodes[local["aw-datastore"]]["features"]):
        raise ValueError("Standard native graph unexpectedly enables SQLCipher")
    for name, required in REQUIRED_EDGES.items():
        direct = {edge["pkg"] for edge in nodes[local[name]]["deps"]
                  if any(kind["kind"] is None for kind in edge["dep_kinds"])}
        if not {local[dep] for dep in required}.issubset(direct):
            raise ValueError(f"Missing native dependency edges: {name}")
    return len(packages)


def graph_digest(metadata, root, variant="standard"):
    # Исключаем абсолютные пути checkout и Cargo registry, сохраняя все
    # package identity, активные features, aliases и target/kind рёбра.
    validate(metadata, root, variant)
    packages = index(metadata["packages"])
    nodes = index(metadata["resolve"]["nodes"])
    manifests = OPTIONAL[variant][0] if variant in OPTIONAL else LOCAL_PACKAGES
    identities = {identity: [package["name"], package["version"],
                              package["source"] or manifests[package["name"]]]
                  for identity, package in packages.items()}
    if len({tuple(value) for value in identities.values()}) != len(identities):
        raise ValueError("Duplicate normalized Cargo package identity")
    normalized = []
    for identity, node in nodes.items():
        edges = []
        for edge in node["deps"]:
            kinds = sorted([[kind["kind"], kind["target"]] for kind in edge["dep_kinds"]],
                           key=lambda value: json.dumps(value, separators=(",", ":")))
            edges.append([edge["name"], identities[edge["pkg"]], kinds])
        normalized.append({"package": identities[identity], "features": sorted(node["features"]),
                           "dependencies": sorted(edges, key=lambda value: json.dumps(value, separators=(",", ":")))})
    graph = {"schema": 2, "target": TARGET, "variant": variant,
             "members": sorted(identities[identity] for identity in metadata["workspace_members"]),
             "default_members": sorted(identities[identity] for identity in metadata["workspace_default_members"]),
             "nodes": sorted(normalized, key=lambda node: node["package"])}
    return hashlib.sha256(json.dumps(graph, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--variant", choices=sorted(GRAPH_PINS), default="standard")
    parser.add_argument("--calculate", action="store_true", help="Print proposed graph pin for independent review; never used by release builds")
    args = parser.parse_args()
    try:
        metadata = json.load(sys.stdin)
        digest = graph_digest(metadata, args.root, args.variant)
        if not args.calculate:
            approved = (args.root / GRAPH_PINS[args.variant]).read_text(encoding="ascii").strip()
            if not re.fullmatch(r"[0-9a-f]{64}", approved) or approved != digest:
                raise ValueError("Resolved native graph differs from its approved pin")
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"native dependency graph: {error}", file=sys.stderr)
        return 2
    print(digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
