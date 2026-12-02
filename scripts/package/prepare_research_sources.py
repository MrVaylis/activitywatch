#!/usr/bin/env python3
"""Подготовить Research Edition в отдельном сборочном checkout.

Stdout содержит только JSON для AW_PRESET_CATEGORY_SETS; ошибки и журналы
патчеров идут в stderr. При любой ошибке продолжать сборку нельзя.
"""

import argparse
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def prepare(root: Path, target: str) -> str:
    commands = [
        ["scripts/patch_research_edition_config.py", "aw-watcher-window/aw_watcher_window/config.py"],
    ]
    if target == "qt":
        commands.append(["scripts/patch_research_edition_awqt.py", "aw-qt/aw_qt/config.py"])
    commands.append(["scripts/patch_research_edition_export.py"])
    for args in commands:
        subprocess.run([sys.executable, *args], cwd=root, stdout=sys.stderr, check=True)
    return subprocess.check_output(
        [sys.executable, "scripts/emit_research_category_preset.py"], cwd=root, text=True,
    ).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("qt", "tauri"))
    args = parser.parse_args()
    print(prepare(ROOT, args.target))


if __name__ == "__main__":
    main()
