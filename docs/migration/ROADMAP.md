# Roadmap полной миграции

Первый Windows x64 выпуск рассчитан на чистую установку с отдельным plaintext-профилем. Перенос legacy-профиля, SQLCipher и обратный перенос данных в legacy относятся к сценариям вне первого выпуска. Пункты backlog по этим сценариям сохранены. Приёмка и замеры первого выпуска выполняются на локальной Windows-машине владельца с артефактами с `trust-test`. [Решения владельца](baseline/DECISIONS.md#уточнение-первого-windows-x64-выпуска)

Статус на 07.12.2026: M0–M7 находятся на разных стадиях незавершённой реализации; M8–M9 запланированы. [Текущие evidence и ограничения](baseline/STATUS.md). G0–G9 открыты. Владелец продукта принимает результат каждого release gate. Контрольная точка исходников — `activitywatch@5a71603`, контрольная точка M0 до новых изменений — `3b9553f`. Решения владельца от 07.12.2026 — [A1.1](ARCHITECTURE.md#a11-решения-по-scope-от-07122026) и [P01–P09](baseline/DECISIONS.md).

Цель: сохранить функциональность ActivityWatch и совместимость данных, полностью заменить Python/Qt и Rocket в основной поставке на Rust/Axum/Tokio, заменить Vue на Svelte 5/SvelteKit 3/TypeScript/Bun/shadcn-svelte, унифицировать конфигурацию, уменьшить память и нагрузку CPU. Переход проверяемый, с обратимыми контрольными точками. Метрики и правила допуска — [QUALITY-GATES.md](QUALITY-GATES.md); архитектура — [ARCHITECTURE.md](ARCHITECTURE.md); полнота модулей и функций — [COMPATIBILITY.md](COMPATIBILITY.md).

## 1. Очерёдность и контрольные точки

| ID | Этап | Зависимости | Результат | Gate |
|---|---|---|---|---|
| M0 | Инвентаризация и baseline | — | Реестр контрактов, фикстуры, измерения | G0 |
| M1 | Workspace и конфигурация | M0 | Единые lock-файлы, пути, сборочный граф | G1 |
| M2 | Хранилище и ядро | M1 | Надёжный datastore, query engine, миграция | G2 |
| M3 | Axum API и доставка | M1, M2 для переключения | Паритет API, устойчивый клиент | G3 |
| M4 | Нативные сборщики | M1; интеграция M3 | Rust AFK/window/input и платформенные адаптеры | G4 |
| M5 | Runtime, CLI, tray | M3, M4 | Два фоновых процесса, управление жизненным циклом | G5 |
| M6 | Web UI | M0, M1; интеграция M3 | Новый frontend, функциональный паритет | G6 |
| M7 | Уведомления, sync, desktop | M3, M5, M6 | Полный состав опциональных модулей | G7 |
| M8 | Hardening, упаковка и обновление | M2–M7 | Проверяемый дистрибутив и rollback | G8 |
| M9 | Live-приёмка и завершение перехода | M8 | Решение владельца о выпуске | G9 |

```mermaid
flowchart TD
  M0 --> M1
  M1 --> M2
  M1 --> M3
  M2 --> M3
  M1 --> M4
  M3 --> M4
  M3 --> M5
  M4 --> M5
  M0 --> M6
  M1 --> M6
  M3 --> M6
  M5 --> M7
  M6 --> M7
  M2 --> M8
  M3 --> M8
  M4 --> M8
  M5 --> M8
  M6 --> M8
  M7 --> M8
  M8 --> M9
```

Стрелки описывают порядок закрытия gates. Утверждена параллельная разработка M3 и M6 после фиксации контрактов; M0–M3 лежат на критическом пути интеграции. Ближайшая вертикаль — Axum `/api/v1` → WebUI на синтетических данных. Windows x64 — первая целевая платформа; Linux — последующий этап; macOS исключена из release scope. Все 209 UI cases обязательны. Полная обратная совместимость `/api/0` не требуется; утверждённые семантические контракты P01–P08 остаются обязательными для соответствующих возможностей. P09, полная матрица ресурсов и оставшийся denominator требуют решения. Календарные сроки определяются после инвентаризации, тестового покрытия и оценки доступности платформ.

## 2. Этапы и backlog

### M0 — инвентаризация и эталон

- [ ] M0.1 Зафиксировать полные SHA всех уникальных репозиториев, gitlinks, ветки, лицензионные notices, версии инструментов и источники зависимостей; определить способ сохранения истории при консолидации.
- [ ] M0.2 Составить перечень поддерживаемых HTTP методов, маршрутов, payload, query functions, JSON error shapes, CLI, config/env, schema и lifecycle. Снять golden ответы на синтетическом наборе в Python и Rust. Классифицировать отличия как дефект, историческое поведение или согласованное изменение.
- [ ] M0.3 Составить полный инвентарь экранов и действий Vue, включая скрытые/экспериментальные маршруты, research edition, медиа, лицензии, перевод и внешний web watcher API. Артефакт: route → feature/action → state/persistence → API → requirement ID → fixture → case ID → E2E/expected result → owner. Учесть функции без отдельного маршрута, deep links/redirect и сохранённые views. Сверить с независимым исходным перечнем; исключения только по решению владельца.
- [ ] M0.4 Подготовить синтетические SQLite/JSON наборы с 100 тыс., 1 млн и 10 млн событий, DST, пустыми и повреждёнными данными, overlapping intervals, произвольными полями. Фиксировать seed/hash/размер/число бакетов. Реальные пользовательские записи в fixtures не включать.
- [ ] M0.5 Снять baseline ресурсов и задержек по методике Q1–Q4, сверить отдельно foreground browser и background. Зафиксировать версии ОС, hardware, настройки, режим питания и окружение. Исторические 5 секунд измерений не заменяют baseline.
- [ ] M0.6 Проверить текущие harness `scripts/tests/query_parity/`, `scripts/tests/integration_tests.py`, packaging/release tests и известные исключения; зафиксировать воспроизводимые команды и план переноса. Непроверенные ветви пометить NOT_RUN.
- [ ] M0.7 Зафиксировать состав состояния нового профиля, acknowledgement каждой мутации и платформенную матрицу. Согласовать применимые ADR-002/003/007 и восстановление нового профиля. Зафиксировать denominator обязательных cases и benchmark matrix по Q0/Q3. Инвентарь источников legacy БД, SQLCipher и условия reverse migration относятся к сценарию переноса профиля.

**G0:** каждому модулю сопоставлены потребители, контракт и тест; baseline и fixtures доступны по SHA/хешам; независимый UI/API inventory и profile manifest специфицированы; различия классифицированы; scope, benchmark matrix и исключения подтверждены. Никакого обновления живой БД.

### M1 — единый workspace и конфигурация

- [ ] M1.1 Решить посредством ADR способ консолидации исходников с сохранением лицензий и истории. Создать root Cargo workspace, общие зависимости, lock-файл, MSRV/toolchain, reproducible release metadata. Закрепить source of truth для каждого крейта.
- [ ] M1.2 Убрать случайные ссылки на upstream Git и дублирующие копии Web UI в активном сборочном графе. Аудит Cargo/Poetry/Bun lock, updater и сборочных команд; исключить невоспроизводимые ветки/плавающие Git refs. Не удалять старые форки до G9.
- [ ] M1.3 Выделить aw-config, перенести существующие правила из STORAGE.md, обеспечить единый резолвер путей для data/log/config/cache, shared defaults и per-module overrides; явные ошибки отсутствующего тома, прав и конфликтов. Добавить versioned config schema, проверку и атомарную запись, authoritative source discovery, `AW_ALLOW_EMPTY_DATA` и ownership по физической идентичности БД. Проверить конфликт разных профилей/путей/версий и запрет silent fallback.
- [ ] M1.4 Описать контракты моделей событий, бакетов, timestamps, heartbeat, статусов/ошибок, сериализации, feature flags и public API; генерировать клиентские типы по контракту. Запретить drift схем.
- [ ] M1.5 Подготовить ручную матрицу Windows x64 (первый выпуск) и Linux (последующий этап) с ограничением ресурсов, lint/format/tests, проверкой зависимостей и лицензий, сохранением артефактов. Сборку выполнять на `trust-test` по [BUILD.md](BUILD.md); GitHub Actions запрещены. Недоступные обязательные платформы отмечать BLOCKED/NOT_RUN; macOS вне scope.

**G1:** один согласованный dependency graph; сборка в изоляции получает правильные форкованные зависимости; конфигурационные golden-тесты совпадают; нет незаявленных изменений public contract; проверены пути разных дисков. Сборка и тесты проводятся на этапе реализации, не в текущей документационной задаче.

### M2 — Rust ядро и SQLite

- [ ] M2.1 Инвентаризировать функции `aw-models`, `aw-transform`, `aw-query`, `aw-datastore`, `aw-sync`; сохранять зрелую логику. Python-only функции перенести по перечню M0 с golden fixtures. Сопоставить semantics пустых результатов, длительностей, сортировки, границ и unknown fields.
- [ ] M2.2 Ограничить очереди по байтам/элементам, параллельность и время ожидания. Устранить panic при закрытом receiver; отрабатывать cancellation, overload, shutdown и приоритеты ingest/query/import. Не блокировать async runtime SQLite.
- [ ] M2.3 Ввести явный durable acknowledgement по ADR-003 для insert/heartbeat/update/delete/import/settings/stopwatch; проверить crash до commit, после commit до ответа, loss of response, retry, duplicate/out-of-order события, идентичность, неоднозначные исходы и транзакции. Считать accepted-but-not-durable отдельно. Сохранить WAL/FULL, проверить checkpoint и размер WAL. Не снижать durability ради latency.
- [ ] M2.4 Для первого выпуска проверить перенос собственного plaintext-профиля между дисками через согласованный backup/restore, SQLite WAL, integrity check, полный profile manifest, права файлов и восстановление после сбоя. Миграция старых схем Python/Rust и encrypted profiles с обратным переносом относится к отдельному сценарию.
- [ ] M2.5 Профилировать query engine (10^5/10^6/10^7 событий), индексные планы и кэш. Ввести ограниченные агрегаты, инкрементальную инвалидацию, streaming/chunked I/O и ограничения результатов при доказанном выигрыше. Для изменений поведения использовать contract tests и ADR.
- [ ] M2.6 Зафиксировать schema v6 и read-only peer compatibility v4–v6. Проверить reader fallback, cache generation/flush/invalidation и final commit при shutdown. Перенос старого SQL dump с user_version=0, legacy Python SQLite/Peewee и SQLCipher feature matrix относятся к сценарию переноса профиля.

**G2 для первого выпуска.** Golden и property tests по данным и запросам проходят. Проверены ownership, изоляция от legacy, integrity и семантическая сверка нового plaintext-профиля до и после backup/restore. `insert` и `heartbeat` подтверждаются после SQLite commit. Fault injection подтверждает сохранность durable мутаций. Очереди ограничены, ошибки явные, бюджеты Q2/Q3 проверены.

### M3 — Axum/Tokio и Rust клиент

- [ ] M3.1 Создать aw-api на Axum с типизированным состоянием, Router, tower middleware, основным `/api/v1` и единым error mapping. Сопоставить каждый исторический маршрут с целевой возможностью или явным решением о legacy-адаптере, включая JSON, заголовки, CORS, localhost, статусы и методы. Временно сравнивать серверы на разных синтетических БД/портах.
- [ ] M3.2 Перенести бакеты, events, heartbeat, query, info, settings, import/export и прочие реально найденные в M0 возможности в `/api/v1`; соблюдать P01–P08, семантику идентификаторов, статусов и сортировки. Проверить собственных потребителей по целевому контракту; legacy wire adapters и тесты внешних клиентов включать по явно заявленному scope.
- [ ] M3.3 Перенести Rust client/CLI, Python-only transport capabilities, устойчивую offline queue, reconnect и graceful shutdown; различать retryable/terminal error, не повторять запросы с неоднозначным результатом без идемпотентного контракта. Настроить timeout, bounded retry и quotas.
- [ ] M3.4 Развести тяжёлые/быстрые запросы, лимиты body/response/конкурентности, отмену чтения, backpressure и наблюдаемость без чувствительных payload. Тестировать disconnect, overload, malformed JSON, process restart, database unavailable.
- [ ] M3.5 Интегрировать один статический Web UI артефакт и правила cache/fallback; release fail-closed при отсутствии manifest. До G6 использовать проверяемый legacy артефакт как временный fixture.
- [ ] M3.6 Перенести Android JNI entrypoint и Linux readiness after bind, `/pages/{name}`, streaming/multipart, legacy CORS для браузерных расширений, route catchers/Content-Type и корректный порядок auth/Host/Origin. Отдельно сравнить несовпадающие Python/Rust методы; новые лимиты Axum согласовать с текущими контрактами, включая большой импорт.

**G3:** 100% возможностей API сопоставлены с целевым контрактом или согласованным решением о legacy scope; обязательные семантические cases и контрактные тесты собственных потребителей проходят; restart/retry/load/security tests проходят; API и asset routing проверены. Rocket остаётся эталоном до G8.

### M4 — Rust сборщики

- [ ] M4.1 Определить интерфейс платформенного адаптера и lifecycle (init, running, paused, unavailable, degraded, stopped), общие модели событий, конфигурацию, privacy policy и корректную деградацию при недоступности разрешений. Обеспечить видимый статус и явное управление сбором.
- [ ] M4.2 Перенести AFK semantics: threshold, status transitions, корректность времени и resume/lock; исключить переполнение таймеров и искусственные интервалы после сна. Проверки на синтетических событиях и добровольном локальном smoke.
- [ ] M4.3 Перенести window semantics и фильтры по приложению/названию; обработать отсутствие активного окна, смену сеанса, Unicode, redaction и исключения. При исключении не сохранять связанный URL или чувствительные поля. Обеспечить паузу и opt-out.
- [ ] M4.4 Перенести опциональный input watcher только как агрегированные показатели собственной активности. Запрещено сохранять символы, последовательности клавиш, буфер обмена или перехватывать чужие сеансы. Разрешения и включение явно видимы. Неподдерживаемые платформы сообщают статус.
- [ ] M4.5 Реализовать и проверить Windows x64 adapters; для последующего Linux этапа переиспользовать awatcher X11/Wayland. Единая матрица поддерживаемых платформ, ограничения permissions, session lifecycle, события времени, bounded delivery.
- [ ] M4.6 Сравнить polling/event-driven подходы на синтетической нагрузке, измерить latency событий и wakeups, выбрать адаптивный polling только где требуется. Сборщик не создаёт поток/клиент на каждое событие.

**G4:** эквивалентность событий на golden сценариях, отсутствие ложных/пропущенных переходов в обязательных сценариях, проверены permission denied, lock/sleep/resume, privacy filters, пауза и остановка. Функции каждой заявленной платформы проходят platform smoke в изолированных тестовых профилях/сессиях; неподтверждённые функции не маркируются supported. Реальная пользовательская установка остаётся G9.

### M5 — нативный runtime, tray и CLI

- [ ] M5.1 Создать aw-engine и aw-agent как два стандартных процесса; supervisor с ограниченными повторными запусками и явной диагностикой. Single instance на профиль; конфликт порта/lock не запускает второй writer.
- [ ] M5.2 Перенести функции aw-qt: tray/status, список модулей, start/stop/restart, открыть UI, logs/config, автозапуск, настройки, выход. Отдельно проверить особенности прежней упаковки, custom modules и совместимость внешних watcher-процессов.
- [ ] M5.3 Реализовать CLI help/exit codes/status/config validation/diagnostics/import/export и безопасное управление запуском; без silent destructive defaults. Не запускать GUI в headless режиме.
- [ ] M5.4 Обеспечить graceful shutdown, draining queues по контракту, освобождение блокировок, корректный resume после sleep и restart; профили, autostart и разрешения ОС. При закрытии UI агент продолжает только в явно включённом режиме.
- [ ] M5.5 Измерить память и CPU отдельно для engine/agent, устранить лишние таймеры, повторную сериализацию, неиспользуемые features и дублированный runtime. Сравнить release profiles/LTO/allocator на одинаковых workloads.

**G5:** стандартный runtime-кандидат — два фоновых процесса, core/agent запускаются без Python/Qt; пользователь контролирует сбор и автозапуск; корректная остановка/перезапуск; совместимость профилей и путей; ресурсные бюджеты Q1 проверяются, окончательный gate G8. Legacy reference harness и старый дистрибутив отдельно доступны; конечный native-only package ещё формируется.

### M6 — SvelteKit frontend

- [ ] M6.1 Создать единственный SvelteKit 3 проект на Svelte 5 Runes, strict TypeScript, Bun и shadcn-svelte; adapter-bun для standalone, adapter-static для native-поставки, маршрутизация, дизайн-токены, themes, общие компоненты, API-клиент, schema generation, lint/format/type checks.
- [ ] M6.2 Переносить вертикальными срезами: layout и navigation → dashboard → activity/reporting/categories → timeline/buckets/events → settings/import/export/diagnostics → все дополнительные экраны из M0. Для каждого среза сохранять route, действия, filters, deep links, empty/error/loading states, keyboard и мобильную раскладку.
- [ ] M6.3 Реализовать единое состояние запросов: abort, latest-response guard, ограниченный кэш, очистка при смене профиля и данных. Покрыть race при смене даты/таймзоны/устройства/фильтров, reconnect, stale cache, browser back/forward.
- [ ] M6.4 Оптимизировать графики и таблицы: серверная агрегация, виртуализация, lazy routes, downsampling с проверкой сумм/единиц, profiling render и heap. Canvas/SVG выбирать по измерениям. Сохранить доступные альтернативы и точные подписи графиков.
- [ ] M6.5 Перенести export/import UI, изменение настроек и пользовательские категории с валидацией и явным error recovery. Не раскрывать историю в URL/логах; чувствительные действия требуют подтверждения.
- [ ] M6.6 Проверить production assets, refresh deep links, 404 API/asset, offline/reload, mismatch версии, service worker/cache invalidation (если используется), CSP. Playwright Chromium/Firefox/WebKit + WebView2, axe и ручная keyboard/visual acceptance.
- [ ] M6.7 Закрыть дополнительные подтверждённые маршруты `/trends`, `/report`, `/query`, `/alerts`, `/timespiral`, `/stopwatch`, `/work-report`, `/billing`, `/analysis/activity`, `/search`, `/graph`, `/dev`, settings deep links и legacy category-builder redirect. Сверить сохранённые пользовательские dashboard views, локализации, custom pages, Android/Tauri bridges. Любые внешние AI/сетевые функции требуют явного пользовательского включения и безопасного контракта передачи данных; тесты используют только синтетические записи.

**G6:** все 209 UI cases M0 имеют реализацию и обязательную проверку; 100% обязательных E2E проходят на чистом синтетическом профиле; нет известных P0/P1; сроки API/UI и bundle/heap бюджеты проверены; UX принят владельцем по screenshots/реальным рендерам перед удалением Vue. Query Explorer включает расширенный функционал A1.1. Standalone Bun server — таргет разработки и проверок; основная native-поставка сохраняет Axum и статический артефакт без дополнительного процесса Bun.

### M7 — дополнительные модули

- [ ] M7.1 Перенести aw-notify: расписание, настройки, права, уведомления, pause/DND, time zones и DST. По умолчанию подключать только явно включённые уведомления, исключить дубли после restart.
- [ ] M7.2 Сохранить/адаптировать aw-sync: протокол и форматы, конфликты, offline, повторная доставка, прерывание, импорт, защита транспортного канала, настройка sync по выбору пользователя. Проверять на синтетических профилях; никаких автоматических отправок личной истории.
- [ ] M7.3 Интегрировать Tauri 2 как опциональный интерфейс единого UI; lifecycle, tray interaction, permission/capability scope, local server detection, graceful exit, version mismatch, подписанные обновления.
- [ ] M7.4 Перенести shared media, attribution/license notices, research edition, sanitization и пресеты, если подтверждены инвентарём; тесты сопоставимости выпуска. Сохранить существующие возможности CLI и внешних клиентов.
- [ ] M7.5 Сохранить фактические opt-in semantics `aw-notify.enabled`, lease/receipt и политику после сбоя; профильные контракты Qt/Tauri/awatcher/notify, именованные и testing/research profiles, module_args/explicit disabled, startup ownership. Android UI/сервер проверять на соответствующей поддерживаемой цели.

**G7:** каждая опциональная возможность работает в включённом режиме и не расходует ресурсы/не выполняет сбор или передачу данных в отключённом. Паритет и platform matrix пройдены; один UI manifest и один источник release metadata.

### M8 — выпуск, оптимизация и hardening

- [ ] M8.1 Объединить production packaging: Windows x64 installer/portable, затем Linux packages согласно согласованным форматам. Мигрировать ручной release workflow, архитектурные и ABI gates, updater manifest; удалить ссылки на чужие релизы в собственной поставке. macOS вне scope.
- [ ] M8.2 Проверить clean install, отдельные диски и отсутствие диска, независимость от legacy-профиля, crash recovery, backup/restore собственного профиля и uninstall с сохранением данных. Сценарий upgrade старого профиля, шифрование и rollback после новых мутаций в legacy относятся к A4.1 и находятся вне первого выпуска.
- [ ] M8.3 Выполнить полную матрицу G0–G7, fuzz/property, concurrency, fault injection, malformed input, security/privacy, 72h soak, resource profiling и performance comparisons. Документировать версии и полный лог, отделять измеренное от прогнозов.
- [ ] M8.4 Сформировать точный подписанный native-only candidate без Python/Qt/Rocket/Vue runtime; проверить lockfiles, release artifact hashes, SBOM/лицензии, подписи, provenance, UI/API manifest, отсутствие лишних runtime dependencies и resource limits. Legacy reference harness и старый installer сохранить отдельно; применимость rollback подтверждается A4.1, а не наличием installer. G9 принимает те же artifact hashes; любое изменение кандидата требует повторения затронутых gates.
- [ ] M8.5 Выполнить независимый review безопасности, миграции данных, API и UI. Устранить блокирующие findings и повторить целевые проверки; gate review записывается с evidence.

**G8 для первого выпуска.** Полный применимый набор PASS на точном native-only candidate. Подтверждены подписи, чистая установка, сохранение и восстановление нового профиля, совместимость Windows x64 и ресурсные бюджеты. Требуются ноль известных P0/P1 и отсутствие обязательных NOT_RUN/BLOCKED/WAIVED перед live-приёмкой.

### M9 — live-приёмка и cutover

- [ ] M9.1 Установить проверенный кандидат отдельно на локальной Windows-машине владельца с синтетическим профилем. Подтвердить изоляцию от старой установки и восстановление собственного профиля. Использование реальных данных требует отдельного решения владельца.
- [ ] M9.2 Проверить фактическую установленную версию, статус сборщиков, контроль приватности, dashboard, timeline, categories, настройки, данные, logs, cold/warm restart, sleep/resume, updater. Выполнить согласованный длительный замер ресурсов и smoke на поддерживаемых ОС.
- [ ] M9.3 Зафиксировать результаты, known issues, остаточные риски и решение владельца по тому же native-only artifact hash, что прошёл G8. После подтверждения функционального паритета и согласованного recovery/cutover владельцем сделать candidate стандартной поставкой; сохранить отдельно legacy историю, эталон и старый release. При изменении кандидата повторить затронутые gates до принятия.

**G9:** owner acceptance, фактические пользовательские сценарии PASS, отсутствие блокирующих дефектов и потерь, установленная версия подтверждена; выпуск/push/deploy выполняется отдельным явно разрешённым действием.

## 3. Git и управление выполнением

Каждая задача Mx.y имеет scope, owner, зависимости, expected evidence, статус и ссылку на commit. Один coherent commit на проверенную вертикаль (contracts → реализация → tests в одном логическом изменении); отдельные commits для самостоятельных модулей, интеграции gitlinks и документации. Сообщения на английском. Не включать чужие изменения, не создавать пустые commits, не публиковать и не переключать ветки без разрешения.

| Контрольная точка | Статус | Evidence |
|---|---|---|
| Предыдущие изменения storage | DONE (локально) | root `5a71603`, 18 рекурсивных gitlinks без расхождений |
| Документация проекта | DOCS_ONLY | этот набор документов, проверка Markdown и Git |
| M0 | IN_PROGRESS | [STATUS.md](baseline/STATUS.md), 18 проверенных исторических gitlinks, по 53 Windows и изолированных Linux runtime-ответа Python и Rocket; состав 37 различий воспроизведён. P01–P08 и продуктовый scope утверждены, P09, полный baseline Q1–Q4 и оставшийся denominator открыты |
| M1 | IN_PROGRESS | root workspace, `aw-config`, contracts и ручная матрица проверок частично реализованы; G1 OPEN |
| M2 | IN_PROGRESS | обе legacy SQLite-схемы через явный путь, повтор по закреплённому источнику, транзакционный rollback, сохранение кратности событий и порядка совпадающих Peewee-интервалов. Full profile, ID mapping, SQLCipher и query parity открыты |
| M3 | IN_PROGRESS | отдельный read-only `/api/v1` slice, отказ при SQLite sidecars и неподдерживаемом encryption; target semantic parity, явная карта legacy scope и durable writes впереди |
| M4–M5 | PARTIAL | Windows x64 Standard native build, штатный standalone release library suite (71/71) и CLI smoke (21/21) подтверждены на root `4a24a08` и `aw-server-rust` `ffab82a`. Интерактивные collectors/tray, OS transitions, autostart и Q1/Q3 остаются открытыми. [Evidence](baseline/STATUS.md#повторная-windows-x64-проверка-g4g5-12122026) |
| M6 | IN_PROGRESS | fixture-backed activity, timeline, search, buckets, reports и trends, UTC ranges, AFK и export. 35/35 historical unit tests на `071f6db`; Query Explorer v1 slice в разработке. Полный UI, DST и runtime E2E открыты |
| M7 | PARTIAL | Tauri ожидает готовность единственного writer. Windows harness Tauri и notify tests прошли после обновления pin. Sync, desktop/notification runtime и платформенная матрица открыты |
| M8–M9 | PLANNED | release candidate, нагрузка, rollback и live acceptance |

Шаблон записи задачи: `ID / status / owner / dependencies / commit / command+exit code / artifact / residual risk / gate decision`. Статус меняется по доказательствам, а не по наличию кода. Приёмка каждого этапа сверяется с [QUALITY-GATES.md](QUALITY-GATES.md).

## 4. Актуальный backlog на 07.12.2026

Чекбоксы M0–M9 обозначают завершение полного acceptance пункта. `PARTIAL` — реализованы отдельные deliverables; `TESTED` — конкретные проверки подтверждены на указанной ревизии; `PLANNED` — завершение не подтверждено; `BLOCKED` — установлен конкретный blocker. Все 55 исходных задач сохраняются; ни один gate не закрывается автоматически.

| Задачи | Статус и ближайший deliverable | Evidence |
|---|---|---|
| M0.1–M0.2 | PARTIAL: source pins, 53 исторических API cases; P01–P08 утверждены; разметить target API scope | [SOURCES](baseline/SOURCES.md), [API](baseline/API.md), [DECISIONS](baseline/DECISIONS.md) |
| M0.3 | PARTIAL/TESTED: инвентарь 209 UI cases подтверждён; каждый case требует target trace и acceptance | [UI](baseline/UI.md), `4f38e73` |
| M0.4 | PARTIAL/TESTED: генерация fixtures 100k/1m/10m подтверждена; runtime и peak memory/disk NOT_RUN | [FIXTURES](baseline/FIXTURES.md), `7afb746` |
| M0.5–M0.6 | PARTIAL: исторические benchmark/harness; полная изолированная матрица Q1–Q4 и свежие pins открыты | [BENCHMARKS](baseline/BENCHMARKS.md), [STATUS](baseline/STATUS.md) |
| M0.7 | PARTIAL: Windows-first и UI scope утверждены; P09, profile manifest, бюджеты и общий denominator открыты | [DECISIONS](baseline/DECISIONS.md), [PROFILE](baseline/PROFILE.md) |
| M1.1–M1.5 | PARTIAL: workspace, aw-config, aw-contracts и промежуточный ADR; graph/licensing, актуальные сборки и Windows acceptance открыты | [ADR-001](ADR-001.md), [STATUS](baseline/STATUS.md) |
| M2.1–M2.6 | PARTIAL: существующие Rust crates, synthetic migration slices, read-only snapshot; durable writes, ID, SQLCipher и recovery открыты | [STATUS](baseline/STATUS.md), [PROFILE](baseline/PROFILE.md); P09 |
| M3.1–M3.2, M3.4 | PARTIAL. Восемь read-only v1 endpoints и bounded query. Chromium подтвердил same-origin Query Explorer на synthetic v1. Контракт диапазонов events и прочие API cases открыты | `apps/aw-engine`, [STATUS](baseline/STATUS.md) |
| M3.3, M3.5–M3.6 | PARTIAL. Axum раздаёт встроенный WebUI. HTTP smoke прошёл на 37 маршрутах. Custom pages, target client/lifecycle и прочие адаптеры требуют реализации или integration evidence | [BUILD](BUILD.md), [PARITY-MATRIX](PARITY-MATRIX.md) |
| M4.1–M4.5, M5.1–M5.4 | PARTIAL/TESTED: synthetic library tests, durable round-trip, managed Engine lifecycle, CLI конфигурация и identity. Открыты platform smoke, golden parity, tray/autostart, W-config/W-module и полный runtime lifecycle | [G4/G5 evidence](baseline/STATUS.md#повторная-windows-x64-проверка-g4g5-12122026), [COMPATIBILITY](COMPATIBILITY.md) |
| M4.6, M5.5 | NOT_RUN: сравнительные замеры polling/wakeups, CPU/RAM и оптимизаций по Q1/Q3 для Agent/Engine | [QUALITY-GATES](QUALITY-GATES.md) |
| M6.1–M6.3 | PARTIAL/TESTED. Fixture UI, TTL/LRU, abort/latest-wins и reset. Прошли 43 unit tests, обе сборки и native Query Explorer E2E. Переход экранов активности на v1 открыт | [STATUS](baseline/STATUS.md) |
| M6.4 | PARTIAL/BLOCKED: benchmark artifacts проверены; Chromium Extension предыдущего прогона недоступен; CPU/RAM/VRAM изолированного WebUI и Q3 не подтверждены | [STATUS](baseline/STATUS.md), [QUALITY-GATES](QUALITY-GATES.md) |
| M6.5–M6.6 | PARTIAL: fixture export, settings, 28 HTTP smoke routes; UI mutations, round-trip, browser/WebView/security/a11y требуют проверок | [STATUS](baseline/STATUS.md) |
| M6.7 | PARTIAL. Первый Query Explorer включает UTC range, DSL, execute/cancel и JSON preview. Chromium подтвердил выполнение DSL и отображение ошибок через native API. Advanced editor, таблицы/графики, history/export/profiling и применимые UI cases открыты | [UI](baseline/UI.md), [A1.1](ARCHITECTURE.md#a11-решения-по-scope-от-07122026), [STATUS](baseline/STATUS.md) |
| M7.1–M7.5 | PARTIAL/PLANNED: существующие notify/sync/Tauri; target integration, optional features и platform tests открыты | [PARITY-MATRIX](PARITY-MATRIX.md) |
| M8.1–M8.5, M9.1–M9.3 | PLANNED: подписанный Windows x64 candidate, 72h soak, backup/rollback, owner acceptance | [QUALITY-GATES](QUALITY-GATES.md), [RECOVERY](RECOVERY.md) |

Следующий срез — контракт диапазонов и объёма событий v1, затем подключение экранов активности к v1 без fixture IDs. Далее расширение Query Explorer по A1.1, трассировка всех 209 UI cases, приёмка Windows x64 и ресурсные замеры. Durability и migration slices зависят от P09. Проверки проводятся вручную на `trust-test` по [BUILD](BUILD.md) на синтетических данных. G0–G9 остаются OPEN.
