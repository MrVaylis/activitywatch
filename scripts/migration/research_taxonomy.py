#!/usr/bin/env python3
"""Выводит AW_STUDY_TAXONOMY как упорядоченный JSON-массив пар [шаблон, категория]."""

import json
import runpy
from pathlib import Path


def study_rules() -> list[tuple[str, str]]:
    scripts = Path(__file__).resolve().parents[1]
    entries = runpy.run_path(str(scripts / "patch_research_edition_config.py"))["CATEGORY_MAP"]
    colors = runpy.run_path(str(scripts / "emit_research_category_preset.py"))["CATEGORY_COLORS"]
    if not isinstance(entries, list) or not entries:
        raise ValueError("Ожидался непустой список правил исследования")

    rules: dict[str, str] = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, tuple) or len(entry) != 2:
            raise ValueError(f"Некорректный формат правила {index}")
        pattern, label = entry
        if not isinstance(pattern, str) or not pattern.strip() or not pattern.isprintable():
            raise ValueError(f"Некорректный шаблон правила {index}")
        if not isinstance(label, str) or label not in colors or label == "Excluded":
            raise ValueError(f"Неизвестная категория браузера в правиле {index}")
        # Как в build_toml_table и _longest_match, при совпадении шаблонов
        # без учёта регистра побеждает первая категория.
        rules.setdefault(pattern.lower(), label)
    return list(rules.items())


if __name__ == "__main__":
    print(json.dumps(study_rules(), ensure_ascii=True, separators=(",", ":")))
