# Матрица совместимости и охвата

Актуальное решение от 07.12.2026: Windows x64 — первая целевая платформа, Linux — следующий этап, macOS исключена. Упоминания macOS в историческом инвентаре не являются требованиями к релизу. Полный `/api/0` wire parity не обязателен; целевой контракт `/api/v1`, семантика P01–P08 утверждена. Все 209 UI cases сохраняются в обязательном функциональном scope с явной платформенной применимостью. Дополнительные архитектуры и Android требуют отдельного решения. См. [ARCHITECTURE](ARCHITECTURE.md#a11-решения-по-scope-от-07122026).

## C1. Инвентарь исходных проектов

Контрольные SHA получены из `git log -1` и `git submodule status --recursive` в текущем checkout. В таблице 14 уникальных репозиториев, включая родительский. Вложенные копии `aw-webui` и `media` имеют одинаковые зафиксированные ревизии. Состояние веток — локальное; актуальность удалённых upstream-веток и наличие этих коммитов на сервере не проверялись.

| Исходный проект | SHA | Целевой компонент | Этап / обязательный контракт |
|---|---|---|---|
| activitywatch | `5a71603` | root workspace, packaging | M0/M1/M8: единая поставка, лицензии, release, миграция |
| aw-core | `d1dc570` | aw-models/config/datastore/query/transform | M1/M2: модели, конфигурация, timestamps, storage, query semantics |
| aw-client | `7c11f03` | aw-client/aw-cli | M3/M5: HTTP, CLI, heartbeat, устойчивость доставки |
| aw-server | `511c173` | aw-api / aw-engine | M2/M3: Python API, конфиги, импорт/экспорт, query parity |
| aw-server-rust | `8a9ae4d` | aw-engine и Rust crates | M2/M3: Rocket→Axum, SQLite, async boundaries, seven-crate workspace |
| aw-qt | `00f1db3` | aw-agent + tray | M5: запуск, stop/restart, status, logs, config, custom modules |
| aw-watcher-afk | `e1adf55` | aw-collectors/afk | M4: idle semantics, timer rollover, sleep/resume, thresholds |
| aw-watcher-window | `b14928c` | aw-collectors/window | M4: window events, platform support, filters/redaction |
| aw-watcher-input | `bd3b0a6` | optional aggregate collector | M4: агрегированные показатели ввода; opt-in и отсутствие сырых данных |
| awatcher | `6e3aeee` | aw-collectors/linux | M4: X11/Wayland, native collection, compositor limitations |
| aw-notify (aw-notify-rs) | `e5031b1` | aw-notify | M7: уведомления, расписание, настройки, feature disabled/enabled |
| aw-tauri | `c67e23f` | optional aw-desktop | M7/M8: один UI, lifecycle, capabilities, updater, packaging |
| aw-webui | `90e1dc6` | webui/ | M6: UI, графики, i18n, routes, settings, import/export |
| media | `a451514` | shared assets | M6/M7/M8: одна копия, лицензии, branding, notices |

Все 18 экземпляров сабмодулей: aw-client, aw-core, aw-notify, aw-qt, aw-qt/media, aw-server, aw-server/aw-webui, aw-server/aw-webui/media, aw-server-rust, aw-server-rust/aw-webui, aw-server-rust/aw-webui/media, aw-tauri, aw-tauri/aw-webui, aw-tauri/aw-webui/media, aw-watcher-afk, aw-watcher-input, aw-watcher-window, awatcher. В M0 также проверить проекты/модули, доступные в установленном дистрибутиве, но отсутствующие в перечисленных gitlinks, включая внешние browser watchers. Не считать их автоматически перенесёнными. Внешние расширения сохраняют браузерный код и стандартный протокол; перенос core на Rust не требует менять их без необходимости.

Отдельный исходный модуль [`aw-watcher-obsidian`](../../aw-watcher-obsidian/README.md) добавлен в корневое дерево без gitlink: optional desktop plugin с `app.editor.activity` heartbeat, пакетными zero-duration lifecycle events, независимым backoff, локальными исключениями путей и диагностикой API. Native `/api/v1` поддерживает явный отдельный durable-профиль aw-engine, атомарные receipts и повтор одинакового request_id; Python/Rocket `/api/0` остаётся совместимым без обещания durable ACK. Synthetic/read-only режимы не принимают запись. Этот срез M3.2 не закрывает полный ADR-003, G2/G3 или миграцию legacy-профилей. Совместимость с реальным Obsidian 1.15.1/1.16.0 требует отдельной платформенной приёмки. `package-all.sh` включает файлы ручной установки в ZIP и Windows Inno Setup в `extras/obsidian/aw-watcher-obsidian/`; автоматическое включение отслеживания отсутствует. Модуль не меняет исторический denominator G0.

## C2. Контракты серверного ядра

| Контракт | Что инвентаризировать в M0 | Приёмочный сценарий |
|---|---|---|
| Models | bucket id, client/type/hostname, event id, timestamp, duration, arbitrary JSON | golden serialize/deserialize, unknown fields, Unicode, timestamp offsets |
| Buckets / events | CRUD, порядок, фильтрация, диапазоны, ошибки, удаление | HTTP methods/status/body, old client, empty/missing bucket, concurrent access |
| Heartbeat | merge semantics, pulsetime, event ordering, acknowledgement | boundary intervals, retry, duplicates, out-of-order, restart and disconnect |
| Query language | функции, типы, side effects, errors, ordering, time semantics | сравнение legacy/Rust/Axum на существующем corpus, known issues classified |
| Import/export | JSON version, schema, mapping, chunking, privacy sanitization | round-trip, large fixture, malformed input, interruption, repeat import |
| SQLite | schema/migrations, indexes, WAL, transactions, backup, paths | fixture conversion/integrity/semantic hash, crash recovery, permission denied |
| Encrypted storage | Вне первого Windows x64 выпуска. SQLCipher, `encryption`/`encryption-vendored`, version/feature matrix, key handling | При включении в scope проверить correct/wrong/missing synthetic key, encrypted backup/restore, upgrade, refuse plaintext fallback, signed artifact inventory |
| Settings | config files, precedence, CLI/env, defaults, per-module override | old→new, explicit override, absent volume, conflicting settings, log location |
| Full profile state | Python JSON vs Rust settings.*, device identity, privacy, categories/views, disabled modules, queues, sync/notify state | full profile manifest, semantic checks and interrupted migration, no collection before privacy/state restored |
| Writer ownership | authoritative dbpath, `AW_ALLOW_EMPTY_DATA`, profile aliases, physical file identity, concurrent versions | two profile names/aliases for same DB, stale lock, absent volume, manual source selection, exactly one writer |
| API transport | Host/Origin/CORS, auth if configured, errors, bodies, status, timeout | external watcher/browser without changes, unauthorized access, overload |
| Sync/notify | formats, version, conflict, schedule, opt-in | offline and retry, DST, pause/disabled, restart |

Точные маршруты и список функций фиксируются как versioned machine-readable inventory, а не предполагаются по именам в этой таблице. Текущие `scripts/tests/query_parity/README.md`, `test_query_parity.py`, `test_heartbeat_parity.py`, `known_failures.txt`, `corpus.py`, `scenarios.py`, `normalize.py` и `scripts/tests/integration_tests.py` — исходные точки. Не переносить исторические известные расхождения как универсальный allowlist; каждое связано с ID issue, scope, ожидаемым поведением и решением владельца.

### Подтверждённые точки исходников и API

Источник Rust API — `aw-server-rust/aw-server/src/endpoints/mod.rs` (`build_rocket`, mount `/api/0/*`), `endpoints/{bucket,query,settings,import,export}.rs`. Python counterpart — `aw-server/aw_server/rest.py`. Начальный реестр для M0:

| Методы | Маршрут относительно `/api/0` |
|---|---|
| GET | `/info`, `/buckets` |
| GET, POST, DELETE | `/buckets/{id}` |
| GET, POST | `/buckets/{id}/events` (start/end/limit, bulk JSON) |
| GET, DELETE | `/buckets/{id}/events/{event_id}` |
| GET | `/buckets/{id}/events/count` |
| POST | `/buckets/{id}/events/delete`, `/buckets/{id}/heartbeat` (pulsetime) |
| POST | `/query` (cache=false), `/import` (JSON/multipart) |
| GET | `/export`, `/buckets/{id}/export`, `/buckets/{id}/export/csv` |
| GET, POST, DELETE | `/settings/{key}`; GET `/settings` |

Дополнительно: `/pages/{name}`, legacy static routes, OPTIONS, public info/health и Bearer auth/401 по текущему контракту. Python регистрирует PUT bucket и GET `/log`, Rust имеет DELETE setting; точные semantics и решение о совместимости M0/M3, автоматическое изменение существующих клиентов не допускается. Query error mapping, trailing slashes, Content-Type, 400/404/422/503, streaming import/export и размер body проверяются отдельно. Не выдавать этот стартовый список за исчерпывающий machine-readable contract.

В `aw-server-rust/aw-datastore/src/datastore.rs` подтверждены schema v6 и peer v4–v6, в `worker.rs` 15-секундный commit interval, в `request_channel.rs` unbounded channels/response panic. Использовать как исходные риски G2. В `aw-server-rust/aw-server/src/android/mod.rs` есть Android вызов `build_rocket`, поэтому M3 включает Android compatibility. Существующие тесты `aw-server/tests/{api,hostcheck_loopback,process_restart}.rs`, `aw-datastore/tests/{datastore,close_durability,json_settings}.rs`, `aw-client-rust/tests/{test,cli,queue,status_errors}.rs`, `aw-sync/tests/` — кандидаты для переноса/расширения. Проверить присутствие и точные имена при M0.

## C3. Web UI: матрица функционального паритета

Ниже рабочий минимум, дополняемый M0 по фактическим маршрутам, Vue components и действиям. Критерий 100% относится к инвентарю фактически существующих и согласованных обязательных функций. Каждый ряд имеет конкретные golden fixtures, unit/E2E и проверку UX.

| Область | Действия и состояния | Критерий |
|---|---|---|
| Shell / navigation | landing, deep links, date/device selectors, back/forward, reload, themes | все ссылки работают, keyboard focus, error/offline состояния |
| Dashboard/activity | периоды, агрегаты, категории, приложения, web activity, пустые данные | точные totals/units, DST, filter changes, stale-response guard |
| Timeline | интервалы, zoom, pan, date navigation, overlapping events | корректное время, плотные ряды, no freeze на large fixture |
| Buckets/events | список бакетов, details, просмотр событий, доступные изменения | pagination/virtualization, confirmation, missing data |
| Categories | создание/редактирование/удаление, вложенность, правила, пересчёт | валидация правил, семантика порядка, persistence/reload |
| Настройки | профили, сервер, time zone, language, themes, privacy, watcher controls (где доступны) | действующие пути, validation, state after restart |
| Import/export | выбор файла, preview/confirmation, прогресс, ошибки, повтор | round-trip, cancel/retry, большие файлы, no sensitive logs |
| Reports/analytics | доступные визуализации, custom query/editor при наличии | parity, корректные оси/единицы, accessibility |
| Дополнительные экраны | about, docs, support/diagnostics, experimental/research features согласно M0 | routes/features mapped, licenses, controlled flags |
| Release/cache | static fallback, manifest, missing files, old cache, version mismatch | правильно различены 404 API/assets и UI route; обновление без белого экрана |

Функциональные тесты запускаются на Chromium, Firefox и WebKit, отдельно desktop WebView2 (Windows), WKWebView (macOS) и WebKitGTK (Linux) при наличии соответствующей сборки. UI должен переживать смену даты и таймзоны, сеть offline, перезапуск API, 4xx/5xx, отмену запроса, загрузку большого набора и многократное переключение экрана. Проверить visual regression, reduced motion, keyboard-only и WCAG 2.2 AA как проектный ориентир; автоматически проверяемые нарушения дополняются ручной проверкой.

### Подтверждённый перечень текущих маршрутов

Проверено `git grep` в `aw-server-rust/aw-webui/src/route.ts` при SHA `90e1dc6`. Сохранять deep links и redirects, проверять параметры и navigation state. Математику старых визуализаций сначала перенести с golden fixtures, затем менять библиотеки по результатам измерений.

| Маршруты | Обязательный сценарий |
|---|---|
| `/`, `/home`, `/activity/:host/:periodLength?/:date?/view/:view_id?` | landing redirect, host/date/period, dashboard views и сохранение конфигурации |
| `/buckets`, `/buckets/:id`, `/timeline` | таблицы, event details, временные интервалы, взаимодействия |
| `/trends`, `/trends/:host`, `/report`, `/query`, `/timespiral` | аналитика, графики, отчёты, DSL, пустые/ошибочные данные |
| `/alerts`, `/stopwatch`, `/work-report`, `/billing` | уведомления, таймеры, work report, расчёты и их настройки |
| `/settings`, `/settings/:group` | general/appearance/categorization/privacy/developer/notifications, persistence |
| `/category-builder`, `/settings/category-builder` | редактор категорий и legacy redirect |
| `/analysis/activity`, `/search`, `/graph`, `/dev` | существующие gated функции, поиск, графы, dev tools; безопасная обработка данных и feature parity |
| wildcard | корректный 404/страница неизвестного маршрута |

Реестр следует дополнить компонентами и actions, а также состояниями Tauri и Android UI bridge. M0 создаёт независимый исходный перечень route → feature/action (включая возможности без собственного route) → state/persistence → API → requirement ID → fixture → case ID → E2E → owner. У каждого обязательного действия должен быть отдельный case либо явное решение владельца об изменении scope; WAIVED не считается PASS. Проверить полноту относительно независимой инвентаризации. Для `/analysis/activity` проверить, какие функции локальные или внешние; реальную историю не передавать внешним сервисам без явного согласия, а приёмку проводить на синтетических данных.

## C4. Платформы и дистрибутивы

| Подсистема | Windows | Linux | macOS |
|---|---|---|---|
| Engine/SQLite | NTFS/локальные диски, Unicode/long paths, ACL | локальная ФС, permissions, path separation | APFS/локальная ФС, sandbox/permissions |
| AFK/window | lock, sleep/resume, session lifecycle | X11/Wayland по заявленным compositor capabilities | permission denied/revoked, sleep/resume, accessibility |
| Input | только агрегированный opt-in, где поддерживается | только агрегированный opt-in, где поддерживается | только агрегированный opt-in, где поддерживается |
| Tray/autostart | native tray, login session, installer | desktop environment compatibility, autostart | app/tray lifecycle, login item |
| Browser UI | Chromium/Firefox/WebKit matrix | Chromium/Firefox/WebKit matrix | Chromium/Firefox/WebKit matrix |
| Tauri | WebView2 | WebKitGTK | WKWebView |
| Packaging | PE architecture, installer/portable | AppImage/deb или утверждённые форматы, ABI gate | app/dmg, signing, notarization, architecture |

Список реально поддерживаемых OS versions/architectures и исключений фиксируется в M0 по upstream packaging, требованиям владельца и доступности тестовых машин. Результат на одной ОС не является доказательством другой. Неподдерживаемые режимы должны быть явно описаны; не выполнять сбор при отсутствии разрешений и не обходить ограничения ОС. Внешние watcher-сервисы остаются отдельными добровольно устанавливаемыми компонентами.

Дополнительно проверять Android JNI/Android WebView и supported release scope, Windows x64/ARM64, macOS Intel/Apple Silicon, Linux x64/arm и реальное наличие функций X11/Wayland по compositor. Experimental architecture требует отдельного runtime evidence. Исходные точки: `awatcher/watchers/src/watchers.rs`, `aw-qt/aw_qt/manager.py`, `aw-tauri/src-tauri/src/manager.rs`, `aw-notify/src/lease.rs`, `scripts/check_tauri_server.py`, `scripts/package/assert-windows-pe-arch.py`, `scripts/package/host-abi-gate.sh`, [BUILD.md](BUILD.md). Существующий Tauri build всё ещё включает legacy модули; inventory пакета должен доказать native-only. Для optional features сохраняются explicit disabled, custom module args, profile isolation и autostart; ни один профиль не запускается незаметно.

## C5. Сохранение истории и совместимость обновления

Для первого Windows x64 выпуска обязательны чистая установка с новым plaintext-профилем, изоляция старой установки, проверка путей и восстановление своего профиля. Миграция legacy, SQLCipher и обратный перенос в legacy вне scope первого выпуска. Шаги для переноса истории ниже относятся к отдельному сценарию. [Решения владельца](baseline/DECISIONS.md#уточнение-первого-windows-x64-выпуска)

1. Сохранить исходные refs/commits и manifest лицензий до интеграции. Не переписывать публичную историю, не удалять форки и старые данные на стадии миграции.
2. Golden corpus, API compatibility, config precedence и SQLite fixtures проходят до первого cutover.
3. Installer на отдельном профиле проверяет чистую установку, upgrade и rollback по A4.1, в том числе после новых мутаций; сверить полный profile manifest, зашифрованный режим и пути DB/logs, убедиться в отсутствии пустого неожиданного профиля и двойного writer.
4. G8 тестирует точный native-only кандидат без Python/Qt/Rocket/Vue; G9 принимает тот же artifact hash и делает его стандартной поставкой только по решению владельца. Сохранить отдельно legacy harness, исходники, установщик и проверенную применимость rollback/fail-forward. Изменение кандидата требует повторения затронутых gates.
