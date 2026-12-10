"""Проверка трассируемости утверждённого инвентаря обязательных UI cases."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
INVENTORY = ROOT / "docs/migration/baseline/UI.md"
REQUIRED_CASE_COUNT = 209
REQUIREMENT = re.compile(r"M03-UI-R(\d{3})")
CASE = re.compile(r"M03-UI-C(\d{3})")


def read_inventory(path: Path) -> dict:
    raw = path.read_bytes()
    lines = raw.decode("utf-8-sig").splitlines()
    section = None
    fixtures = set()
    cases = {}
    errors = []

    for line_number, line in enumerate(lines, start=1):
        if line.startswith("## "):
            section = line[3:]
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if section == "Синтетические fixture specifications":
            if len(cells) == 2 and re.fullmatch(r"[A-Z]+", cells[0]):
                fixtures.add(cells[0])
            continue
        if section != "Трассируемая матрица" or not (
            "M03-UI-R" in line or "M03-UI-C" in line
        ):
            continue

        if len(cells) != 10 or any(not cell for cell in cells):
            errors.append(f"line {line_number}: invalid matrix row")
            continue
        route, feature, state, api, requirement_id, fixture, case_id, expected, owner, source = cells
        requirement = REQUIREMENT.fullmatch(requirement_id)
        case = CASE.fullmatch(case_id)
        if not requirement or not case or requirement[1] != case[1]:
            errors.append(f"line {line_number}: invalid requirement/case pair")
            continue
        if fixture not in fixtures:
            errors.append(f"{case_id}: undeclared fixture {fixture}")
        if case_id in cases:
            errors.append(f"{case_id}: duplicate case")
            continue
        cases[case_id] = {
            "requirement_id": requirement_id,
            "case_id": case_id,
            "gate_id": "G6",
            "required": True,
            "route": route,
            "feature": feature,
            "state": state,
            "api": api,
            "fixture": fixture,
            "expected": expected,
            "owner": owner,
            "source": source,
            "status": "NOT_RUN",
        }

    required = {f"M03-UI-C{number:03d}" for number in range(1, REQUIRED_CASE_COUNT + 1)}
    missing = sorted(required - cases.keys())
    unexpected = sorted(cases.keys() - required)
    if missing:
        errors.append("missing cases: " + ", ".join(missing))
    if unexpected:
        errors.append("unexpected cases: " + ", ".join(unexpected))

    return {
        "inventory_sha256": hashlib.sha256(raw).hexdigest(),
        "required_case_count": REQUIRED_CASE_COUNT,
        "inventory_case_count": len(cases),
        "fixture_count": len(fixtures),
        "inventory_status": "FAIL" if errors else "PASS",
        "execution_status": "NOT_RUN",
        "errors": errors,
        "cases": [cases[key] for key in sorted(cases)],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, default=INVENTORY)
    parser.add_argument("--list-cases", action="store_true", help="Включить строки cases в JSON")
    args = parser.parse_args()
    report = read_inventory(args.inventory)
    if not args.list_cases:
        del report["cases"]
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["inventory_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
