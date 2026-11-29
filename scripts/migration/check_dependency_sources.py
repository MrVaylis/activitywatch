"""Инвентаризация Git-источников Cargo перед миграцией сборочного графа."""

from __future__ import annotations

import argparse
import json
import os
import re
import tomllib
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[2]
DEPENDENCY_TABLES = ("dependencies", "dev-dependencies", "build-dependencies")
FULL_REVISION = re.compile(r"[0-9a-fA-F]{40}")
LEGACY_WORKSPACES = ("aw-server-rust", "awatcher", "aw-notify", "aw-tauri/src-tauri")


def read_toml(path: Path) -> dict:
    with path.open("rb") as stream:
        return tomllib.load(stream)


def dependency_tables(manifest: dict):
    """Учитываем обычные, target-specific, workspace и patch зависимости."""
    for key in DEPENDENCY_TABLES:
        yield key, manifest.get(key, {})
    for target, section in manifest.get("target", {}).items():
        for key in DEPENDENCY_TABLES:
            yield f"target.{target}.{key}", section.get(key, {})
    yield "workspace.dependencies", manifest.get("workspace", {}).get("dependencies", {})
    for table in manifest.get("patch", {}).values():
        # Ключ patch может быть URL с credentials. Не включаем его в отчёт.
        yield "patch", table
    yield "replace", manifest.get("replace", {})


def source_identity(url: str) -> str:
    parsed = urlsplit(url.removeprefix("git+"))
    # Удаляем credentials, query и fragment; они могут содержать токены.
    if parsed.hostname:
        return f"{parsed.hostname.lower()}{parsed.path.rstrip('/').removesuffix('.git')}"
    return "<non-http-git-source>"


def is_upstream_server(identity: str) -> bool:
    return identity.lower() == "github.com/activitywatch/aw-server-rust"


def manifest_rows(path: Path, root: Path) -> list[dict]:
    rows = []
    for table, dependencies in dependency_tables(read_toml(path)):
        for name, spec in sorted(dependencies.items()):
            if not isinstance(spec, dict) or "git" not in spec:
                continue
            identity = source_identity(spec["git"])
            revision = spec.get("rev")
            flags = []
            if not isinstance(revision, str) or not FULL_REVISION.fullmatch(revision):
                flags.append("short_or_missing_revision")
            if "branch" in spec or "tag" in spec or not revision:
                flags.append("floating_selector")
            if is_upstream_server(identity):
                flags.append("upstream_server")
            rows.append({
                "manifest": path.relative_to(root).as_posix(),
                "table": table,
                "package": spec.get("package", name),
                "source": identity,
                "revision": revision if isinstance(revision, str) and re.fullmatch(r"[0-9a-fA-F]{7,40}", revision) else None,
                "findings": flags,
            })
    return rows


def lock_rows(path: Path, root: Path) -> list[dict]:
    groups = {}
    for package in read_toml(path).get("package", []):
        source = package.get("source", "")
        if not source.startswith("git+"):
            continue
        parsed = urlsplit(source.removeprefix("git+"))
        identity = source_identity(source)
        revision = parsed.fragment if FULL_REVISION.fullmatch(parsed.fragment) else None
        selectors = parse_qs(parsed.query)
        declared_rev = selectors.get("rev", [None])[0]
        flags = []
        if not revision:
            flags.append("missing_locked_revision")
        if "branch" in selectors or "tag" in selectors or not declared_rev:
            flags.append("floating_selector")
        elif not FULL_REVISION.fullmatch(declared_rev):
            flags.append("short_or_missing_revision")
        elif revision and declared_rev.lower() != revision.lower():
            flags.append("locked_revision_mismatch")
        if is_upstream_server(identity):
            flags.append("upstream_server")
        key = identity, revision, tuple(flags)
        groups.setdefault(key, []).append(package["name"])
    return [
        {"lock": path.relative_to(root).as_posix(), "source": identity,
         "revision": revision, "packages": sorted(names), "findings": list(flags)}
        for (identity, revision, flags), names in sorted(groups.items(), key=lambda item: str(item[0]))
    ]


def manifests_under(directory: Path) -> list[Path]:
    # Только Rust-исходники; не читаем зависимости из build output или node_modules.
    skip = {".git", "target", "node_modules", "dist", "build", "aw-webui"}
    result = []
    for current, subdirectories, files in os.walk(directory):
        subdirectories[:] = [name for name in subdirectories if name not in skip]
        if "Cargo.toml" in files:
            result.append(Path(current) / "Cargo.toml")
    return sorted(result)


def audit(root: Path, scope: str) -> dict:
    if scope == "legacy":
        workspaces = [root / directory for directory in LEGACY_WORKSPACES]
        manifests = [path for directory in workspaces for path in manifests_under(directory)]
        locks = [directory / "Cargo.lock" for directory in workspaces]
    else:
        workspaces = [root]
        manifests = [root / "Cargo.toml"]
        for directory in (root / "crates", root / "apps"):
            if directory.is_dir():
                manifests.extend(manifests_under(directory))
        locks = [root / "Cargo.lock"]
    required = [directory / "Cargo.toml" for directory in workspaces] + locks
    missing = sorted(path.relative_to(root).as_posix() for path in required if not path.is_file())
    manifest_findings = [row for path in sorted(set(manifests)) if path.is_file()
                         for row in manifest_rows(path, root)]
    lock_findings = [row for path in locks if path.is_file() for row in lock_rows(path, root)]
    issues = sum(bool(row["findings"]) for row in manifest_findings + lock_findings) + len(missing)
    return {"scope": scope, "missing": missing, "manifests": manifest_findings,
            "locks": lock_findings, "finding_count": issues}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=("legacy", "workspace"), default="workspace")
    parser.add_argument("--report-only", action="store_true", help="Отчёт без блокировки по findings")
    args = parser.parse_args()
    result = audit(ROOT, args.scope)
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2))
    return 0 if args.report_only or not result["finding_count"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
