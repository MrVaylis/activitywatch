"""Статическая сверка матрицы 06. Приложения и тестовые серверы не запускаются."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs/migration"
BASE = DOCS / "baseline"
MATRIX = DOCS / "VERIFICATION-MATRIX.md"
BUDGETS = DOCS / "VERIFICATION-DECISIONS.md"
ENGINE = ROOT / "apps/aw-engine/src"
TESTS = ROOT / "scripts/tests"

sys.path.insert(0, str(ROOT))
from scripts.migration.check_ui_case_inventory import read_inventory
from scripts.tests.migration_api import inventory


# Независимый минимальный состав редакции 1. Новую строку нужно классифицировать.
GROUPS = {
    "ADR": "002 003 007",
    "G1": "GRAPH PATH AUDIT",
    "G2": "STATE WAL RESTORE FAULT PROP RESEARCH ARCHIVE",
    "W": """CreateBucket create-plain UpdateBucket DeleteBucket Events bulk Heartbeat merge
            UpdateEvent CompareAndUpdateEvent DeleteEvents delete-many CompareAndDeleteEvent
            DurableImport multipart parts DurableSettingWrite setting-null setting-delete
            m6-categories m6-views m6-alerts m6-preferences m6-privacy
            timer-start timer-stop timer-edit timer-delete timer-pulse DurableSyncPublication
            enqueue dequeue pull push stage lease notify config module autostart profile backup
            restore archive-export archive-import archive-upload archive-cancel
            InitializeDurable InsertEvents DeleteEventsById SetKeyValue SetKeyValueAndCommit
            SetJsonFieldAndCommit DeleteKeyValue RenameBucket MigrateHostname
            MigrateTestBucketNames ForceCommit Close""",
    "F": "denied full before after loss disconnect retry conflict distinct race busy scope",
    "H": "AUTH CORS PIN PARSE LIMIT BODY EXPORT BUSY STATIC LEGACY",
    "Q": "LANGUAGE CACHE BOUND CORPUS",
    "Q1": "RAM CPU START WRITE QUERY PROC UI HEAP ACK SOAK RATE",
    "Q2": "QUEUE IO WAKE SIZE DOM PRIV",
    "Q3": "ENV DATA RUN FACTORS",
    "Q4": "G0 G1 G2 G3 G4 G5 G6 G7 G8 G9",
}
ROLES = set("OWNER QA API UI DATA PRIV BUILD PERF QUERY NATIVE".split())
BLOCKED = {"ADR-002", "ADR-003", "ADR-007"}
FIELDS = "case_id gate_id owner fixture check expected evidence status".split()
PREFIXES = {"V": "/api/v1", "P": "/api/v1/profile-bound", "R": "/api/v1/version-bound"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def exact(label, actual, expected):
    actual, expected = set(actual), set(expected)
    require(actual == expected, f"{label}: пропущены {sorted(expected - actual)}, "
                                f"лишние {sorted(actual - expected)}")


def read(path):
    return path.read_text(encoding="utf-8-sig")


def pinned(path, digest, *, tables=False):
    """Фиксируем исходные связи и ожидания независимо от CRLF/LF."""
    data = read(path)
    if tables:
        data = "\n".join(line for line in data.splitlines() if line.startswith("|"))
    actual = hashlib.sha256(data.encode("utf-8")).hexdigest()
    require(actual == digest, f"{path.name}: изменение baseline требует сверки ({actual})")
    return data


def rows_from(markdown):
    rows = {}
    for number, line in enumerate(markdown.splitlines(), 1):
        if not line.startswith("|") or line.startswith(("| ID |", "|---")):
            continue
        cells = [item.strip() for item in line[1:-1].split("|")]
        require(line.endswith("|") and len(cells) == len(FIELDS)
                and all(v.upper() not in {"", "-", "—", "TBD", "TODO", "N/A"} for v in cells),
                f"строка {number}: нужны восемь заполненных колонок")
        row = dict(zip(FIELDS, cells))
        key, gate, owner = cells[:3]
        require(key not in rows, f"{key}: повтор ID")
        if key.startswith("F-"):
            require(gate == owner == "W", f"{key}: требуется наследование от W")
        else:
            require(re.fullmatch(r"G[0-9]", gate) and set(owner.split("+")) <= ROLES,
                    f"{key}: неизвестный gate или владелец")
        if key.startswith(("HTTP-", "DSL-", "H-")):
            require(gate == "G3", f"{key}: требуется G3")
        if key.startswith("Q4-"):
            require(gate == key[3:], f"{key}: неверный gate")
        expected = "BLOCKED" if key in BLOCKED else "NOT_RUN"
        require(row["status"] == expected, f"{key}: ожидается {expected}")
        rows[key] = dict(row, requirement_id=key)
    return rows


def registered_routes():
    """Только явные .route в Axum. При смене синтаксиса требуем ручной сверки."""
    result = {}
    router = read(ENGINE / "lib.rs")
    for fragment in ('common_api_routes("/api/v1")', 'bound_api_routes(PROFILE_BOUND_PREFIX)',
                     'bound_api_routes(VERSION_BOUND_PREFIX)', 'm6::m6_routes(prefix)',
                     'v1_extra_routes(prefix)', 'sync_replica::routes(prefix)',
                     'archive::routes(prefix)', '"/api/v1/profile-bound"', '"/api/v1/version-bound"'):
        require(fragment in router, f"проверить регистрацию {fragment}")
    for path in ENGINE.rglob("*.rs"):
        if "tests" in path.relative_to(ENGINE).parts:
            continue
        source = read(path)
        for block in source.split(".route(")[1:]:
            route = re.match(r'\s*(?:&format!\()?"([^"]+)"\)?,', block)
            require(route, f"{path.name}: неизвестная форма .route")
            suffix = route[1].removeprefix("{prefix}").replace("{{", "{").replace("}}", "}")
            scope = "PR" if path.name in {"m6.rs", "sync_replica.rs", "archive.rs"} else "VPR"
            if suffix == "/sync/publish":
                scope = "PR"  # В lib.rs также зарегистрирован явный запрет Research.
            if suffix.startswith("/api/v1/"):
                scope, suffix = "V", suffix[len("/api/v1"):]
            handler = block[route.end():].split("\n}", 1)[0]
            methods = re.findall(r"\b(get|post|put|delete|patch|head|options)\(", handler)
            require(methods, f"{suffix}: нет HTTP-метода")
            for method in methods:
                key = method.upper() + " " + suffix
                require(key not in result or key == "POST /sync/publish", f"{key}: повтор маршрута")
                result[key] = scope
    return result


def route_name(key):
    method, suffix = key.removeprefix("HTTP-").split(" ", 1)
    suffix = suffix.replace("E", "B/events", 1) if suffix.startswith("E") else suffix
    if suffix.startswith("B"):
        suffix = "/buckets/{bucket_id}" + suffix[1:]
    return method + " " + suffix


def check_sources(rows, budgets):
    core = {f"{group}-{name}" for group, names in GROUPS.items() for name in names.split()}
    core.update(f"P{i:02}" for i in range(1, 10))
    exact("матрица", (k for k in rows if not k.startswith(("HTTP-", "DSL-"))), core)
    exact("бюджеты", re.findall(r"^\| (Q1-\w+) \|", budgets, re.M),
          (k for k in core if k.startswith("Q1-")))
    require("Все числа ниже предложены для обсуждения" in budgets, "нет оговорки о бюджетах")
    for group in ("SCOPE", "ORACLE", "ADR-002", "ADR-003", "ADR-007", "BUDGET"):
        require(f"| {group} |" in budgets, f"{group}: нет вопроса владельцу")

    functions = inventory.query_functions()
    require(len(set(functions["python"])) == 23 and len(set(functions["rust"])) == 26,
            "изменился реестр DSL")
    exact("DSL", (k[4:] for k in rows if k.startswith("DSL-")), functions["rust"])
    require(set(functions["python"]) <= set(functions["rust"]), "потеря функции Python")
    writer = read(ROOT / "aw-server-rust/aw-datastore/src/worker.rs")
    variants = writer.split("pub enum DurableMutation {", 1)[-1].split("\n}", 1)[0]
    names = re.findall(r"^    (\w+)[ (,]", variants, re.M)
    require(len(names) == 9 and all("W-" + name in rows for name in names),
            "требуется сверка DurableMutation")
    commands = writer.split("pub enum Command {", 1)[-1].split("\n}", 1)[0]
    # Закрытый список команд чтения, подготовки и диспетчеризации без отдельной W.
    indirect = set("""Export NativeExport NativeExportCsv ExportCsv FilterEvents DurableWrite
                      ImportArchive RefreshPrivacyFilter ReloadBuckets""".split())
    registered = set(re.findall(r"^    (\w+)\(", commands, re.M))
    require(indirect <= registered, "изменился состав команд writer")
    for command in registered - indirect:
        require(command.startswith("Get") or "W-" + command in rows,
                f"{command}: нет проверки команды writer")
    resources = read(ENGINE / "m6.rs").split("enum Resource {", 1)[-1].split("\n}", 1)[0]
    exact("M6", (k[5:] for k in rows if k.startswith("W-m6-")),
          (name.lower() for name in re.findall(r"^    (\w+),", resources, re.M)))
    routes = registered_routes()
    http = {route_name(k): row["fixture"] for k, row in rows.items() if k.startswith("HTTP-")}
    exact("HTTP", http, routes)
    require(http == routes, "HTTP: несовпадение префиксов")
    legacy = {row["key"].replace("/api/0/", "/") for row in
              inventory.python_routes() + inventory.rust_routes()}
    require(len(legacy) == 24 and legacy <= routes.keys(), "требуется сверка legacy HTTP")
    return legacy


def profile_cases():
    records = re.findall(r"^\| (P\d\d) ([^|]+) \| [^|]+ \| [^|]+ \|$",
                         read(BASE / "PROFILE.md"), re.M)
    exact("manifest", (code for code, _ in records), (f"P{i:02}" for i in range(1, 19)))
    for code, name in records:
        yield dict(case_id="PROFILE-" + code, requirement_id="G2-STATE", gate_id="G2",
                   owner="DATA+NATIVE", fixture=name + " · present/absent/unknown",
                   check=f"PROFILE §3 {code} · сверить владельца, схему, digest и recovery",
                   expected="Свой объект восстановим по политике, чужой и legacy не затронуты",
                   evidence="Manifest до и после, запись " + code, status="NOT_RUN")


def baseline_cases():
    decisions = pinned(BASE / "DECISIONS.md",
                       "da07fc33c56889f6e9ba6b63d2e4844849250e015fc907a15520615ddbe0946e",
                       tables=True)
    differences = {}
    for line in decisions.splitlines():
        if not line.startswith("| `"):
            continue
        _, ids, reason, policy, _ = line.split("|")
        for key in re.findall(r"`([^`]+)`", ids):
            require(key not in differences, f"{key}: повтор расхождения")
            differences[key] = (reason.strip(), policy.strip())
    corpus = json.loads(pinned(TESTS / "migration_api/cases.json",
                               "f40f793136ab3bd5a6589491993192790c156bbef0db5d41e71dcf1e8c08dbbb"))
    ids = {case["id"] for case in corpus}
    require(len(ids) == len(corpus) == 53 and len(differences) == 37 and differences.keys() <= ids,
            "нарушена историческая разбивка HTTP")
    for case in corpus:
        key = case["id"]
        reason, policy = differences.get(key, ("MATCH", "H-LEGACY"))
        kind = "DIFFERENT" if key in differences else "MATCH"
        if key in {"insert-bulk", "invalid-limit"}:
            kind = "EXPECTATION_MISMATCH"
        req = case["request"]
        oracle = {k: v for k, v in case.items() if k not in {"id", "request"}}
        yield dict(case_id="BASE-" + key, requirement_id=policy, gate_id="G0", owner="API",
                   fixture="cases.json#" + key, check=req["method"] + " " + req["path"],
                   expected=f"Сверить fixture и исторический {kind}: {reason}",
                   fixture_oracle=oracle, historical=kind,
                   evidence="Два wire ответа и diff с политикой", status="NOT_RUN")

    known = pinned(TESTS / "query_parity/known_failures.txt",
                   "fb83aba08ae13b721768073d95c0dfe42037c433e8e54893777b57a7b0732281")
    for line in known.splitlines():
        key, cause = line.split(maxsplit=1)
        yield dict(case_id="KNOWN-" + key, requirement_id="P05", gate_id="G3", owner="QUERY",
                   fixture="query_parity/" + key, check="Повтор и независимый oracle",
                   expected="Сверить результат и разобрать прежние причины " + cause,
                   evidence="Golden, diff, XFAIL или XPASS при наличии", status="NOT_RUN")

    pinned(BASE / "UI.md", "aaac489f2d2e268fc25fd311a246f09130cd1e36c79a9325cbe24ab8d67a6b13",
           tables=True)
    ui = read_inventory(BASE / "UI.md")
    require(not ui["errors"] and len(ui["cases"]) == 209 and ui["fixture_count"] == 24
            and len({c["fixture"] for c in ui["cases"]}) == 24, "нарушен UI-инвентарь")
    for case in ui["cases"]:
        yield dict(case, check=case["route"] + " · " + case["feature"],
                   evidence="Trace " + case["case_id"] + " и снимок спорного состояния")


def expand(rows, legacy):
    for key, row in rows.items():
        if key.startswith("F-"):
            continue
        if key.startswith("HTTP-"):
            method, suffix = route_name(key).split()
            for code in row["fixture"]:
                yield dict(row, case_id=key + "-" + code,
                           check=f"{method} {PREFIXES[code]}{suffix} · " + row["check"])
            if route_name(key) in legacy:
                yield dict(row, case_id=key + "-legacy", requirement_id="H-LEGACY",
                           check=f"{method} /api/0{suffix}", fixture="Legacy route",
                           expected="Явный отказ Engine, семантика отдельно через v1")
            continue
        yield row
        if key.startswith("W-"):
            for name, fault in rows.items():
                if name.startswith("F-"):
                    yield dict(row, case_id=key + "/" + name, fault_id=name,
                               expected=fault["expected"] + ". Контроль успеха W: " + row["expected"],
                               **{field: row[field] + " · " + fault[field]
                                  for field in ("fixture", "check", "evidence")})
    yield from profile_cases()
    yield from baseline_cases()


def validate(markdown, budgets, verbose=False):
    rows = rows_from(markdown)
    legacy = check_sources(rows, budgets)
    cases = list(expand(rows, legacy))
    require(len({c["case_id"] for c in cases}) == len(cases), "повтор case_id после развёртки")
    groups = Counter(key.split("-")[0] for key in rows)
    report = {
        "inventory_status": "PASS", "execution_status": "NOT_RUN", "release": "RELEASE_NO_GO",
        "matrix_rows": len(rows), "plan_cases": len(cases),
        "status_counts": Counter(c["status"] for c in cases),
        "profile_classes": sum(c["case_id"].startswith("PROFILE-") for c in cases),
        "dsl": groups["DSL"], "http_templates": groups["HTTP"], "legacy_routes": len(legacy),
        "http_baseline": Counter(c["historical"] for c in cases if "historical" in c),
        "known_query_cases": sum(c["case_id"].startswith("KNOWN-") for c in cases),
        "mutations": groups["W"], "faults": groups["F"],
        "mutation_fault_pairs": sum("/F-" in c["case_id"] for c in cases),
        "ui_cases": sum(c.get("required", False) for c in cases),
        "ui_fixtures": sorted({c["fixture"] for c in cases if c.get("required")}),
    }
    if verbose:
        report["cases"] = cases
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list-cases", action="store_true", help="Вывести развёрнутую матрицу")
    args = parser.parse_args()
    try:
        report = validate(read(MATRIX), read(BUDGETS), args.list_cases)
    except (OSError, ValueError, SyntaxError) as error:
        print(json.dumps({"inventory_status": "FAIL", "execution_status": "NOT_RUN",
                          "error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
