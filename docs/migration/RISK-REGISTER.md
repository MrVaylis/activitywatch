# Реестр рисков миграции

Вероятность и impact до M0 качественные оценки. P0/P1 — блокирующие риски выпуска по [QUALITY-GATES.md](QUALITY-GATES.md). Владелец указан ролью, а не назначенным человеком; назначение конкретных исполнителей в начале реализации. Наличие риска не означает, что соответствующий дефект воспроизведён.

| ID | Риск | Приоритет | Признак обнаружения | Мера и условие закрытия | Owner / gate |
|---|---|---|---|---|---|
| R01 | Расхождение SQLite/heartbeat, потеря durable данных или состояния профиля | P0 | mismatch golden/semantic hash, missing committed mutation/settings/privacy/device identity | полный profile manifest, backup/restore, SQLCipher, parity, crash до/после commit и retry, no loss/resurrection | data / G2 |
| R02 | Пустая БД из-за неверного default или отключённого диска | P0 | resolution mismatch, неожиданный новый профиль | общий резолвер, fail closed, тесты ACL/volume/rollback | config / G1,G2 |
| R03 | Rollback на устаревшую копию после новых записей | P0 | newer mutations отсутствуют в restore или удалённое восстановлено | A4.1, single-writer transition, reverse migration или утверждённый fail-forward, RPO/RTO и fault rehearsal после новых insert/update/delete/settings | data / G8,G9 |
| R04 | Rust Git dependencies используют upstream вместо форков | P1 | graph/lock содержит неожиданный URL/revision | pinned workspace graph, ручной dependency audit, source manifest | integration / G1 |
| R05 | Неограниченная очередь или panic при disconnect | P1 | unbounded queue, response send failure, growth/panic | quotas/backpressure, safe cancellation, stress/fault tests | backend / G2,G3 |
| R06 | Нарушение API совместимости при Rocket→Axum | P1 | legacy client failing, diff status/body/error | route-by-route golden contracts, внешние fixtures, параллельная проверка | backend / G3 |
| R07 | Обновление с чужого канала или смешанные UI/API | P1 | wrong updater URL, mismatch manifest | собственный подписанный канал, release asset verification, rollback | release / G8 |
| R08 | Неверные AFK/window intervals после lock/sleep/DST | P1 | replay parity mismatch | lifecycle adapter, controlled fixture, voluntary live smoke | collectors / G4 |
| R09 | Сбор вне согласованного scope/приватности | P0 | negative tests сохраняют sensitive marker, opt-out не останавливает, migration теряет privacy state | явный opt-in, pause, redaction before persistence, aggregate-only input, permissions, запуск только после полного manifest | privacy / G2,G4,G7 |
| R10 | Платформенная фрагментация X11/Wayland/macOS | P1 | unsupported compositor, revoked permission, no smoke | capability matrix, visible degraded status, platform-specific testing | collectors / G4 |
| R11 | Web UI race/stale data или некорректная агрегация | P1 | latest date/filter не совпадает, wrong totals | typed API, abort/guard, fixture-based parity, E2E | frontend / G6 |
| R12 | Белый экран при refresh/asset miss/upgrade | P1 | browser console, wrong fallback, stale cache | manifest, correct API/assets 404, deep link/E2E, fail-closed release | frontend+release / G6,G8 |
| R13 | Рост CPU/памяти либо оптимизация ценой точности | P1 | превышение Q1, false parity | воспроизводимый baseline, профилирование, guardrails, soak | performance / G5,G8 |
| R14 | Блокировка Tokio синхронным SQLite/query | P1 | latency tail/worker stalls | bounded workers, deadlines, load and concurrency tests | backend / G2,G3 |
| R15 | Второй writer / запуск дублированного engine | P0 | conflict lock, inconsistent storage, alias/junction связывает разные profiles | physical DB identity, authoritative source, проверка stale lock и coexistence legacy/candidate, lifecycle/shutdown/transfer tests | runtime / G1,G5,G7,G8 |
| R16 | Неучтённый экран, CLI, research edition или внешний watcher | P1 | нет записи в compatibility matrix | M0 inventory, all mandatory cases mapped and checked | product / G0,G6,G7 |
| R17 | Нарушение лицензий и утрата истории при консолидации | P1 | missing notice/source ref | manifest, ADR, сохранить refs, SBOM/notice | integration / G1,G8 |
| R18 | Локальный HTTP раскрывает личную историю | P0 | negative Host/Origin/CORS test или remote leak | default loopback, explicit opt-in access, auth, transport and body limits | security / G3,G8 |
| R19 | Неверная архитектура пакета, ABI или подпись | P1 | installer failure, unsigned artifact | существующие package gates, multi-platform install and verify | release / G8 |
| R20 | Неполная доказательная база (нет доступа к ОС/бенчмаркам) | P1 | mandatory NOT_RUN/BLOCKED | выделить доступные машины, сохранить evidence, блокировать заявленный release scope | verification / G8,G9 |
| R21 | Шифрованная БД/backup незаметно становится plaintext | P0 | wrong/missing key приводит к пустой или plaintext БД, encrypted restore fails | SQLCipher feature matrix, deny plaintext fallback, encrypted backup/restore, signed package inventory | data / G1,G2,G8 |

## Процедура работы с рисками

Для каждого Rxx при реализации хранить статус OPEN/MITIGATED/CLOSED, issue, ответственную роль, признак, evidence с SHA, остаточный риск и gate decision. Владелец gate проверяет evidence перед сменой статуса. Нельзя закрывать риск по одной декларации о реализации. Изменение severity обосновывается фактическим impact; P0/P1 не обходятся формальным waiver.

## ADR, необходимые до реализации критических переходов

| ID | Решение | До gate |
|---|---|---|
| ADR-001 | стратегия консолидации и история сабмодулей | G1 |
| ADR-002 | единый config/paths precedence, schema/version и migration | G1 |
| ADR-003 | acknowledgement/durability, queue limits и retry/idempotency | G2 |
| ADR-004 | HTTP compatibility, Host/Origin/CORS и remote access | G3 |
| ADR-005 | процессная модель, platform adapters, privacy scope | G4/G5 |
| ADR-006 | статическая Web UI поставка, кеш и контракты типов | G6 |
| ADR-007 | signed release, updater и cutover/rollback | G8 |

Шаблон ADR: контекст → варианты → решение → consequences → contract/tests → rollback → evidence → статус. Решения по каждому ADR фиксируются по мере реализации; этот перечень не подменяет проведённый review.
