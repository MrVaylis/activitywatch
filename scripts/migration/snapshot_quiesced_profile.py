"""Локальная проверяемая побайтовая копия явно выбранного остановленного профиля."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
from pathlib import Path


MANIFEST_VERSION = 1
LABEL = re.compile(r"[a-z][a-z0-9_-]{0,63}")
CHUNK_SIZE = 1024 * 1024


class SnapshotError(RuntimeError):
    pass


def checked_stat(path: Path):
    details = path.lstat()
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if stat.S_ISLNK(details.st_mode) or getattr(details, "st_file_attributes", 0) & reparse:
        raise SnapshotError("symlink or reparse point is unsupported")
    if not (stat.S_ISREG(details.st_mode) or stat.S_ISDIR(details.st_mode)):
        raise SnapshotError("unsupported file type")
    return details


def canonical_existing(path: Path) -> Path:
    if not path.is_absolute():
        raise SnapshotError("absolute source and destination paths are required")
    for ancestor in reversed((path, *path.parents)):
        checked_stat(ancestor)
    return path.resolve(strict=True)


def overlaps(left: Path, right: Path) -> bool:
    return left == right or left in right.parents or right in left.parents


def file_hash(path: Path, before) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    after = checked_stat(path)
    identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
    if identity(before) != identity(after):
        raise SnapshotError("source changed during hashing")
    return digest.hexdigest()


def scan(root: Path) -> list[dict]:
    entries = []

    def visit(path: Path, relative: str):
        details = checked_stat(path)
        entry = {"path": relative, "mode": stat.S_IMODE(details.st_mode), "mtime_ns": details.st_mtime_ns}
        if stat.S_ISDIR(details.st_mode):
            entries.append({**entry, "kind": "directory"})
            for child in sorted(path.iterdir(), key=lambda p: p.name):
                child_relative = f"{relative}/{child.name}" if relative else child.name
                visit(child, child_relative)
        else:
            entries.append({**entry, "kind": "file", "size": details.st_size, "sha256": file_hash(path, details)})

    visit(root, "")
    return entries


def content(entries: list[dict]) -> list[dict]:
    # Разные ФС могут округлять mtime и иначе представлять права. Побайтовая
    # сверка отделена от обязательной платформенной проверки ACL/ownership.
    return [{key: value for key, value in row.items() if key not in ("mode", "mtime_ns")} for row in entries]


def write_json(path: Path, value: dict):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=True, sort_keys=True, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def copy_file(source: Path, target: Path):
    checked_stat(source)
    with source.open("rb") as src, target.open("xb") as dst:
        shutil.copyfileobj(src, dst, CHUNK_SIZE)
        dst.flush()
        os.fsync(dst.fileno())
    shutil.copystat(source, target, follow_symlinks=False)


def copy_tree(source: Path, target: Path):
    details = checked_stat(source)
    if stat.S_ISDIR(details.st_mode):
        target.mkdir(mode=0o700)
        for child in sorted(source.iterdir(), key=lambda p: p.name):
            copy_tree(child, target / child.name)
        shutil.copystat(source, target, follow_symlinks=False)
    else:
        copy_file(source, target)


def verify_payload(destination: Path, manifest: dict) -> dict:
    if manifest.get("version") != MANIFEST_VERSION or not manifest.get("sources"):
        raise SnapshotError("invalid manifest version or empty source inventory")
    sources = manifest["sources"]
    if any(not LABEL.fullmatch(label) for label in sources):
        raise SnapshotError("invalid source label in manifest")
    payload = destination / "payload"
    if not stat.S_ISDIR(checked_stat(payload).st_mode):
        raise SnapshotError("payload is not a directory")
    if {child.name for child in payload.iterdir()} != set(sources):
        raise SnapshotError("payload source set mismatch")
    files = size = 0
    for label, expected in sorted(sources.items()):
        actual = scan(payload / label)
        if content(actual) != content(expected):
            raise SnapshotError(f"payload mismatch for source {label}")
        files += sum(row["kind"] == "file" for row in actual)
        size += sum(row.get("size", 0) for row in actual)
    return {"status": "VERIFIED_BYTES", "sources": len(sources), "files": files, "bytes": size}


def create_snapshot(sources: dict[str, Path], destination: Path, *, quiesced: bool) -> dict:
    if not quiesced:
        raise SnapshotError("stop all profile writers and confirm quiescence before snapshot")
    if not sources or any(not LABEL.fullmatch(label) for label in sources):
        raise SnapshotError("at least one valid source label is required")
    canonical = {label: canonical_existing(path) for label, path in sorted(sources.items())}
    if not destination.is_absolute() or destination.exists() or destination.is_symlink():
        raise SnapshotError("destination must be a new absolute path")
    destination = canonical_existing(destination.parent) / destination.name
    roots = list(canonical.values())
    for index, left in enumerate(roots):
        if overlaps(left, destination) or any(overlaps(left, right) for right in roots[index + 1:]):
            raise SnapshotError("source and destination roots must be disjoint")

    inventory = {label: scan(path) for label, path in canonical.items()}
    destination.mkdir(mode=0o700)
    marker = destination / "INCOMPLETE"
    marker.touch(exist_ok=False)
    payload = destination / "payload"
    payload.mkdir(mode=0o700)
    for label, source in canonical.items():
        copy_tree(source, payload / label)
    for label, source in canonical.items():
        if scan(source) != inventory[label]:
            raise SnapshotError(f"source changed during snapshot: {label}")
    manifest = {"version": MANIFEST_VERSION, "sources": inventory}
    result = verify_payload(destination, manifest)
    write_json(destination / "manifest.json", manifest)
    # Частичная копия остаётся с INCOMPLETE. Успех объявляется только после
    # побайтовой сверки и записи manifest, без удаления исходных данных.
    marker.rename(destination / "COMPLETE")
    return result


def verify_snapshot(destination: Path) -> dict:
    destination = canonical_existing(destination)
    if (destination / "INCOMPLETE").exists() or not (destination / "COMPLETE").is_file():
        raise SnapshotError("snapshot has no completion marker")
    checked_stat(destination / "COMPLETE")
    checked_stat(destination / "manifest.json")
    with (destination / "manifest.json").open("r", encoding="utf-8") as stream:
        manifest = json.load(stream)
    return verify_payload(destination, manifest)


def parse_sources(arguments: list[str]) -> dict[str, Path]:
    result = {}
    for item in arguments:
        label, separator, path = item.partition("=")
        if not separator or not path or not LABEL.fullmatch(label) or label in result:
            raise SnapshotError("invalid or duplicate --source LABEL=PATH")
        result[label] = Path(path)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--source", action="append", required=True, metavar="LABEL=PATH")
    create.add_argument("--destination", type=Path, required=True)
    create.add_argument("--quiesced", action="store_true", help="All profile writers stopped; verified externally")
    verify = commands.add_parser("verify")
    verify.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = (create_snapshot(parse_sources(args.source), args.destination, quiesced=args.quiesced)
                  if args.command == "create" else verify_snapshot(args.destination))
    except (SnapshotError, OSError, ValueError) as error:
        # OSError paths may contain private profile information; keep terminal
        # output free of actual paths/content. The backup remains local.
        detail = str(error) if isinstance(error, SnapshotError) else type(error).__name__
        parser.exit(1, f"snapshot failed: {detail}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
