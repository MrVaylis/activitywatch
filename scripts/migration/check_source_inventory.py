"""Сверка исторических gitlinks с таблицами M0.1 по локальным Git-объектам."""

import os
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
INVENTORY = ROOT / "docs/migration/baseline/SOURCES.md"
GIT_ENV = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1"}


def table_rows(markdown, heading, columns):
    _, marker, section = markdown.partition(f"\n## {heading}\n")
    if not marker:
        raise ValueError(f"В SOURCES.md отсутствует раздел «{heading}»")
    section = section.split("\n## ", 1)[0]
    rows = [line.split("|")[1:-1] for line in section.splitlines() if line.startswith("|")]
    if len(rows) < 3 or any(len(row) != columns for row in rows):
        raise ValueError(f"Некорректная таблица в разделе «{heading}»")
    for row in rows[2:]:
        path, value = (re.fullmatch(r"`([^`]+)`", cell.strip()) for cell in row[:2])
        if not path or not value:
            raise ValueError(f"Некорректный путь или pin в разделе «{heading}»")
        yield path[1], value[1]


def documented_pins(markdown):
    unique = {}
    for path, pin in table_rows(markdown, "Уникальные репозитории", 4):
        if path in unique or not re.fullmatch(r"[0-9a-f]{40}", pin):
            raise ValueError(f"Повторный путь или некорректный SHA: {path}")
        unique[path] = pin
    if "." not in unique:
        raise ValueError("В SOURCES.md отсутствует строка корневого репозитория `.`")

    pins = unique.copy()
    for path, canonical in table_rows(markdown, "Повторные экземпляры", 2):
        if path in pins or canonical not in unique or canonical == ".":
            raise ValueError(f"Некорректная ссылка на канонический путь: {path} → {canonical}")
        pins[path] = unique[canonical]
    return pins


def git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        encoding="utf-8",
        env=GIT_ENV,
    )
    if result.returncode:
        raise ValueError(f"{repo}: git {args[0]}: {result.stderr.strip()}")
    return result.stdout


def pinned_tree(path, pin):
    yield path, pin
    repo = ROOT / path
    if not repo.is_dir():
        raise ValueError(f"{path}: checkout подрепозитория отсутствует")
    git_root = Path(git(repo, "rev-parse", "--show-toplevel").strip())
    if git_root.resolve() != repo.resolve():
        raise ValueError(f"{path}: checkout подрепозитория не инициализирован")

    entries = git(repo, "ls-tree", "-r", "-z", "--full-tree", f"{pin}^{{commit}}")
    for entry in entries.split("\0"):
        if entry.startswith("160000 commit "):
            metadata, child = entry.split("\t", 1)
            child_path = child if path == "." else f"{path}/{child}"
            yield from pinned_tree(child_path, metadata.split()[2])


def check_inventory(markdown):
    expected = documented_pins(markdown)
    baseline = expected["."]
    count = len(expected) - 1
    for path, pin in pinned_tree(".", baseline):
        if path not in expected:
            raise ValueError(f"Gitlink {path} отсутствует в SOURCES.md")
        documented = expected.pop(path)
        if pin != documented:
            raise ValueError(f"{path}: в Git {pin}, в SOURCES.md {documented}")
    if expected:
        raise ValueError(f"Нет в закреплённых деревьях: {', '.join(sorted(expected))}")
    return baseline, count


def main():
    try:
        baseline, count = check_inventory(INVENTORY.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print(f"PASS: {baseline}, проверено gitlinks: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
