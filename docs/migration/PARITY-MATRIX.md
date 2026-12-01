# Migration Parity Matrix — ActivityWatch

Срез исходников: 01.12.2026, `master`, родительская исходная ревизия `741033a`. Матрица применяет Stage 0–2 и differential verification из [migrate-to-rust](https://github.com/google/skills/tree/main/skills/developers/migrate-to-rust) к уже начатой миграции. Существующие Rust crates и проверочные harness используются повторно. PGO и оптимизации относятся к M8, когда появится функционально эквивалентный кандидат.

## 1. Как читать матрицу

`LEGACY` — возможность имеется в сохранённой реализации; `PARTIAL` — есть часть целевой реализации или тестируемый контракт; `GAP` — целевой компонент/поведение отсутствует либо ещё не интегрирован; `KEEP` — существующий компонент остаётся в поставке до подтверждения решения; `NOT_RUN` — отсутствует результат требуемой проверки. `PASS` относится только к явно названной проверке. Статус паритета присваивается конкретной функции после сравнения с эталоном и проверки обязательных граничных сценариев.

Полнота декомпозиции обеспечивается связанными реестрами: 24 пары HTTP method/path и 53 characterization cases в [API.md](baseline/API.md), 209 UI requirement/case IDs в [UI.md](baseline/UI.md), 18 классов полного профиля P01–P18 в [PROFILE.md](baseline/PROFILE.md), платформенные и упаковочные контракты в [COMPATIBILITY.md](COMPATIBILITY.md). Эти реестры являются детализацией строк ниже; их количество не является процентом завершения миграции. Общий denominator подлежит утверждению согласно G0. Каждое обязательное действие из них должно получить отдельный результат или согласованное решение о scope.

## 2. Покрытие репозиториев

| ID | Исходный компонент | Цель и решение | Текущее состояние и следующий gate |
| --- | --- | --- | --- |
| R01 | `aw-core` (Python) | `aw-models`, `aw-datastore`, `aw-query`, `aw-transform`, `aw-config`, `aw-contracts` | PARTIAL: модели и схемы переиспользуются; storage/query parity, полный профиль и все старые схемы впереди. M1–M3. |
| R02 | `aw-server` (Python/Flask) | LEGACY reference для HTTP, storage и query | KEEP как эталон; весь `/api/0` и семантика ответов требуют golden capture и replay. M0/M3. |
| R03 | `aw-server-rust` (Rust/Rocket) | переиспользовать семь crates; `apps/aw-engine` (Axum) как целевой сервер | PARTIAL: существующий datastore и query подключены к read-only `/api/v1`; writes, миграция, `/api/0`, sync и platform parity открыты. M2/M3/M7. |
| R04 | `aw-client` (Python) | `aw-client-rust` и будущий `aw-cli` | PARTIAL: Rust-клиент существует в исходном серверном workspace; доставка, recovery очередей, CLI и поведение сторонних клиентов не приняты. M3/M5. |
| R05 | `aw-watcher-afk` (Python) | переиспользовать Linux idle из `awatcher`, реализовать проверенные адаптеры Windows/macOS | GAP для native-only Windows/macOS; Linux — LEGACY Rust. M4. |
| R06 | `aw-watcher-window` (Python) | Linux `awatcher`; платформенные адаптеры `aw-collectors/window` | GAP для native-only Windows/macOS; Linux capability matrix не принята. M4. |
| R07 | `aw-watcher-input` (Python) | опциональный агрегированный collector с информированным opt-in | GAP: контракт агрегированных событий, приватность и лицензия требуют проверки. M0/M4. |
| R08 | `aw-qt` (Python/Qt) | native `aw-agent`, tray и Tauri для UI | GAP: lifecycle, custom modules, autostart, профили, пауза, диагностика и packaging. M5/M7/M8. |
| R09 | `awatcher` (Rust) | KEEP и переиспользовать X11/Wayland/desktop adapters | LEGACY Rust: источник `watchers/src`; Linux runtime и совместимость профилей не приняты. M4. |
| R10 | `aw-notify` (`aw-notify-rs`, Rust) | KEEP и подключить единый config/lifecycle | LEGACY Rust: имеются config и lease, target-интеграция и recovery не приняты. M7. |
| R11 | `aw-tauri` (Rust/Web) | KEEP как desktop shell; интегрировать общий UI и engine | LEGACY Rust: текущий менеджер и shell; single engine, новый UI, resource inventory и updater требуют M7/M8. |
| R12 | `aw-webui` (Vue/TypeScript) | KEEP legacy UI как эталон и действующую оболочку; `webui/` — кандидат SvelteKit по принятому A1 | PARTIAL: route map, shell, typed API и fixture transport; 209 UI cases ещё требуют сравнения. M6. |
| R13 | `media` | KEEP общие assets и лицензии | Инвентарь трёх вложенных Web UI и Qt фиксируется в SOURCES; единая поставка и notices M8. |
| R14 | `activitywatch` | корневой Cargo workspace, управление gitlinks, packaging и миграция | PARTIAL: aw-config/contracts/engine, CI scaffold; целевой native-only дистрибутив и cutover остаются M8/M9. |

## 3. Сервер, данные и совместимость (M0–M3)

| ID | Legacy / исходный контракт | Целевой компонент | Статус | Обязательное доказательство паритета |
| --- | --- | --- | --- | --- |
| D01 | Bucket metadata и Event: id, hostname/client/type, UTC timestamp, duration, произвольный JSON | `aw-models`, `aw-contracts` | PARTIAL | Golden сериализация обеих версий, null/optional, Unicode, неизвестные поля, ID mapping; 5 текущих contract tests — только часть проверки. |
| D02 | Python Peewee `peewee-sqlite*.v2.db`, optional SQLite `sqlite*.v1.db`, Rust SQLite и sidecars | `aw-datastore`, `aw-engine` | PARTIAL | Синтетические fixtures 100k/1m/10m, schema/index census, `quick_check` и semantic reconciliation до и после миграции; прямое чтение Rust DB проверено отдельно. |
| D03 | Rust DB read-only; существующие события и настройки | `aw-engine::open_read_only_datastore` | PARTIAL | Текущие тесты подтверждают чтение без создания отсутствующей DB и без записи; сравнить весь профиль, hashes и настройки; read-only не доказывает write parity. |
| D04 | JSON import/export, CSV, legacy DB import, multipart | `aw-api`/`aw-datastore`, CLI/UI | GAP | Полный round-trip обеих схем, chunking/large import, ID mapping, повторный импорт, interruption/resume, malformed/conflict, atomicity/rollback, semantic hash; экспорт со всеми обязательными полями. |
| D05 | SQLite WAL, migration journal, locks, backup/restore, disk full | единый writer `aw-engine` | GAP | Проверить WAL/SHM, concurrent writer rejection с hardlink/alias, crash/failure injection, permission denied, отсутствие диска, checksum и recoverability после каждой фазы. |
| D06 | SQLCipher и feature-dependent encryption | `aw-datastore` + защищённая конфигурация | GAP | Корректный/ошибочный/отсутствующий synthetic key, upgrade/backup/restore, запрет fallback plaintext; отдельно Windows/Linux/macOS feature matrix. |
| D07 | GET info, buckets, bucket, events, count, event by ID | `apps/aw-engine/src/lib.rs` | PARTIAL | В `/api/v1` есть read-only handlers и тесты; для `/api/0` сравнить wire shape, status, Content-Type, missing IDs, limit/filter/order, ошибки. |
| D08 | Bucket create/update/delete, event insert/delete/batch delete | `aw-api` → durable datastore | GAP | Все соответствующие cases из API.md, acknowledgement после commit, retry/duplicate, concurrency, force/confirmation semantics, отсутствие side effects при ошибке. |
| D09 | Heartbeat и pulsetime, merge/insert | `aw-client-rust` → `aw-engine` writer | GAP | Равные, перекрывающиеся и раздельные интервалы; граница pulsetime ± epsilon, negative/zero duration, out-of-order, duplicate/retry, restart, потеря соединения; persisted readback. |
| D10 | Query DSL и transformations: filter, aggregation, merge, split, category, caches | `aw-query`, `aw-transform`, `/api/v1/query` | PARTIAL | Текущий синтетический query test; полный `scripts/tests/query_parity/` по обеим реализациям и target, classification known failures, equality of ordered/canonical results, limits и invalidation. |
| D11 | Timestamp precision, timeperiods, range filter, event sorting | общие модели/query | PARTIAL | UTC conversion, offsets, DST gap/fold, midnight, adjacent `[start,end)` boundaries, overlapping intervals, zero/negative duration, millisecond truncation и floats; expected semantics из baseline, отдельно precision loss. |
| D12 | HTTP settings CRUD: missing/null/unknown keys, log endpoint, custom static pages | `aw-api`, `aw-config`, UI | GAP | Все 24 пары API плюс implicit routes, setting persistence/canonical JSON, custom mount resolution, exact error contract. |
| D13 | Host/CORS/origin/API key, request limits | `aw-engine` policy | PARTIAL | Loopback Host/origin, body/concurrency/response limits покрыты unit tests; старые clients, token, static boundaries, malformed/oversize requests и все mutating routes отдельно. |
| D14 | CLI/config: profile/testing, host/port, dbpath, webpath, device ID, custom arguments | `aw-config`, `aw-engine`, `aw-cli` | PARTIAL | Таблица precedence, compatible flags/help/version, isolated test profile, device identity, no-empty fallback; target CLI ещё отсутствует. |
| D15 | Full profile migration, including writes after cutover and reverse recovery | migration coordinator | GAP | Все P01–P18, inventory/checksums, stopped producers, crash/retry, restore and rollback/approved fail-forward with measured RPO/RTO. |

## 4. Единая конфигурация и профиль (M1/M2/M5/M7)

| ID | Контракт | Реализация сейчас | Обязательная проверка |
| --- | --- | --- | --- |
| P01 | `paths.toml`, `AW_PATHS_FILE`, absolute roots `root/data/logs/config/cache`, documented env/CLI/module overrides | PARTIAL: `crates/aw-config/src/{paths,config,database}.rs` и engine adapter | Сохранить precedence [STORAGE.md](../../STORAGE.md), отсутствие/невалидность файла, отдельные диски, явный testing/named profile; 17 resolver + 4 adapter tests. |
| P02 | Local/Roaming, legacy layouts, explicit DB path, multiple histories | PARTIAL: discovery и физическая identity, explicit `AW_ENGINE_DB_PATH` | Обе legacy схемы, aliases/reparse/sidecars, missing volume, explicit consent; не создавать новую пустую БД при неоднозначной истории. |
| P03 | Interprocess owner и state lock, stale process identity | GAP: локальная registry/claim реализована, системная writer coordination не принята | Два независимых процесса, два профиля/alias на одной БД, stale lock/PID, отказ второй записи и восстановление после crash. |
| P04 | Settings/categories/views/theme/locale, device identity, privacy, custom pages | GAP target | P04–P08/P15–P18 в PROFILE.md: canonical state, browser-origin fallback, unknown keys, same identity, запрет сбора до восстановления настроек приватности. |
| P05 | Pending queues Python persistqueue/Rust JSONL+offset, sync/notify state | GAP target | P11–P14, reconcile in-flight и durable ACK; queue order, cursor/peer/lease/receipt, recovery, named/test profile isolation. |
| P06 | Все потребители paths: server, client, Qt/Tauri, AFK/window/input, awatcher, notify, sync | PARTIAL: старые forks имеют собственные resolver; target engine использует aw-config | Один общий контракт на уровне каждого реально запускаемого процесса, log/cache roots, feature-disabled paths, per-module config, конфликт и ACL; никакого незаметного fallback. |

## 5. Сборщики, доставка и lifecycle (M3–M5)

Проверки выполняются только на синтетических событиях либо в явно включённом тестовом профиле владельца. Сборщики сохраняют пользовательский контроль pause/stop, ограничения разрешений ОС и политику приватности. Ввод — только агрегированные показатели, без текста, буфера обмена или скрытого сбора.

| ID | Возможность | Источник → цель | Статус / критерий |
| --- | --- | --- | --- |
| W01 | AFK `afkstatus`, `afk`/`not-afk`, threshold, polling, initial/transition events | `aw-watcher-afk/aw_watcher_afk/afk.py` → `awatcher/watchers/src/watchers/idle.rs`, `report_client.rs` и OS adapters | Linux reference есть; Windows/macOS GAP. Проверить threshold−1/at/+1, rapid transitions, correct bucket IDs, monotonic interval/heartbeat, duplicate-free persistence. |
| W02 | Lock/unlock, sleep/suspend/resume, session switch | Python platform modules, Linux idle watchers → native lifecycle | GAP. Synthetic fake-clock traces и отдельный OS test: событие до сна, отсутствие искусственного активного времени во сне, корректная граница после resume, изменение wall clock/timezone; никаких реальных suspend/reboot без отдельного согласования. |
| W03 | Restart/boot/crash, late heartbeat, graceful stop | Python AFK/window/client и Qt → agent/client/engine | GAP. Final event boundary, no phantom duration/duplicate, durable queue replay, process restart/OS boot, state convergence, controlled shutdown and actual readback. |
| W04 | Window/app events, active window changes, unknown/permission denied | `aw-watcher-window/aw_watcher_window/` → `awatcher/watchers/src/watchers/` и OS adapters | Linux reference, Windows/macOS GAP. Golden event schema, focus change, missing title, excluded/redacted fields, multiple monitors, session changes; preserve explicit privacy settings. |
| W05 | Native Linux: X11, Wayland/compositor-dependent capabilities | `awatcher` | KEEP. Build/test на Linux, затем compositor matrix и graceful unsupported/denied; Windows metadata не считается Linux runtime proof. |
| W06 | Input aggregate bucket/events и opt-in controls | `aw-watcher-input` → optional collector | GAP. Inventory schema/license, interval counts/units, privacy/permission boundary, disabled produces no data, no raw input. |
| W07 | HTTP client, bucket discovery/creation, event operations, heartbeat, query | `aw-client` → `aw-client-rust` | PARTIAL: Rust client exists. Golden request/response, old/external client interoperability, transient 4xx/5xx/network, bounded retry/backoff, reconnect and explicit profile endpoint. |
| W08 | Durable queue and ACK semantics, offline recovery | Python queue → Rust JSONL/offset or approved equivalent | GAP target. FIFO, retry, crash at write/ACK/offset, dedup and ambiguity classification; compare semantic pending state, never silently drop. |
| W09 | Launcher/tray, open UI, status/logs, custom modules, start/stop/restart/pause | `aw-qt/aw_qt/manager.py`, `aw-tauri/src-tauri/src/manager.rs` → `aw-agent`/Tauri | GAP target. Owned process tree only, single engine/profile, disabled modules, autostart consent, crash/recovery and custom args. |
| W10 | OS permissions, profile/testing, packaged binary discovery | legacy Qt/Tauri/collectors → agent/packaging | GAP target. Windows/Linux/macOS matrix, permission refused/revoked, path space/Unicode, no hidden collection, no duplicate instance. |

## 6. Web UI, desktop, sync и уведомления (M6–M7)

| ID | Область | Текущий target | Критерий |
| --- | --- | --- | --- |
| U01 | Routes, redirects/deep links, shell, dates/devices/theme/locale | PARTIAL: `webui/src/lib/navigation/legacy-routes.ts`, app shell | Все route records и UI IDs из UI.md, back/forward/reload, wildcard, keyboard, error/offline, persisted preference. |
| U02 | Typed API, request/cache state, dashboard/activity/trends/timeline | PARTIAL: fixture and HTTP transport, request state; функциональные экраны требуют реализации | Differential totals/units, DST/intervals, filters, stale responses, large fixture, viewport accessibility. |
| U03 | Buckets/events, categories/category builder, settings/privacy | GAP target | CRUD, validation, hierarchy/priority, exclusions, persisted settings, confirmation и recovery after API failure. |
| U04 | Reports, query editor, timespiral, search/graph, work-report/billing, stopwatch | GAP target | Все обязательные actions и feature flags из UI.md, golden aggregations, timer continuity, loading/empty/error cases. |
| U05 | Import/export, CSV, progress/cancel/retry, custom pages, developer/support views | GAP target | Full semantic round-trip, confirmation, data privacy, exact routes, static asset/404 behavior. |
| U06 | Existing Vue UI on legacy server and Tauri | KEEP | Vue unit/build + end-to-end baseline; pinned webui `90e1dc6`; transition only after required M6 cases. |
| U07 | Tauri WebView/tray, single instance, autostart, permissions, updater | KEEP existing shell; GAP target integration | Build and test on OS; verify app launch with matching embedded UI and engine, window close, restart, update provenance, no duplicated processes, permissions and safe export. |
| U08 | Sync v1/v2, peer/device identity, staging, manifests, cursors, reports | KEEP existing `aw-sync`; PARTIAL integration | Offline/reconnect, conflict, interrupted generation, durable receipt, opt-in and disabled zero side effects; no remote writes in synthetic tests. |
| U09 | Notifications, threshold/re-arm, schedule, lease/receipt, opt-in | KEEP `aw-notify-rs`; PARTIAL integration | Unit tests plus enabled/disabled, restart duplicate prevention, logical day rollover, profile isolation, permission and privacy checks. |
| U10 | OS/Browser-specific UI, accessibility, packaging and updater manifests | GAP target | Chromium/Firefox/WebKit, Windows WebView2/Linux GTK/macOS WKWebView, supported OS/arch, version/cache and signed release artifact. |

## 7. A/B verification и release gates

1. Baseline: фиксировать точные исходные SHA, executable/artifact hash, source-tree digest, версию ОС/toolchain, fixture hash и scope; использовать только disposable test profile. `scripts/tests/migration_api/cases.json` и `query_parity` — canonical inputs.
2. Characterization: выполнить Python и Rocket runtime capture с независимым build manifest и проверкой isolation; хранить traces вне Git. Offline harness проверяет wire/provenance, но не закрывает G0.
3. Target: для каждого обязательного case сравнить Axum/Rust результат с golden; отдельные status/body, JSON canonicalization, timestamps/epsilon, event identity, durable readback и negative side-effect assertions. Divergence классифицируется как legacy discrepancy, target regression или утверждённое изменение контракта; незадокументированное расхождение блокирует gate.
4. Stateful parity: проверять D02–D06, D09/D11/D15, P01–P06 и W01–W03 до cutover. Условие — все обязательные сценарии PASS, включая restore после новых записей, отсутствие потери или дублирования событий и сохранение приватности.
5. Delivery: G0–G9 по [ROADMAP.md](ROADMAP.md) и [QUALITY-GATES.md](QUALITY-GATES.md); полный platform, UI, native-only packaging, signed artifact, performance/RSS/coverage и owner acceptance. Непроверенные платформы, реальные reboot/sleep, encrypted migrations и release acceptance остаются NOT_RUN до собственного evidence.

## 8. Локальная верификация 01.12.2026 (Windows)

| Scope | Команда / проверка | Результат |
| --- | --- | --- |
| Root Rust workspace | `cargo build --workspace --locked -j 2`; `cargo test --workspace --locked -j 2 -- --test-threads=2` | PASS, 36 тестов: 17 resolver, 5 contracts, 14 engine |
| Rust quality | `cargo fmt --all -- --check`; `cargo clippy --workspace --all-targets --locked -j 1 -- -D warnings` | PASS |
| Schema / TypeScript | `cargo run -p aw-contracts --locked --bin export-contracts -- --check crates/aw-contracts/schema.json`; `python -X utf8 -B scripts/migration/generate_contract_types.py --check` | PASS |
| Migration offline | `scripts/tests/migration_api/test_offline.py`, `migration_fixtures/test_generate.py`, `migration_baseline/test_sample_windows.py`, `query_parity/test_harness.py::test_record_report_ignores_skipped_calls` | 42 passed; synthetic fixtures, no real profile |
| Packaging / version | `test_assert_windows_pe_arch.py`, `test_generate_latest_json.py`, `test_windows_version_info.py`, `test_tauri_bundle_version.py`, `test_check_tauri_server.py` в `scripts/tests` | 59 passed; `check_tauri_server.py 0.14.0` PASS |
| Migration source policy | `python -X utf8 -B scripts/migration/check_dependency_sources.py --scope workspace`; `python -X utf8 -B -m unittest discover -s scripts/tests/migration_sources -q` | 0 findings; 16 tests PASS |
| Target SvelteKit | `bun run check`; `bun test`; `bun run build` из `webui` | 0 ошибок/предупреждений диагностики; 17 passed; static production build PASS |
| aw-notify | `cargo test --workspace --locked -j 2 -- --test-threads=2`; `cargo build --locked -j 1` | 24 unit + 1 doctest PASS; build PASS |
| awatcher | `cargo metadata --locked --no-deps --format-version 1`; `cargo tree --locked --target x86_64-unknown-linux-gnu -p awatcher --features bundle --depth 1` | PASS dependency graph; Linux build/runtime NOT_RUN |
| Legacy Vue (`90e1dc6`) | `npm --ignore-scripts run build`; `npm --ignore-scripts test -- --runInBand --coverage=false` в `aw-tauri/aw-webui` после подготовки зависимостей ниже | PASS production build; 168 suites PASS, 1 skipped; 2550 tests PASS, 66 skipped; 4 snapshots PASS |
| Tauri native | `cargo metadata --locked --no-deps --format-version 1`; `cargo build --locked -j 2` в `aw-tauri/src-tauri` с `AW_WEBUI_DIR` = абсолютный путь к `../aw-webui/dist` | PASS dev-сборка с фактическим legacy Vue dist, `target/debug/aw-tauri.exe` 68 323 328 bytes; 4 предупреждения dead_code; installer/release/runtime launch NOT_RUN |
| Tauri tests | `cargo test --locked -j 2 -- --test-threads=2` (первый прогон с временным пустым asset dir) → запуск сгенерированного test harness с Common Controls v6 sidecar и отдельным named profile | 105 PASS, 0 failed, 5 filtered out; обычный `cargo test` до подготовки sidecar завершился ошибкой Windows loader; полная CI-приёмка NOT_RUN |

Python-проверки выполнены во временном venv с `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `AW_FIXTURES_100K=1`, `pefile==2023.2.7`, `pyinstaller==6.11.0`, `psutil==6.0.0` и Git Bash в PATH. Первые прогоны выявили недостающие зависимости среды, итоговые результаты приведены после повторной проверки. Venv использует `--system-site-packages` и предназначен для локальных тестов, без допуска как изолированный golden runtime.

Legacy Vue на Node 26.1.0 / npm 12: обычный `npm ci` завершился `EALLOWSCRIPTS` в подготовке Git dependency; `npm ci --ignore-scripts --prefer-offline --no-audit --no-fund --loglevel=error` установил 1824 пакета. Без postinstall `vue-demi` 0.14.10 оставил Vue 3 adapter, что вызвало отсутствующий `hasInjectionContext` при Vue 2.7.16 / Pinia 2.3.1. Штатный `npm rebuild vue-demi` не изменил адаптер. Для локальной проверки выбраны уже поставляемые в том же пакете `lib/v2.7/index.cjs`, `index.mjs`, `index.d.ts` и скопированы в `lib/` двух locked installations (`node_modules/pinia/node_modules/vue-demi`, `node_modules/@pinia/testing/node_modules/vue-demi`); проверены версии и совпадение SHA-256 исходных и целевых файлов. Изменены только generated dependencies, без запуска install scripts вручную, изменения глобальной npm policy, lockfile или legacy source SHA. Это локальная подготовка окружения; стандартная CI-сборка с исходной npm policy требует отдельного подтверждения. Vue build сохранил warnings deprecated Sass/Babel и размера bundles, Jest skips не засчитываются как PASS.

Tauri: первоначальная dev-сборка с пустым временным asset dir подтвердила компиляцию. Затем `cargo build --locked -j 2` с фактическим Vue dist завершилась с exit 0. Unit-test executable на Windows 10 19045 первоначально завершался `0xc0000139 STATUS_ENTRYPOINT_NOT_FOUND`: PE imports содержат `comctl32.dll!TaskDialogIndirect`, отсутствующий в System32 Common Controls v5, а тестовый EXE не содержит RT_MANIFEST; в основном EXE имеется dependency на Common Controls v6, доступную в WinSxS. Для локального запуска рядом с test harness создан `<test-executable>.exe.manifest` с assemblyIdentity `type="win32" name="Microsoft.Windows.Common-Controls" version="6.0.0.0" processorArchitecture="*" publicKeyToken="6595b64144ccf1df" language="*"`. `--list` перечислил 110 тестов. При запуске того же harness с уникальным `AW_PROFILE=parity-<random>` и `--test-threads=2 --skip autostart::windows_tests:: --skip dirs::tests::test_default_paths_are_pinned` получено 105 PASS; исключены четыре registry integration fixtures и один тест, создающий default log directory. Sidecar — локальный generated build artifact; автоматическая настройка манифеста для обычного `cargo test` остаётся открытой. Нативный EXE с реальным Vue dist собран, но GUI, release installer и полный runtime parity не запускались.

`aw-notify`, `awatcher` и `aw-tauri` используют единую опубликованную ревизию `aw-server-rust` `8a9ae4d3b206d58fbead1808a9fa613c764b05a8` из форка MrVaylis; pin сохраняет возможность самостоятельной сборки каждого репозитория. Сборка и тесты компонентов не являются доказательством полного паритета; runtime golden capture, SQLite cutover, UI E2E, Linux/macOS и реальная приёмка остаются открытыми.

**Решение на дату среза:** `RELEASE_NO_GO`. Текущая проверенная вертикаль — конфигурация, контракты и read-only сервер; целевой durable writer, collector lifecycle, полное состояние профиля и функциональный UI ещё требуют работ. Статусы M0–M9 ведутся в [STATUS.md](baseline/STATUS.md) и ROADMAP; сборка старых Rust-компонентов не повышает статус функционального паритета.
