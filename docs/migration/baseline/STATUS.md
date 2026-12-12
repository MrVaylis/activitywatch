# M0 — состояние выполнения

Начало: 2026-11-29, исходная ветка `master`, baseline checkout `3b9553f5439e24741ba4264cf2ee7fb32b330fad`.

| Задача | Ответственный | Статус | Evidence / ограничение |
|---|---|---|---|
| M0.1 | root | PARTIAL | [SOURCES.md](SOURCES.md): 14 уникальных репозиториев, проверены 18 исторических gitlinks. Утверждение ADR сохранения истории и комплекта notices `aw-watcher-input` открыто |
| M0.2 | API | PARTIAL | [API.md](API.md): 24 уникальные пары method/path, Windows и изолированный Linux capture выполнили по 53 HTTP-сценария на каждом из двух исторических серверов. `16 MATCH / 35 DIFFERENT / 2 EXPECTATION_MISMATCH`. Полный согласованный oracle, scope и дополнительные baseline cases остаются открытыми; target parity проверяется в G3 |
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
| M1.5 ручная матрица | PARTIAL | GitHub Actions исключены по решению владельца. Сохранены исторические Windows PASS; будущая сборка и проверки на `trust-test` по [BUILD.md](../BUILD.md), полная платформенная матрица ещё не получена |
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

## Runtime baseline, повтор импорта и «Тренды» 01.12.2026

- **M0.1.** `python -X utf8 -B scripts/migration/check_source_inventory.py` сверил 18 gitlinks по историческим деревьям. В обоих манифестах `aw-watcher-input` декларируется MPL-2.0. Состав notices и способ импорта истории требуют утверждения. [SOURCES.md](SOURCES.md), [ADR-001](../ADR-001.md).
- **M0.2.** На исторических Python `511c173` и Rocket `8a9ae4d` сохранено по 53 wire-ответа. Сравнение дало `16 MATCH / 35 DIFFERENT / 2 EXPECTATION_MISMATCH`. `insert-bulk` возвращает разные формы подтверждения при совпавшем числе событий. `invalid-limit` показывает, что Rocket игнорирует неразбираемый параметр. Источники и SHA-256 трасс приведены в [API.md](API.md#windows-runtime-evidence-01122026). Windows Job Object ограничивает процессы и ресурсы. Полная изоляция от файловой системы, реестра и внешней сети остаётся открытой.
- **M2/M7.** `aw-server-rust` `c625014` атомарно фиксирует решение о первом импорте и сохраняет абсолютный путь выбранного источника. Повтор Windows recovery перечитывает маркеры под SQLite write lock. Известный незавершённый импорт блокирует writer и при отключённой автоматической миграции. Для старого маркера без надёжного пути нужен явно проверенный источник. Tauri `2b01e5a` использует один writer и ожидает его готовности перед HTTP и сборщиками. [RECOVERY.md](../RECOVERY.md#повтор-прерванного-импорта-python).
- **M6.** `/trends` и `/trends/:host` сравнивают текущий диапазон с предыдущим равной длины. Есть периоды 7, 30 и 90 дней, выбор устройства и категории, дневная и недельная разбивка UTC. Встроенный Chromium подтвердил переход на `fixture-b`, сохранение выбора после reload, недельный рендер в светлой и тёмной темах, пустое состояние `fixture-empty` и Research для `fixture-host` с итогом 50 мин после AFK. Использован локальный сервер готового статического build с тестовым fallback для UI routes. Browser matrix, legacy/DST parity и оценка дизайна владельцем открыты.

### Проверки текущего среза

| Компонент | Команда и результат |
| --- | --- |
| Datastore Windows MSVC | `cargo test --locked --offline --jobs 1 -p aw-datastore -- --test-threads=1 --skip legacy_import::import::test_legacy_dbfile_path_is_pinned --skip legacy_import::import::test_legacy_import` → **126 PASS**, 2 отфильтрованы, exit 0. В предыдущем проходе `test_migration_v4_to_v5` один раз получил Windows sharing violation при удалении временной БД. Повтор того же набора завершился успешно. |
| Сервер и корневой workspace | `cargo check --locked --offline --jobs 1 -p aw-server --bin aw-server` с `AW_WEBUI_DIR` legacy Vue dist → exit 0. `cargo test --locked --offline --jobs 1 --workspace -- --test-threads=1` в корне → **38 PASS**, exit 0. |
| `aw-notify` | `cargo test --locked --offline --jobs 1 --workspace -- --test-threads=1` на `c625014` → **25 PASS**, включая doctest. |
| Tauri Windows MSVC | `cargo test --locked --offline --jobs 1 --lib --no-run` на `c625014`, запуск test EXE с `--test-threads=1 --skip autostart::windows --skip dirs::tests::test_default_paths_are_pinned --skip dirs::tests::test_get_dirs --skip dirs::tests::test_paths_exist` → **104 PASS**, 7 Windows registry/Known Folders tests отфильтрованы. `mt.exe` подтвердил встроенную зависимость Common Controls v6, sidecar отсутствовал. |
| `awatcher` Linux | `c787907` обновляет вызовы встроенного Rocket и использует `c625014`. `cargo metadata --locked --format-version 1 --filter-platform x86_64-unknown-linux-gnu --all-features` → exit 0. После единичного сбоя запуска синтетического watcher workflow повторён с `cargo test --locked --jobs 2 --all-features --workspace -- --test-threads=1` → **59 PASS**, exit 0. Форматирование и оба варианта Clippy прошли. Причина единичного сбоя запуска fixture не установлена. [Linux CI](https://github.com/MrVaylis/awatcher/actions/runs/46733563673). |
| SvelteKit | `bun --smol test --max-concurrency=1 --timeout 10000` → **28 PASS / 166 assertions**. `bun --smol run --bun check` → 0 ошибок и предупреждений. `bun --smol run --bun build` → exit 0. Scoped Prettier → exit 0. |
| Python harness | API offline и query harness → **32 PASS**. `python -X utf8 -B -m unittest discover -s scripts/tests/migration_sources -q` → **16 PASS**. Проверка исторических gitlinks → 18 из 18. |

G0–G9 остаются OPEN. Для G0 остаются полная изоляция эталона, согласование scope/denominator и решение по расхождениям контрактов. Для G2 остаются физическая идентичность источника, ID mapping, SQLite v1 display name, согласование метаданных и полный SQLCipher/WAL rehearsal. Target API, native collectors/lifecycle, полная UI E2E матрица, платформенная приёмка, подписанный дистрибутив и 72-часовой soak ещё требуются. Cutover и приёмка установленного кандидата зависят от готовности G8 и решения владельца. Текущий статус выпуска — **RELEASE_NO_GO**.

## G0 — контейнерный baseline и решения владельца 02.12.2026

- `2f4be512f58ed1668f87013c9510086fb7b62e10`: воспроизводимая подготовка исторических архивов, pinned dependency inputs, manifests, отдельные ограниченные Linux-контейнеры и manual CI workflow. Экспорт четырёх исторических gitlinks и локальные regression tests — **36 PASS**. GitHub dispatch дважды отклонён HTTP 422; удалённого CI evidence нет. [API.md](API.md#воспроизводимый-контейнерный-baseline-02122026).
- [DECISIONS.md](DECISIONS.md): девять предложений P01–P09, трассировка всех 37 исторических различий из 53 fixtures и дополнительные условия проверки. Идентификаторы сверены с fixture: 37 уникальных, 16 остальных сохраняются в denominator. Все решения требуют явного утверждения; target API и historical fixtures не изменены.
- **Изолированный runtime baseline текущих 53 cases — выполнен.** Ubuntu 24.04.5 disposable VM, Docker 29.1.3, отдельные ограниченные Linux-контейнеры. 53 wire-ответа на engine, оба exit 0, без OOM, очищены контейнеры, VM остановлена. SHA-256 архива и 11 файлов подтверждены на хосте; офлайн parity воспроизвела все строки: 16 MATCH / 35 DIFFERENT / 2 EXPECTATION_MISMATCH, состав 37 различий совпал с Windows. [Evidence, provenance и hashes](API.md#фактический-linux-runtime-capture). `gate_status=NOT_RUN` относится к gate, а не факту capture.

G0 остаётся OPEN до утверждения решений и полного baseline Q1–Q4, scope/denominator и обязательных критериев. Остальные условия G1–G9 сохраняются. **RELEASE_NO_GO**.

## Сверка актуальных source pins 03.12.2026

Root `aba360d5bf62d3bae32e67693c0f75fe35cbc08c` удалил GitHub Actions и обновил gitlinks. Результаты прежних срезов привязаны к их ревизиям; они не переаттестуют новые dependency pins.

| Компонент | Gitlink на aba360d | Проверка актуального pin |
|---|---|---|
| aw-server-rust | `a85426e` | Сборка/runtime NOT_RUN |
| aw-notify | `84bbb4b` | Сборка/runtime NOT_RUN |
| aw-tauri | `376c977` | Сборка/runtime NOT_RUN |
| awatcher | `dbddde8` | Сборка/runtime NOT_RUN |

Текущие потребители используют server pin `a85426e7b2b0d870e9634cb1465b0dd7b9c5872e`. Ручная проверка новых pins обязательна по [BUILD.md](../BUILD.md). Доступ к raw Linux evidence из стабильного хранилища в этом аудите не проверен. Предыдущий synthetic M2 slice требует повторной валидации после утверждения ADR-002/003/007 и P09; наличие реализации не является согласованием контракта, RPO/RTO или разрешением на cutover.

## Срез 07.12.2026: утверждённые решения и WebUI

Владелец утвердил P01–P08, параллельную разработку backend/WebUI, полный scope всех 209 UI cases, расширенный Query Explorer, Windows x64 first и последующий Linux; macOS исключена. Основной API `/api/v1`, полная обратная wire-совместимость `/api/0` не обязательна. Оптимизационный выбор desktop/standalone зафиксирован в [ARCHITECTURE](../ARCHITECTURE.md#a11-решения-по-scope-от-07122026). P09, бюджеты Q1/Q3, оставшийся denominator и ADR-002/003/007 открыты.

Предыдущий проверенный root tree `253e0efd6b35a1d6aecd60295d0486bd9023387e` соответствует commit `071f6db15b19bb72420b98fa125e4c7479f1551b`. Сохранённые журналы предыдущей ручной проверки на trust-test: 18/18 API tests, 35/35 unit tests (197 assertions), svelte-check 0/0, обе сборки и 28 HTTP routes smoke — PASS. Benchmark JS/HTML hashes перепроверены в предыдущем аудите. Ресурсные 501 отсчёт относятся к смешанной нагрузке Chromium, не к изолированному WebUI. Chromium Extension в предыдущем прогоне BLOCKED. Генерация fixtures 100k/1m/10m подтверждена отдельно; полная матрица Q3/G6 и 72h soak NOT_RUN.

Новый WebUI slice: `/query`, ввод DSL и диапазона UTC, explicit execute/cancel, ограниченный JSON preview, типизированный same-origin `/api/v1/info` → `/api/v1/query` client, проверка версии, synthetic mode и количества результатов. Отдельная fixture-навигация сохранена. Preflight synthetic mode является проверкой контракта, а не авторизацией. Реальный Axum ↔ browser E2E, native static serving, работа с пользовательским профилем и полный DSL/editor scope ещё не подтверждены.

Ручная проверка 07.12.2026 на trust-test, изолированный checkout: base `071f6db15b19bb72420b98fa125e4c7479f1551b`, проверенный candidate tree `70c5b7ee49c3b267f88fc0589079ecbc56aaca6a`, subtree `webui` `b2cf5f62ee768c1bda64ff06eebeec07ed345c64`. Bun 1.4.5, Node 22.23.5. `bun install --frozen-lockfile`, `bun run check` (0 errors / 0 warnings), `bun test tests/native-query.test.ts` (6/6), `bun test` (42/42, 213 assertions), `bun run build`, `bun run build:static`, `bun run test:production` (28 HTTP routes) — exit 0. Все 98 SHA-256 артефактов перепроверены. Evidence: `/tmp/aw-query-20261207-FHHod6/evidence`. Проверки native-query используют mock transport; smoke подтверждает HTTP-маршруты и сборку, не browser acceptance. Документация дополнена после проверки без изменения проверенного WebUI subtree. Rust workspace, submodules и browser E2E в этом прогоне NOT_RUN.

G0–G9 OPEN, `RELEASE_NO_GO`. Текущие статусы 55 задач — в [ROADMAP](../ROADMAP.md#4-актуальный-backlog-на-07122026). Следующая вертикаль — same-origin static delivery и синтетический Axum ↔ WebUI E2E; v1 ограничивает events сотней записей и требует явного контракта диапазонов до подключения activity views.

## Срез 07.12.2026 — встроенный WebUI и native Query Explorer

Feature `embedded-webui` включает статическую сборку SvelteKit в `aw-engine`.
Axum применяет общий с WebUI список маршрутов и действующие проверки Host и
Origin. Известные страницы и ресурсы доступны на одном loopback origin с
`/api/v1`. Кэширование проверено для HTML, version manifest, favicon и
хешированных JS/CSS. API-only сборка также проверена.

На `trust-test` использован отдельный checkout `0cb5a67dd802e715888289b0a0aa57bce4afadbc`
(tree `5e72bb0a2acd5b2fb05cb75431121c5813339bf1`) от `1fff0c7` и 18
рекурсивных закреплённых сабмодулей. WebUI собран из идентичного набора исходников
в `463a0787414849a42d2d034e619b36b767f79f73`. Rust 1.99.0, Bun 1.4.5,
Node 22.23.5, Chromium 158.0.8127.36, Playwright Core 1.61.1.
Evidence и SHA-256 артефактов — `/tmp/aw-native-20261207-qC2TYT/evidence`.

| Проверка | Результат |
|---|---|
| Workspace без UI feature, `cargo test --locked --offline --jobs 1 --workspace -- --test-threads=1` | 38 PASS |
| `cargo test --locked --offline --jobs 1 -p aw-engine --features embedded-webui -- --test-threads=1` | 16 PASS |
| `cargo build -p aw-engine --features embedded-webui` | PASS со статикой. Без статики ожидаемая ошибка сборки, exit 101 |
| Clippy `aw-engine --all-targets --features embedded-webui -- -D warnings`, rustfmt затронутых Rust-файлов | PASS |
| Frozen install, `bun run check`, `bun test`, standalone/static builds, `bun run test:production` | 0 ошибок/предупреждений, 43 PASS / 219 assertions, 28 HTTP routes, 98 хешей подтверждены |
| `node scripts/tests/migration_webui/native_smoke.mjs` | 37 HTTP маршрутов, GET/HEAD/304/404/405, Host/Origin и успешный browser E2E |
| Источники зависимостей и отсутствие GitHub Actions | PASS в корне и по применимым рекурсивным проверкам |

Первый browser E2E обнаружил ошибку привязки `fetch`. После исправления
Chromium открыл и перезагрузил `/query`, получил оба ожидаемых synthetic
events через `/api/v1/query` и отобразил JSON. Некорректный DSL вернул 422
и видимое сообщение об ошибке. Проверка прошла на headless Chromium с
реальным Axum из пустого временного каталога. Тестовые процессы завершены.

Windows x64, ресурсы, browser/WebView matrix, полные 209 UI cases, custom
pages и пользовательские профили в этом срезе не проверялись. Диапазон и
объём events v1 остаются следующим контрактом перед подключением экранов
активности. M3/M6 остаются PARTIAL, G0–G9 OPEN, `RELEASE_NO_GO`.

## Срез 09.12.2026 — диапазоны событий и native activity views

- `aw-server-rust` `368a9d783f4cd7fc3fb3600570a3e6faa8dc3edd`: строгое
  чтение событий с keyset-пагинацией, стабильный порядок при совпадении
  временных границ, ошибка при повреждённой записи.
- Root `26c1edf6ae93e3926148fdf4d8da65818475153a`: `/api/v1` принимает
  диапазон RFC 3339, `limit` 1–100, курсор и возвращает `next_cursor`;
  count принимает тот же диапазон. Ответ ограничен 512 KiB. Страницы
  читают текущее состояние, а не общий транзакционный snapshot.
- Embedded WebUI подключает Dashboard, Activity, Timeline, Buckets,
  Trends и Query Explorer к выбранному datastore. Ошибки не подменяются
  fixture-данными. Standalone/dev остаются демонстрационными режимами.
  WebUI ограничивает объём выборки и предлагает сузить диапазон.

Ручная проверка изменённых исходников на `trust-test` в отдельном
архивном checkout от `3f2816a` с 18 закреплёнными сабмодулями;
evidence: `/tmp/aw-priorities-20261209-V2sgyT3K/evidence`.
Rust 1.99.0, Bun 1.4.5, Node 22.23.5, Chromium 158.0.8127.36.

| Проверка | Результат |
|---|---|
| aw-datastore | 127 PASS, 1 ignored |
| Root workspace | 40 PASS |
| aw-engine с embedded-webui | 18 PASS, build и Clippy PASS |
| WebUI | 48 PASS / 235 assertions, svelte-check 0/0, standalone/static build PASS |
| Production smoke | 28 HTTP routes PASS |
| Native smoke synthetic/durable | по 37 HTTP routes; Chromium E2E PASS в обоих режимах |

Durable smoke использовал отдельный временный SQLite-профиль со 105
синтетическими событиями. Подтверждены две страницы API, отображение
Activity/Timeline и результаты Query Explorer. Первый запуск Chromium
был заблокирован отсутствием бинарника в Nix store; точный пакет
восстановлен из подписанного кэша Nix, повторный запуск успешен.
SHA-256 проверенного Linux debug binary:
`a1d5070ba194ff9cfcc5fd5c1ad2cba2cacf7973192ebc016deb3116513664c6`.

Пользовательские профили, Windows x64, полный набор 209 UI cases,
ресурсные бюджеты, native agent и дополнительные модули не проверялись
этим срезом. M3/M6 остаются PARTIAL, G0–G9 OPEN, `RELEASE_NO_GO`.

## Срез 09.12.2026 — локальный durable transport для Rust-потребителей

`aw-server-rust` `779dc1032703d83ac87000dcd8eabf929888ec29` добавляет
`aw_client_rust::native`: явный loopback-порт, запрет proxy и redirects,
ограниченные timeouts/body/ACK, неизменяемые request_id и payload,
проверку идентичности durable ACK и классификацию retryable errors.
Повтор требует того же профиля и объекта PreparedWrite; автоматическая
смена endpoint и запись без подтверждения отсутствуют.

На trust-test: 33 library tests PASS, один отдельный real-engine test
запущен явно и PASS, Clippy `--lib -- -D warnings` PASS. Интеграционный
тест поднимает изолированный engine с новым временным SQLite-профилем,
проверяет повтор создания bucket, повтор events/heartbeat и 409 при
конфликте request_id. Evidence: `/tmp/aw-priorities-20261209-V2sgyT3K/evidence`
(`client-v1-all.log`, `client-v1-real.log`, `client-v1-clippy.log`).

Это транспортная основа M3.3/M4, без persistent queue, supervisor,
автоматического сбора или интеграции notify/sync/desktop. M3/M4/M5/M7
остаются открыты; Windows acceptance не выполнялась.

## Срез 09.12.2026 — durable appearance setting

`aw-server-rust` `760942b4000b6eb69366c6f3cf9235558e7aa714`: отдельный
ledger для подтверждений настроек, запись/удаление и receipt в одной
SQLite-транзакции, проверка отпечатка и откат при ошибке. Публичный v1 API
ограничен типизированным `webui.appearance` (`system`, `light`, `dark`).
POST/DELETE требуют request_id и durable mode; GET читает значение либо
receipt. Повтор старой операции не перезаписывает более новую настройку.
Embedded WebUI позволяет явно сохранить, применить и удалить тему профиля,
не смешивая её с локальной настройкой браузера.

Повторная ручная проверка в том же изолированном checkout trust-test,
evidence: `/tmp/aw-priorities-20261209-V2sgyT3K/evidence/settings-*`.
Хеши всех восьми изменённых исходников совпали с проверенными на хосте.

| Проверка | Результат |
|---|---|
| aw-datastore | 127 PASS, 1 ignored |
| Root workspace | 42 PASS |
| aw-engine embedded-webui | 20 PASS, build PASS |
| aw-engine Clippy, оба режима | PASS |
| WebUI | 51 PASS / 242 assertions, svelte-check 0/0, standalone/static build PASS |
| Production smoke | 28 HTTP routes PASS |
| Native smoke synthetic/durable | по 37 HTTP routes; Chromium E2E PASS |

Проверены отказ некорректного запроса и неподдерживаемой мутации,
перезапуск с сохранённым receipt, конфликт request_id и транзакционный
откат при ошибке ledger. Durable Chromium smoke подтвердил 105 событий,
две страницы, отображение активности, Query Explorer, сохранение темы,
reload/readback и удаление. SHA-256 Linux debug binary:
`4f0841d805d754b7b3c5ae8b25c0737c8a03083830a655ebc9b5f9422eae1e96`.
Тестовые процессы завершены. Пользовательские профили не затрагивались.

Это первый типизированный контракт настройки, без полной settings/API
parity. Остальные настройки, native agent, notify/sync/desktop, Windows
acceptance и полный UI denominator остаются открытыми.
G0–G9 OPEN, `RELEASE_NO_GO`.

## Срез 09.12.2026 — профильный контракт и локальная очередь native agent

- `aw-server-rust` `47d5286ba72fb4923d34cc44fad6bc7ee24353e1`: отдельный
  опциональный бинарник `aw-agent` в существующем `aw-client-rust`, SQLite
  FIFO, ограничение 256 batches / 16 MiB payloads, неизменяемые request IDs,
  повторная доставка и удаление только после верифицированного durable ACK.
  CLI принимает только явно переданные JSON events, не запускает сборщики.
- Root `b1861e6b416e7cbb7bca1e62c992f874a835af75`: постоянный `profile_id`,
  отдельный `/api/v1/profile-bound/` контракт с обязательным заголовком,
  проверка профиля на engine и в клиенте WebUI при read/write/retry темы.
  Старые v1-маршруты сохранены; профильный ID не заменяет авторизацию.

Проверки на `trust-test` в отдельном архивном checkout от `4d2d1fc`
с закреплёнными исходниками сабмодулей и проверенными SHA-256 изменённых
файлов. Rust 1.99.0, Bun 1.4.5, Chromium 158.0.8127.36.
Evidence: `/tmp/aw-native-remaining-20261209-KhV8LOAm/evidence`.

| Проверка | Результат |
|---|---|
| Root workspace, Clippy, API build | 43 PASS, Clippy/build PASS |
| aw-engine embedded-webui | 21 PASS, build PASS |
| WebUI | 52 PASS / 246 assertions, svelte-check 0/0, static build PASS |
| Native Chromium smoke | synthetic и durable PASS, по 37 HTTP routes; 105 synthetic events в durable profile, сохранение/чтение/удаление темы |
| aw-client-rust с feature agent | 36 PASS, 1 отдельно запущенный real-engine E2E PASS |
| aw-agent binary | Linux debug build PASS |
| aw-client-rust Clippy | `--all-targets --no-deps -- -D warnings` PASS; полная проверка зависимостей остановилась на существующем `collapsible_if` в `aw-datastore/src/worker.rs` |

Real-engine E2E проверил сохранение pending batch при потере ACK,
недоступности engine, повторный запуск с тем же profile ID, доставку без
дублирования и отказ записи в другой профиль. Проверки проводились на
временных синтетических данных. Профильный ID копируется с БД, очередь
plaintext; политика backup/fork, SQLCipher и P09 открыты. В M4/M5 появился
CLI доставки, но сборщики, резидентный supervisor, системный tray,
Windows x64, полный API/UI parity и интеграция Notify/Sync/Desktop не
завершены. G0–G9 OPEN, `RELEASE_NO_GO`.

## Срез 09.12.2026 — native API/UI, Notify, Sync и Desktop

- `aw-server-rust` `76c0e3650c2b1615c3a572aeda17d68dc453550d`: типизированный
  opt-in `aw-notify.enabled`, проверка разрешённых значений на уровне
  datastore, ограниченное чтение native-клиентом с привязкой к профилю.
- `aw-server-rust` `a7fbd81aacf66e7fa21402ea7fc7dea55b9beedc`: явный
  `aw-sync native-copy` между двумя локальными durable engine с разными
  profile ID. Dry-run, до 31 дня / 256 событий / 8 MiB подготовленных
  payloads, отдельный bucket происхождения, стабильные request IDs,
  durable receipts и повтор без дублирования. Это append-only copy,
  без folder protocol, удаления, обновления событий и автоматического sync.
  Чтение страниц не образует транзакционный snapshot.
- Root `faf3c6e6d85a5e13facc1b7189405eaff558bd42`: profile-bound list,
  event count, event ID и Query DSL, `embedded_webui` в info,
  сохранение/чтение/удаление boolean setting, экран уведомлений и общий
  типизированный клиент настроек. Отсутствующее разрешение означает off.
  Desktop WebUI закрепляет все native API-запросы за явно выбранным ID.
- `aw-notify` `9a0acad504d518ff7cb0808d4dfc155107b40f88`: ручной
  `native-checkin` с обязательным портом, profile ID, bucket и диапазоном
  до 24 часов / 20 000 событий. Проверка opt-in до чтения и перед доставкой;
  вывод суммы длительностей, без legacy fallback и автоматического расписания.
- Root `c8fc66bd1e90290dd07287632db38b6930a57318`: новый сквозной smoke
  `scripts/tests/migration_api/native_consumers_smoke.py`, закрепление Notify.
- `aw-tauri` `f6f1408ffa27247610cabeb3e485ffe87c71ad19`, root
  `6d36216700e0c43f90b04cb69949b9866678c6b8`: отдельный desktop attach
  `--port ... --native-profile-id ...`, проверка durable engine и embedded UI
  до открытия окна, навигация ограничена исходным loopback origin. Не запускает
  legacy writer, tray, manager или autostart. Notify и Tauri закреплены на
  `aw-server-rust` `a7fbd81`.

Ручная проверка в изолированном архивном checkout на `trust-test` от
`13226a3` с проверенными SHA-256 исходников, включая финальную сверку 20
файлов исходников и lockfiles. Evidence:
`/tmp/aw-native-consumers-20261209-TzNdCntQ/evidence`.

| Проверка | Результат |
|---|---|
| Root workspace, Clippy | 44 PASS, Clippy PASS |
| aw-engine embedded-webui | 22 PASS, build PASS |
| aw-datastore library | 67 PASS, 1 ignored |
| aw-client-rust | 36 PASS, 1 отдельно запущенный real-engine E2E PASS, Clippy `--all-targets --no-deps` PASS |
| aw-sync | 97 PASS, Linux debug build PASS |
| aw-notify workspace | 25 PASS (2 + 22 + 1 doctest), Linux debug build PASS |
| WebUI | 54 PASS / 251 assertions, svelte-check 0/0, static build PASS |
| Native Chromium smoke | synthetic и durable PASS, по 37 HTTP routes; профильные настройки и desktop-bound transport PASS |
| Sync/Notify combined E2E | PASS: dry-run, 105 events, replay без дубликатов, отказ чужого профиля; opt-in/opt-out и 52,5 минуты синтетической активности |
| Tauri | Windows locked metadata PASS, серверная ревизия совпадает; Linux `cargo check --tests --locked` PASS, targeted native origin test 1 PASS (123 filtered out) |

Первоначальный отказ записи notification setting исправлен расширением
типизированного allowlist datastore. Sync собран после настройки системного
OpenSSL. Для Desktop отсутствующие dev-зависимости предоставлены изолированным
Nix shell, иконки сгенерированы штатным `npm run tauri icon`. Проверки не
использовали пользовательские профили. Первый запуск собранного Desktop
unit-test остановился на отсутствии `libgdk-3.so.0` в runtime search path;
после задания `LD_LIBRARY_PATH` из Nix-зависимостей целевой тест прошёл.
Chromium smoke проверяет браузерную
часть Desktop, но не является приёмкой нативного WebView.

Открыты полный набор 209 UI cases, остальные API/setting mutations, native
Notify scheduler/lease/telemetry, Sync v1/v2 folder protocol и дельты/удаления,
native desktop supervisor/tray/packaging, Windows x64 и GUI acceptance.
G0–G9 остаются OPEN, `RELEASE_NO_GO`.

## Повторная офлайн-валидация 10.12.2026

Исходный root HEAD `697040afa60a94bacd30eb43d876a2178ea38e9b`,
`master` и `origin/master` совпали по `git ls-remote`. Рабочие деревья
корня и рекурсивных сабмодулей были чистыми. Python 3.12.10, Windows.
Личные профили не использовались.

| Проверка | Результат |
|---|---|
| `python -X utf8 -B scripts/migration/check_source_inventory.py` | PASS, 18 исторических gitlinks |
| `python -X utf8 -B scripts/migration/check_dependency_sources.py --scope workspace` | PASS, 0 findings, обязательные manifests/lock присутствуют |
| `python -X utf8 -B scripts/migration/check_dependency_sources.py --scope legacy --report-only` | 0 findings, 9 Git dependency rows, 4 Git lock groups; это проверка pins, не полный security audit |
| `python -X utf8 -B scripts/migration/generate_contract_types.py --check` | PASS |
| `python -X utf8 -B -m unittest discover -s scripts/tests/migration_sources -v` | 22 PASS, включая 5 новых тестов inventory; отсутствуют GitHub Actions workflows |
| `python -X utf8 -B -m pytest -p no:cacheprovider -q --tb=short scripts/tests/migration_api/test_offline.py scripts/tests/migration_api/test_container_baseline.py scripts/tests/query_parity/test_harness.py::test_record_report_ignores_skipped_calls` | 36 PASS |
| `python -X utf8 -B -m pytest -p no:cacheprovider -q --tb=short scripts/tests/migration_baseline scripts/tests/migration_fixtures` | 19 PASS, 2 skipped |
| `python -X utf8 -B scripts/migration/check_ui_case_inventory.py` | 209 из 209 уникальных пар, 24 объявленных fixtures, inventory PASS, E2E NOT_RUN |

Для pytest установлен `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`. SHA-256 матрицы
UI: `f11429e301465e6082690c9200b52be7ec6b733470f57feec3faf53d744136df`.
Добавлена автоматическая проверка пропущенных, повторяющихся и несогласованных
case/requirement IDs, ссылок на fixtures и полноты строк. Это часть M0.3/G6,
а не подтверждение выполнения сценариев. Новые runtime-компоненты в этом
срезе не изменялись.

Ручная проверка `ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=15 trust-test`
завершилась exit 1 (`No ED25519 host key is known for trust-test`,
`Host key verification failed`). Выделенный `known_hosts_trust_test`
отсутствует; доверенный fingerprint в проверенных runbooks не найден.
Сборка, компиляция и запуск актуального кандидата на trust-test BLOCKED.
Chromium extension доступен, но browser E2E NOT_RUN: локальные `webui/build`
и `target/debug/aw-engine.exe` датированы 01.12.2026, соответствие текущему
SHA не подтверждено. Они не использовались как candidate artifacts.

| Gate | Статус | Оставшееся обязательное evidence |
|---|---|---|
| G0 | OPEN | P09, утверждённые бюджеты/denominator, полный Q1–Q4 baseline и oracle |
| G1 | OPEN | ADR-002, полный dependency/license/security audit и платформенная матрица |
| G2 | OPEN | ADR-003, fault injection всех обязательных мутаций, WAL/backup/restore, single-writer и concurrency на целевом профиле |
| G3 | OPEN | P01–P08 полный v1 HTTP/Query DSL oracle, ошибки/лимиты/повторы, security matrix |
| G4 | OPEN | Native AFK/window/input aggregate, opt-in, OS sleep/session и delivery acceptance на синтетических данных |
| G5 | OPEN | Supervisor, tray, single-instance, shutdown/autostart и process/CPU/RAM измерения |
| G6 | OPEN | Исполнение и трассировка всех 209 UI cases, реальные Chromium screenshots/traces, accessibility, timezone и ресурсы |
| G7 | OPEN | Notify scheduler/lease, Sync protocol/delta/delete, Desktop/WebView и optional feature/Research acceptance |
| G8 | OPEN | Подписанный native-only Windows x64 package, hash/SBOM, clean install/uninstall/restore, security, 72h soak и independent review |
| G9 | OPEN | Фактическая установка того же artifact hash, recovery preparedness и явная owner acceptance |

Обязательные runtime-проверки остаются NOT_RUN/BLOCKED. Итог `RELEASE_NO_GO`.
Для продолжения необходим проверенный SSH host key, после чего применяется
ручная последовательность [BUILD.md](../BUILD.md). До live-приёмки обязательны
точный кандидат G8 и согласованная матрица; 72h soak нельзя заменить коротким smoke.

## Повторная Windows x64 проверка G4/G5 12.12.2026

Проверяемая ревизия root `4a24a089bb332d2ef8a449c8e37a580fc6aea038`,
`aw-server-rust` `ffab82a9ed58ce06229bdb588e0eaa79b01f1c28`.
Сборки вручную на `trust-test`, Rust 1.99.0, Windows GNU x64, 2 CPU,
8 GiB, 1 Cargo job, без изменения manifest/lock для standalone release.
Артефакты проверены по SHA-256 при переносе на Windows. Standard 0.1.0
с embedded WebUI собран с exit 0. Source snapshot SHA-256
`0909cf020850ed21a08df4414389ba57d0655476278b639aca49917d17d7cf10`.

| Проверка | Результат и граница доказательства |
|---|---|
| Standalone `cargo test --locked --release -p aw-client-rust --features agent --no-run` | PASS, exit 0; legacy cdylib присутствует; debug-ошибка MinGW не воспроизвелась в release; остальные integration executables этим не считаются исполненными |
| Windows library tests | 69 PASS, 2 ignored; оба ignored запущены отдельно, итог 71 PASS |
| Native durable round-trip | PASS: сохранность, ACK/replay и идентичность профиля в synthetic fixture |
| Managed Engine lifecycle | PASS: отмена, конфликт порта, остановка, смена профиля и два ограниченных restart; наблюдение readiness 412 мс не является Q1 benchmark |
| Native Agent CLI smoke | 21 PASS, включая отказ при недопустимой конфигурации, сверку manifest, embedded WebUI, разные identity и graceful shutdown двух синтетических Engine; интерактивный Agent не запущен |
| Migration source tests | 72 PASS (69 предыдущих и три новые проверки preflight CLI smoke); офлайн, runtime acceptance не подтверждают |

SHA-256 проверенных исполняемых файлов:

- `aw-agent.exe`: `403bda66db51527876fb2a8af15ce9ff74a4241708b8bad735537754f0634bf2`.
- `aw-engine.exe`: `939f23ec8eecf6207455626dc50b24ca45794e63d26187b71f05e0a342a84bef`.
- `aw_client_rust-cab0ebcc93343147.exe`: `b7c8ac682190c314b0f7d2077dea39998cded723061ec47c1fc7ea9df6c558e5`.
- `native-build-evidence.json`: `b685d8b600578e5f45e9a8cd198c46b85f51eb9eb0d456b6454e49c28287a7b1`.

Локальный пакет evidence `20261212-4a24a08-g4g5-native-cli` содержит исходные
журналы сборок, native manifest, `cli-smoke-final/result.json`,
`standalone-tests/result.json`, inventory и stdout/stderr. Не коммитить
исполняемые файлы, локальные профили или персональные пути в Git. Команды
воспроизведения приведены в [BUILD.md](../BUILD.md#целевые-windows-x64-испытания-g4g5).

| Остаток | Статус |
|---|---|
| G4: полный golden replay AFK/window/aggregate, permission denied, добровольный platform smoke, lock/sleep/resume и OS session transitions | PARTIAL; фактическая интерактивная проверка NOT_RUN |
| G5: фактический Agent + Engine runtime, tray, autostart, W-config/W-module, CLI lifecycle и остановка из tray | PARTIAL; тестовый supervisor и CLI-проверка не подтверждают полный runtime |
| G4/G5: Q1/Q3, wakeups, измерения latency/CPU/RAM на согласованных workloads | NOT_RUN |
| Изолированный Windows login/desktop для platform smoke | NOT_RUN; доступность отдельной среды не подтверждена |

G4 и G5 сохраняют PARTIAL. Чекбоксы полного acceptance M4/M5 и обязательные
строки общей verification matrix остаются открытыми до получения полного
evidence. Итог для выпуска `RELEASE_NO_GO`. Реальные профили, сбор,
автозапуск, глобальные lock/ACL и действующая пользовательская сессия
не изменялись. Новая проверка относится к указанной ревизии бинарников,
а не к последующим коммитам harness или документации.
