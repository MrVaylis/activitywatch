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

## Следующий срез 01.12.2026 — hardening миграции и функциональный UI

Исходная root-ревизия `ec3e883`. Четыре исполнителя, включая независимый reviewer. Проверки выполнены на синтетических профилях; активные сборщики, личная история и рабочий профиль не использовались. Исторический baseline остаётся pinned на исходных SHA.

| Компонент | Изменение / evidence | Статус |
| --- | --- | --- |
| M2 datastore | `aw-server-rust` `773a682`: импорт Peewee и явно выбранной SQLite v1, INTEGER/REAL timestamps с проверкой Python semantics, bucket data, кратность дублей, read-only snapshot, отказ orphan/corrupt rows, безопасные ошибки INSERT, атомарный first-init marker и restart retry; закрытый response receiver больше не убивает worker. `cargo test --locked --offline -p aw-datastore --jobs 1 -- --skip legacy_import::import::test_legacy_dbfile_path_is_pinned --skip legacy_import::import::test_legacy_import` — **121 PASS**, 2 filtered, exit 0; `cargo check --locked --offline -p aw-server --bin aw-server --jobs 1` with legacy `AW_WEBUI_DIR` — exit 0 after commit | PARTIAL |
| M3 read-only engine | `cargo test --locked --offline --workspace --jobs 1` — **38 PASS** (17 config, 5 contracts, 11 engine lib, 4 engine config, 1 startup). Sidecar guard, startup readiness и отказ AW_DB_PASSWORD без раскрытия значения. Тестовые snapshots создаются синхронно, без фонового quick_check | PARTIAL |
| M0/G0 Windows capture | `python -X utf8 -B -m pytest -p no:cacheprovider -q --tb=short scripts/tests/migration_api/test_offline.py scripts/tests/query_parity/test_harness.py::test_record_report_ignores_skipped_calls` при `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` — **32 PASS**. Реальный synthetic loopback HTTP через временный venv/Job Object, проверены PID membership, lifecycle сокета и cleanup. Golden Python/Rocket capture NOT_RUN: отсутствуют проверенные baseline venv, exe и manifests | PARTIAL |
| M6 SvelteKit | `/activity`, `/timeline`, `/search`, `/buckets`, `/buckets/:id`, `/report`, `/work-report`: deterministic UTC ranges, фильтры, группировки, AFK, таблицы и локальный CSV/JSON export. `bun test --max-concurrency=1 --timeout 10000` — **25 PASS / 143 assertions**, `bun --smol run --bun check` — 0 errors/warnings, scoped Prettier PASS; `bun --smol run --bun build` — exit 0, static output; CSV formula neutralization covered by regression | PARTIAL |
| M7 Tauri | `aw-tauri` `6e796fa`: Common Controls v6 встроен MSVC линкером через build.rs; удалён CI workaround. `cargo test --locked --offline --jobs 1 --lib --no-run`, извлечение PE RT_MANIFEST через mt.exe и запуск идентичного harness без sidecar — **103 PASS**, 7 filtered (registry и Known Folders tests). Тесты выполнены до repin сервера; production EXE, полный CI и OS matrix NOT_RUN | PARTIAL |
| Dependency pins | `aw-notify` `b1dc85d`, `awatcher` `ef7cec2`, `aw-tauri` `6e796fa`: опубликованный pin `773a682e5f7541d4478fab45dbbd5fec5b68b7ef`; `cargo metadata --locked --format-version 1 --filter-platform x86_64-pc-windows-msvc` для notify/Tauri и `x86_64-unknown-linux-gnu` для awatcher — exit 0; `python -X utf8 -B -m unittest discover -s scripts/tests/migration_sources -q` — 16 PASS | VERIFIED resolution; runtime NOT_RUN |

Независимый review M2/M3 выявил 3 P1: REAL timestamps, потеря retry после первого сбоя и раскрытие event payload в ошибке INSERT. Для каждого внесено исправление; targeted tests PASS, повторный независимый review после правок не выполнялся. Остались full profile/ID/name fidelity, default discovery SQLite v1, metadata conflict reconciliation, миграция и валидность encrypted/WAL snapshots, полная семантическая проверка повреждённых event rows, bounded command queue/cancellation, deadlines, ownership и differential query/API parity. Для UI остаются DST/logical day, multidevice dedup, CRUD, настройки, остальные маршруты и 209 обязательных сценариев E2E. Временно выбран UTC с началом недели в понедельник, пересекающиеся интервалы разных источников суммируются; это ограничения fixture-среза.

G0–G9 OPEN. G8 (native-only signed artifacts, resource budgets, platform matrix и 72h soak) и G9 (явное решение владельца, backup/cutover и live acceptance) остаются обязательными. `RELEASE_NO_GO` сохраняется. Публикация source commits не является выпуском или установкой кандидата.
