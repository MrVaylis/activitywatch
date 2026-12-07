# Метрики, проверка и критерии выпуска

Первый выпуск — Windows x64 с чистой установкой и отдельным plaintext-профилем. Linux следует отдельным этапом. macOS вне scope. Целевой API `/api/v1`. Обязательны утверждённые семантические контракты P01–P08 и все 209 UI cases. P09 частично согласован. Численные бюджеты и оставшаяся обязательная матрица открыты. [Решения владельца](baseline/DECISIONS.md#уточнение-первого-windows-x64-выпуска)

## Q0. Правила evidence

Метрики разработаны в духе Data design-kpis: outcome (память, CPU, скорость пользовательского workflow), drivers (число процессов, wakeups, очереди, размер ответа/артефакта), guardrails (долговечность данных, совместимость, безопасность и UX). Цели — предварительные инженерные бюджеты, подлежащие фиксации после M0. В исходном анализе измерялись четыре процесса за 5 секунд: 62,9 МиБ суммарного Working Set, 83,7 МиБ Private Bytes, 0,62% CPU относительно одного логического процессора; 16 логических CPU. Это исторический короткий замер, не статистически надёжный baseline и не результат новой архитектуры. UI отдельно не измерялся. Сумма WS может повторно учитывать общие страницы; Private Bytes не эквивалент физической RAM.

Статусы проверок: `PLANNED`, `NOT_RUN`, `PASS`, `FAIL`, `BLOCKED`, `WAIVED` (только явно согласованное исключение с риском, owner и сроком). Не заменять NOT_RUN на PASS, не использовать успешную компиляцию как доказательство работы функции. Для каждого gate фиксировать SHA, дату/время, окружение, команду, exit code, журнал, fixture/hash, версии инструментов, результаты и отклонения. Результаты содержат только синтетические данные.

`OPEN` обозначает незакрытое решение о gate; `PARTIAL` — степень реализации этапа. Эти статусы независимы от результата отдельной проверки. Исторический PASS применяется только к проверенному SHA или артефакту; изменение pins требует проверки затронутого scope.

Evidence ledger: `requirement_id, case_id, gate_id, required|optional, platform, architecture, feature/profile, fixture_hash, source_sha, artifact_hash, command, exit_code, timestamp, environment, status, result_uri, owner, waiver_decision`. В M0 фиксировать обязательный denominator по case × platform × feature до запуска. PASS rate = число обязательных PASS / число обязательных cases; WAIVED, BLOCKED, FAIL, NOT_RUN не являются PASS. Снятие обязательности — отдельное решение владельца с причиной, изменением compatibility/risk/denominator и версией матрицы. P0/P1 нельзя снимать формальным waiver. Evidence привязано к конкретным SHA/артефактам; после изменения кандидата повторить затронутые cases. G9 принимает точно те же candidate artifact hashes, что G8.

## Q1. Outcome KPI и бюджеты

| Метрика | Определение / источник | Предварительная цель | Признак решения |
|---|---|---|---|
| Фоновая память | p95 суммы Private Bytes всех фоновых процессов и их собственных дочерних процессов на Windows; дополнительно WS/private WS; на Linux/macOS private memory из OS counters, отдельно PSS/footprint где доступны, не смешивать единицы | ≤45 МиБ Windows, stretch ≤30 МиБ, steady-state после прогрева; сравнение с длительным baseline | >45 МиБ — профилировать перед G8 |
| CPU | Δprocess CPU time / Δwall time / число логических CPU ×100%; отдельно % одного ядра и полная машина; p50/p95 и mean по сценарию | idle не хуже baseline, активность ≥25% снижение mean при неизменной функциональности, либо согласованный бюджет после M0 | превышение baseline — регрессия; пересмотр документировать |
| API latency | p95 elapsed клиентского запроса, одинаковые query/fixtures, cold и warm отдельно | Dashboard 7 дней ≤300 мс, 365 дней ≤2 с на утверждённом reference fixture | превышение — профилирование и оптимизация до gate |
| Startup | p95 wall time от запуска engine до готового API, отдельно agent ready | ≤1 с на локальном SSD | измерить холодный/тёплый запуск отдельно |
| Runtime process count | число собственных фоновых процессов в стандартной конфигурации, без открытого UI | 2 | лишние процессы должны иметь подтверждённую причину |
| UI responsiveness | p95 от действия до стабильного результата, клиентская обработка отдельно от API; browser trace: total blocking time (сумма max(0, duration−50ms) на интервале действия), число и max duration long tasks >50 мс | ≤1 с для 7-дневного dashboard на reference fixture, ≤3 с для 365 дней; снизить blocking time и число long tasks относительно baseline | slow traces, regressions и проблемы доступности блокируют G6/G8 по severity |
| Bundle/heap | сжатый JS+CSS первоначального route; private heap/renderer после 100 навигаций при одинаковых данных | первоначально ≤350 КиБ compressed как draft; отсутствие монотонного роста retained heap, ≤10% от прогретого состояния после стабилизации | сравнить с baseline, измерить split points |
| Durability | число отсутствующих подтверждённых durable мутаций (insert/heartbeat/update/delete/import/settings/stopwatch) после crash и restore; отдельные counts/age accepted-but-not-durable и ambiguous outcomes по ADR-003 | 0 loss и resurrection, явные limits/semantics accepted/ambiguous | любой подтверждённый loss или возврат удалённых данных — P0 |
| Устойчивость | 72 часа synthetic soak с нагрузкой; unintended restarts, slope памяти, ошибки | 0 незапланированных restart/panic; после прогрева без неконтролируемого роста, ≤10% устойчивого дрейфа private memory | P0/P1 при воспроизведении |
| Functional reliability | обязательные cases passed / required cases; отдельно known issues | 100% обязательных PASS; 0 известных P0/P1 | G8 не проходит при FAIL/BLOCKED/NOT_RUN обязательной проверки |

Бюджеты латентности привязать к фиксированным датасетам после M0; предложенные числа не подтверждены измерениями. Уменьшение CPU при baseline, близком к шуму измерения, оценивается вместе с абсолютным временем и интервалом неопределённости. Не снижать частоту/полноту сбора ради искусственного достижения KPI. Включённые дополнительные модули измеряются отдельно; renderer браузера/desktop — отдельно от фоновых процессов. Платформенные метрики не сравнивать между ОС без нормализации.

## Q2. Drivers и guardrails

| Driver | Как измерять | Ограничение/действие |
|---|---|---|
| Queue depth/bytes, wait | max/p95 на ingest/read/import, count overflow | фиксированные лимиты конфигурации, no silent drop; overload явный |
| DB I/O, WAL/checkpoint, page cache | SQLite stats, disk counters, cold/warm query plan | не снижать FULL/durability; лимит WAL/кэша через тестируемую политику |
| Wakeups, timer polls, threads | OS counters на одинаковом сценарии | минимизировать при сохранении точности; выявлять busy loops |
| API result bytes/row count | bytes и events per route, p95 latency | ограничение страниц/агрегация; точность результата обязательна |
| UI network/long tasks | browser trace, JS/CSS chunk sizes, DOM nodes | виртуализация, route splitting, отмена; не прятать ошибки или данные |
| Privacy/security | synthetic negative tests, audit dependency/capability/Origin | 0 утечек synthetic sensitive markers и critical/high security findings без исправления |

## Q3. Воспроизводимый протокол измерений

Эталон Windows x64 — локальная машина владельца. Измерения и приёмка используют артефакты с `trust-test` и отдельный синтетический профиль. Конфигурация машины и состояние нагрузки фиксируются в evidence до первого baseline.

1. Зафиксировать baseline SHA, candidate SHA, версии Rust/Bun/OS/browser, hardware, RAM, SSD, power plan, antivirus/background load, enabled watchers и конфигурацию. Отключать сбор только в изолированной синтетической среде, не изменять личную установку.
2. Создать seed-controlled наборы `small=100000`, `medium=1000000`, `large=10000000` events; в каждом зафиксировать бакеты, распределение периодов, типы и размеры payload, даты/DST, SHA-256. Baseline и candidate получают одинаковые независимые копии. Отдельные fixtures для empty, corrupt, migration, large import и privacy.
3. Замерять минимум: idle 30 мин после 5 мин прогрева, 30 мин scripted activity, 30 мин смены окон/AFK, burst ingest, параллельные query+ingest, импорт/экспорт, startup (≥100 повторов для p95 gate), dashboard/timeline (≥100 холодных и ≥300 прогретых запросов), 72h soak. Холодный — новый процесс/чистый application cache и зафиксированное состояние OS cache; прогретый — тот же предсказуемый cache priming и неизменный fixture. Не смешивать состояние дискового кеша; если очистка OS cache невозможна безопасно, описать ограничение. Длительности и числа повторов — предлагаемый протокол, корректировать с обоснованием по шуму и ресурсам. Меньшие выборки маркировать exploratory, не использовать как надёжный p95 gate без решения о методике.
4. Сэмплировать ресурсы каждую секунду с агрегированием по сценарию, учесть всё дерево собственных процессов. Повторить baseline/candidate минимум три раза в чередующемся порядке; сохранять сырые samples в CSV/JSON, отчёт с p50/p95/p99 (p99 только при достаточной выборке), median/mean, error counts, разбросом и размером выборки. Для gate указывать интервал неопределённости (например, bootstrap по независимым runs/запросам с учётом корреляции); при пограничном результате расширять выборку, фиксировать метод. Разделять warm/cold, UI open/closed, platform, fixture size. Не усреднять p95 разных workloads.
5. Проверить correctness на тех же данных до анализа ускорения: parity ответов, count/semantic hash, отсутствие lost/duplicate confirmed events, privacy controls. При ухудшении correctness не признавать выигрыш. Не запускать больше согласованного числа workers, ставить timeout, завершать тестовые процессы.
6. Сравнивать оптимизации по одному фактору: event-driven/polling, queue, SQLite indexes/cache, query aggregation, response size, release profile opt-level/LTO/codegen-units, allocator, bundle split. Сохранять результат отрицательного эксперимента; изменения включать только после измеряемого выигрыша и прохождения guardrails.

### Матрица нагрузки для утверждения в M0

| Сценарий | Fixture/config | Покрытие |
|---|---|---|
| Idle, scripted activity, startup | стандартные модули; UI closed; дополнительно optional modules отдельным run | каждая заявленная desktop OS/architecture; главный числовой baseline на Windows reference hardware |
| Query/ingest, import/export | small/medium/large; cold/warm; concurrency/rates и payload sizes закрепить до измерений | все supported engine targets, полный сравнительный benchmark на reference hardware; SQLCipher отдельно |
| UI | small/medium/large; browser and optional WebView, 100 повторных навигаций | Chromium/Firefox/WebKit + заявленные native WebViews, отдельно memory/cpu renderer |
| Soak | medium/large по утверждённому deterministic workload; фиксированная частота heartbeat, query burst, idle/resume, background/optional enabled и disabled; 72h на каждой поддерживаемой desktop OS либо отдельное решение владельца о release scope | 0 crash/restart/panic/data loss; явные ожидаемые fault errors учитываются отдельно; memory drift ≤10% после прогрева, без неконтролируемого роста |

M0 фиксирует точные частоты, concurrency, наборы и повторения, допустимый error budget по сценариям, отдельно обязательные платформы и доступные машины. Отсутствующая обязательная платформа даёт BLOCKED/NOT_RUN, не PASS. Предварительные бюджеты становятся gate только после утверждения matrix и baseline. Для recoverable cutover faults отдельно измерять RPO/RTO по A4.1.

## Q4. Матрица проверок

| Gate | Обязательные проверки | Evidence при реализации |
|---|---|---|
| G0 | инвентарь, fixtures, baseline, известные расхождения | manifest + hashes + CSV + golden outputs |
| G1 | dependency graph, paths, config precedence, licence, platform portability | `cargo metadata --locked`, path tests, source audit |
| G2 | unit/property, parity, backup/restore нового plaintext-профиля с WAL, изоляция от legacy, единственный writer, fault injection каждой мутации, concurrency, durable ACK для `insert`/`heartbeat` | Rust tests, `PRAGMA integrity_check`, manifest/semantic hash, crash log |
| G3 | target v1 route/method/status/error contract, P01–P08 semantics, legacy scope classification, CORS/Origin, malformed/overload/retry, static routing | contract suite + fixture traces, HTTP matrix |
| G4 | AFK/window/input aggregate, permissions/opt-in, privacy, sleep/resume, OS session, delivery | synthetic replay + добровольный platform smoke |
| G5 | process lifecycle, tray/CLI, single-instance, autostart, shutdown, memory/CPU | process samples, smoke logs, runtime manifest |
| G6 | all 209 UI cases traced and accepted on applicable target, Svelte types/unit/Playwright/axe, visual and keyboard, all routes, E2E races, offline/cache, timezone | browser traces/screenshots, test report, bundle manifest |
| G7 | notify/sync/Tauri feature disabled/enabled, recovery, conflict, WebView, research edition | per-feature tests and packaging evidence |
| G8 | точный native-only package, architecture/ABI, clean install и uninstall с сохранением данных, изоляция профилей, backup/restore собственного профиля, signed manifest, 72h, load/security | artifact hashes/signature, SBOM, profile manifest, installer logs, soak CSV, independent review |
| G9 | actual install of same candidate artifact hash and owner acceptance, recovery preparedness | installed version/hash, anonymized smoke evidence, signed-off checklist |

G2 и G8 приведены для первого Windows x64 выпуска. Миграция legacy-профиля, SQLCipher и обратный перенос новых записей в legacy исключены из обязательной матрицы этого выпуска по [решению владельца](baseline/DECISIONS.md#уточнение-первого-windows-x64-выпуска).

Команды-предложения для будущей реализации (точные имена scripts/targets фиксировать в M1): `cargo fmt --all -- --check`, `cargo clippy --workspace --all-targets --locked -- -D warnings`, `cargo test --workspace --locked` с ограничением jobs/test threads, `bun install --frozen-lockfile`, `bun run check`, `bun run test`, `bun run build`, Playwright с ограниченными workers и сохранением отчётов; текущие `scripts/tests/query_parity/` и packaging tests запускать в отдельном тестовом окружении. Сборка и проверки, требующие сборки, выполняются вручную на `trust-test` по [BUILD.md](BUILD.md). Команды не запускались для этого документа. OS-specific features проверяются по соответствующим платформам, а не безусловным all-features на одной ОС.

## Q5. Severity и решение о выпуске

- P0 — потеря/повреждение данных, утечка, критический сбой/невозможность запуска или восстановления. Выпуск блокируется.
- P1 — нарушение обязательного контракта, системный crash, отсутствие ключевого workflow, серьёзная регрессия ресурсов/доступности или неподтверждённый обязательный platform gate. Выпуск блокируется.
- P2 — ограниченный дефект с обходом, не нарушающий обязательный контракт. Только документированное решение владельца, issue и план исправления.
- P3 — косметика и некритичные улучшения; backlog.

Проверка release должна отличать `CODE_READY`, `TEST_READY`, `RELEASE_CANDIDATE`, `LIVE_ACCEPTED` и `RELEASE_NO_GO`. Не объявлять отсутствие любых будущих багов. Фиксировать scope и дату known-issue review. Mandatory privacy/data/API проверки не отменяются ради достижения оптимизации. Изменение целевой платформы, публичного контракта или обязательной функции требует решения владельца.
