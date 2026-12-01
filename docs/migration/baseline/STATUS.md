# M0 — состояние выполнения

Начало: 2026-11-29, исходная ветка `master`, baseline checkout `3b9553f5439e24741ba4264cf2ee7fb32b330fad`.

| Задача | Ответственный | Статус | Evidence / ограничение |
|---|---|---|---|
| M0.1 | root | PARTIAL | [SOURCES.md](SOURCES.md), `66d5d15`: 14 уникальных репозиториев, 18 gitlinks; ADR сохранения истории и лицензия aw-watcher-input открыты |
| M0.2 | API | PARTIAL | [API.md](API.md), `d5548d3`: 24 уникальные пары method/path, 53 HTTP characterization cases; runtime golden/target parity NOT_RUN |
| M0.3 | UI | SOURCE_INVENTORY_COMPLETE | [UI.md](UI.md), `4f38e73`: 209 requirement/case IDs, 26 route records, 78 Vue и 445 строк маркеров; E2E и семантическая полнота остаются открытыми |
| M0.4 | fixtures | VERIFIED_GENERATION | [FIXTURES.md](FIXTURES.md), `7afb746`: 100k/1m/10m, обе SQLite схемы, row counts/quick_check, исправленный Peewee range, SHA и sizes; импорт через runtime и peak RAM/disk NOT_RUN |
| M0.5 | root | PARTIAL | [BENCHMARKS.md](BENCHMARKS.md): текущий harness SHA `f3fc77e9…`, exploratory smoke, три 100k запуска с import/export и одиночный 10m synthetic run PASS; полная Q1–Q4 матрица и comparative baseline NOT_RUN |
| M0.6 | API/root | PARTIAL | 57 legacy packaging tests, 1 legacy query harness test, 19 API offline, 9 benchmark и 16 migration-source tests PASS; полный legacy suite, CI/release и runtime NOT_RUN |
| M0.7 | profile/root | PARTIAL | [PROFILE.md](PROFILE.md), `0b0d77c`: 18 state classes, source ACK/SQLCipher/discovery и предложенный denominator; ADR и фактическая приёмка открыты |

## Сводная проверка 29.11.2026

Отдельный временный Python 3.12 venv, pins и PATH описаны в BENCHMARKS.md. Из корня репозитория:

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:AW_FIXTURES_100K='1'
<isolated-venv>/Scripts/python.exe -X utf8 -B -m pytest -q --tb=no -p no:cacheprovider scripts/tests/test_assert_windows_pe_arch.py scripts/tests/test_generate_latest_json.py scripts/tests/test_windows_version_info.py scripts/tests/test_tauri_bundle_version.py scripts/tests/test_check_tauri_server.py scripts/tests/migration_baseline/test_sample_windows.py scripts/tests/migration_fixtures/test_generate.py scripts/tests/migration_api/test_offline.py scripts/tests/query_parity/test_harness.py::test_record_report_ignores_skipped_calls
```

Exit 0, **79 passed in 10.50s** (57 packaging, 7 sampler, 5 fixtures, 9 API offline, 1 query harness). Независимая статическая сверка UI/IDs/route/markers и API fixture hash также PASS. Это локальные targeted tests; продуктовые KPI и G0 не подтверждены.

## Независимый review

Четыре исполнителя (API, UI, профиль, fixtures), два независимых reviewer. В проверенных областях обнаружено 0 P0, 5 P1 и 6 P2. Исправлены Peewee timestamp range и подтверждена повторная генерация всех размеров; sampler отвергает гонку исчезнувшего потомка и сохраняет identity; уточнены import flags и encrypted query reader; исправлены UI C102/C103 и static navigation census. Для API исключён ложный gate PASS, добавлены привязка runtime к внешнему manifest и критические body assertions, изолирован divergent heartbeat, добавлены range/cache readbacks. Полная валидация Python build artifact, доказательство disposable isolation, полный semantic oracle и классификация расхождений остаются открытыми; runtime capture не запускался. Повторная независимая приёмка исправлений не проводилась; проверены targeted regression tests и статический census root-агентом.

Gate G0 остаётся OPEN до получения golden traces в подтверждённой изоляции, полного baseline Q1–Q4, согласования ADR, denominator и бюджета критериев владельцем. G1 зависит от G0. M1, M3 и M6 частично реализованы, M2, M4–M5 и M7–M9 остаются PLANNED. Никаких данных живого профиля в evidence; все fixtures синтетические. Платформа с неподтверждённым окружением отмечается NOT_RUN/BLOCKED.

## Реализация после базовой точки M0

| Область | Статус | Проверенное состояние |
|---|---|---|
| M1.1 workspace | PARTIAL | Корневой workspace и единый `Cargo.lock` включают `aw-config`, `aw-contracts` и `aw-engine`. Остальные legacy workspaces и исходные репозитории ещё не консолидированы |
| M1.3 configuration | PARTIAL | `aw-config` содержит resolver путей, versioned TOML, database discovery и локальный ownership registry. 17 resolver tests и 4 `aw-engine` adapter tests PASS. `aw-engine` разрешает явный `AW_ENGINE_DB_PATH` через `aw-config`, проверяет Local/Roaming candidates и fail-closed блокирует неоднозначную историю. Legacy consumers, межпроцессный writer ownership и полная миграция profile state остаются открыты |
| M1.4 contracts | PARTIAL | `aw-contracts` schema/export и TypeScript generation drift checks PASS. Полный перечень runtime контрактов ещё не закрыт |
| M1.5 CI | PARTIAL | Добавлена Windows/Linux/macOS workflow matrix. Локальные Windows проверки PASS, удалённые платформенные CI runs ещё не получены |
| M3 API vertical | PARTIAL | `apps/aw-engine` предоставляет отдельный `/api/v1` synthetic/read-only slice. 14 `aw-engine` tests и локальный process smoke для health/info/buckets, 404 и 405 PASS. Явный `AW_ENGINE_DB_PATH` проходит через `aw-config` discovery, а конфликтующие Local/Roaming histories блокируются. Legacy `/api/0` parity и durable write path не реализованы |
| M6 frontend | PARTIAL | `webui` SvelteKit scaffold, legacy route map, typed API client, fixture transport и cache/request-state. 17 Bun tests, Svelte diagnostics, production build и Prettier PASS. Visual/E2E/accessibility и API runtime acceptance NOT_RUN |

Эти реализации не меняют состояние gates. M1–M9 остаются незавершёнными до выполнения зависимых требований ROADMAP и получения полного evidence.
