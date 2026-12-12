# 06 · Матрица обязательных проверок Windows x64

Редакция 1, 12.12.2026. Срез [abac358](https://github.com/MrVaylis/activitywatch/commit/abac3588ffb00de5c3b3b353565d72cb8fbfd0c7), aw-server-rust 718d844. **G0–G3 OPEN, RELEASE_NO_GO.** Это план и реестр требований. Результатов исполнения на кандидате ещё нет. Объём сверх [решений владельца](baseline/DECISIONS.md) предложен для согласования. [Бюджеты, открытые вопросы и расхождения](VERIFICATION-DECISIONS.md).

Из корня `python -X utf8 -B scripts/migration/check_verification_matrix.py` сверяет инвентарь. С `--list-cases` выдаёт полную объединённую таблицу JSON, включая отдельные строки 18 классов состояния профиля, HTTP baseline, DSL, известных отказов, каждой комбинации мутации и сбоя и всех UI cases. Скрипт читает локальные исходники и требует инициализированных сабмодулей. Он не запускает приложения. Изменения поверх среза требуют сверки с источниками. Проверка структуры не доказывает правильность oracle. Для полной сверки требуются также параллельные исходники 01 с маршрутами архивов. Правки исходных таблиц UI и DECISIONS, cases.json или known_failures.txt потребуют повторной сверки и обновления SHA-256 в отдельной проверке 06. Хеши нормализуют CRLF в LF.

## Как читать таблицы

- Владелец указан по роли. DATA отвечает за datastore и восстановление, API за Engine, QUERY за DSL, PRIV за приватность, BUILD за поставку, PERF за измерения, QA за протокол, NATIVE за Windows и Agent, UI за WebUI, OWNER за решения. Совместные роли разделены знаком +. Персональные назначения открыты.
- Все наборы синтетические. Для каждой строки создавать независимую копию, фиксировать seed, часы, зону, SHA-256 и параметры. Два новых plaintext-профиля A и B с разными ID, одинаковыми именами бакетов и разными маркерами. Повторять отдельно Standard и Research с разрешёнными полями или ожидаемым запретом. Старую схему представляют только изолированные контрольные данные для проверки отсутствия доступа. Реальные профили исключены.
- «Доказательство» задаёт требуемый артефакт будущего запуска. NOT_RUN означает отсутствие приёмочного прогона на данном кандидате. BLOCKED означает нерешённый вопрос из [реестра](VERIFICATION-DECISIONS.md). При неполном наборе не выставлять PASS. Экспериментальные прогоны, исторические MATCH, XFAIL и наличие обработчика не засчитывать.
- Каждую строку развернуть до запуска по вариантам внутри неё, применимым профилям, режимам и операциям. Отдельно записать в [Q0 ledger](QUALITY-GATES.md) requirement_id, case_id с суффиксом варианта, gate_id, required/optional, platform, architecture, feature/profile, fixture_hash, source_sha и gitlinks, artifact_hash, command, exit_code, timestamp, environment с версиями, status, result_uri, owner, waiver_decision. Хранить очищенные логи, ожидаемый и наблюдаемый результаты и хеши вне Git. Обязательные PASS делить на все обязательные варианты утверждённой версии. Число строк плана само по себе этого знаменателя не задаёт.
- При потере подтверждённых данных, смешении профилей, повторной доставке или несовпадении подписи остановить продвижение, сохранить синтетическую копию и очищенную трассу. Восстановление только в пустой каталог. Смена хеша требует повторной проверки затронутых строк. Сборка по [BUILD](BUILD.md) отдельно от приёмки.

## Контракты и состояние профиля

P01–P08 утверждены в [DECISIONS](baseline/DECISIONS.md), P09 частично. D01–D09 ниже относятся к [API](baseline/API.md), а идентификаторы manifest P01–P18 внутри [PROFILE](baseline/PROFILE.md) имеют самостоятельное значение. ADR здесь обозначают открытые решения [RISK-REGISTER](RISK-REGISTER.md), включая зависимости последующих gates.

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| P01 | G3 | API | D01 ключи, бакет и маркер | PUT, GET log, POST без ключа, POST null, DELETE, GET/list | Метаданные видны, лог ограничен и очищен, без ключа ошибка, null удаляет как DELETE, false сохраняется при допустимом типе | Статусы, JSON до и после | NOT_RUN |
| P02 | G3 | API+DATA | D02 новые и повторные ID | Сопоставить ACK create/duplicate/delete, insert, import и settings с P02 и чтением после restart | В поддерживаемом legacy точная форма P02 включая 304 без тела и bulk 200 [], в v1 проверяемые ID и квитанции, отсутствие ресурса явно различимо | Wire diff и журнал commit | NOT_RUN |
| P03 | G3 | PRIV | D03/D04 non-testing с auth | Для каждой мутации менять Host, Origin, ключ и preflight, для удаления force | Отказ до записи, разрешённый запрос проходит, destructive delete только с явным подтверждением | HTTP и хеш состояния | NOT_RUN |
| P04 | G3 | API | D04/D08 object, массив, mixed bulk | Прочесть результат одиночной и групповой вставки, испортить тип, limit, pulsetime и последнее событие | Валидные формы согласованы с адаптером, невалидные отклонены целиком, ошибки синтаксиса и схемы различены в oracle | Запрос, код ошибки, count | NOT_RUN |
| P05 | G3 | QUERY | D05 corpus и периоды | Выполнить все строки DSL и полный query_parity, включая heartbeat и инварианты | Семантика, порядок, ошибки и пределы согласованы, каждое отличие разобрано отдельно | Golden, diff, отчёт XFAIL/XPASS | NOT_RUN |
| P06 | G2 | DATA+API | D06 map нескольких бакетов и multipart legacy | Импортировать, повторить, оборвать и испортить конец, сменить metadata при том же ID | В согласованной границе всё или ничего, конфликт явный, commit до ACK, multipart классифицирован отдельно | Manifest до/после, receipt и restart | NOT_RUN |
| P07 | G3 | API+DATA | D07/D08 пустые и полные бакеты, Rocket IDs | Сверить portable JSON, CSV, повторный импорт и отдельный полный backup | Map с совпадающими ключами, legacy portable без event ID, физическая идентичность в backup, корректные имена и кодировки | Схема, заголовки, два semantic diff | NOT_RUN |
| P08 | G2 | DATA | D08 DST, равные instant, ±offset, 1 нс, null | Сравнить порядок, AFK и merge, ID, точность и дополнительные поля после restart | UTC instant и наносекунды сохранены, legacy +00:00 и name:null проверены отдельно, потери полей видны | Wire и канонические tuples | NOT_RUN |
| P09 | G2 | NATIVE+DATA | D09 A/B рядом с legacy | Чистая установка, ошибка discovery, параллельный запуск, insert и heartbeat с crash | Отдельная SQLite, legacy неизменна, один writer на профиль, успех только после commit | Пути, lock, журнал ACK и recovery | NOT_RUN |
| ADR-002 | G1 | OWNER+NATIVE | Профили, CLI/env/config и aliases | Утвердить precedence, физическое владение, версию manifest и допускаемые схемы | Для каждой комбинации однозначный root или отказ до записи, известен владелец каждого объекта | Подписанное решение и таблица путей | BLOCKED |
| ADR-003 | G2 | OWNER+DATA | Каждая операция W и каждый сбой F | Утвердить состояния ACK, scope ID, retention, retry horizon, конфликт, очередь и границу импорта | Определены rejected, filtered/no-op, accepted, committed, ambiguous, способ сверки после сбоя и предел повторов | Версия контракта и диаграмма переходов | BLOCKED |
| ADR-007 | G8 | OWNER+BUILD | Новый профиль, installer и portable | Утвердить подпись, канал обновлений, фазовый журнал, остановку и восстановление после новых записей | Для каждого перехода определён безопасный restart, сохранены подтверждённые изменения, согласованы RPO/RTO | Решение, хеш, rehearsal и таймер | BLOCKED |
| G1-GRAPH | G1 | BUILD | Чистый checkout и gitlinks, Standard/Research | Сопоставить locked graph, toolchain, PE imports, лицензии и SBOM, проверить повторяемость двух сборок | Нет необъяснённых зависимостей или различий, в базе только Engine и Agent из исполняемых модулей | Pins, metadata, манифесты и хеши | NOT_RUN |
| G1-PATH | G1 | NATIVE | Default, named, testing, Unicode, custom root, stale lock | Варьировать приоритеты, отсутствующий том, совпадение физических путей, запрет записи | Нет fallback в реальный или legacy root, ошибка явна, второй writer отвергнут | Resolved paths и diff каталогов | NOT_RUN |
| G1-AUDIT | G1 | BUILD+PRIV | Оба графа зависимостей, целевой Windows x64 | Проверить происхождение, лицензии, совместимость ABI, политику сборки и отчёты безопасности | Источники и права подтверждены, нет неустранённых critical/high, ошибки проверки не скрыты | Версии инструментов, отчёты и решения | NOT_RUN |
| G2-STATE | G2 | DATA | PROFILE §3 P01–P18 present/absent/unknown | Для каждого объекта записать schema, ownership, digest и recovery, сверить до/после открытия | Свой профиль читаем, чужие и legacy данные не меняются, неизвестная схема без неявного преобразования | Пообъектный manifest | NOT_RUN |
| G2-WAL | G2 | DATA | WAL с незачекпоинченными записями, два writer и reader | Проверить эффективные PRAGMA, конкуренцию, checkpoint, shutdown и принудительный restart | WAL/FULL, один writer, согласованное чтение, подтверждения и данные совпадают | PRAGMA, lock trace, размеры WAL, integrity_check=ok | NOT_RUN |
| G2-RESTORE | G2 | DATA | Снимок с удалениями, настройками, таймерами, очередью и receipts | Создать согласованный backup, прервать копирование, испортить manifest, восстановить в новый root и проверить отказ поверх занятого | Исходник цел, повреждение отклонено, в полной копии совпадают ID, права, границы, порядок, хеши и receipts | Backup manifest, integrity_check, RPO/RTO | NOT_RUN |
| G2-FAULT | G2 | DATA | Синтетические копии до/после commit | Разделить crash процесса, ОС, потерю питания и носителя, прервать каждую фазу восстановления | Нет ложного ACK или возврата удалений, фактическое окно потери по каждой модели явно измерено | Fault timeline и независимое чтение | NOT_RUN |
| G2-PROP | G2 | DATA | Seed, произвольные JSON, дубли, DST и пересечения | Unit и property серии операций сравнить с независимой моделью и минимизировать контрпример | Все префиксы после подтверждения эквивалентны модели, кэш не возвращает старые данные | Seed, последовательность, diff | NOT_RUN |
| G2-RESEARCH | G2 | PRIV+DATA | Два запроса, один request_id, смена типа или пересоздание бакета | Барьер между проверкой и записью, оба порядка для insert, heartbeat, CAS, import и metadata, повтор после restart | Политика фактического бакета соблюдена или отказ без данных и новой квитанции, уже подтверждённый повтор узнаваем | Трасса барьера, ревизии, данные и receipt | NOT_RUN |
| G2-ARCHIVE | G2 | DATA+PRIV | 4095/4096/4097/100000 событий, крупные поля, несколько бакетов | Проверить малый JSON, части одного снимка, конкурентную запись, отмену, TTL, повтор, смену профиля, подмену и плохой хвост | Нет смешения или дублей, все части Research проверены до выдачи, единая замена приложений, отказ без частичного успеха | Count, UTC/ns, semantic hash, пик RAM, время снимка и блокировки writer | NOT_RUN |

## Мутации и сбои

Строка W задаёт успешный контроль. У каждой W есть отдельные подслучаи W × F с тем же владельцем и gate. Для каждого брать чистую копию, ставить управляемый барьер до и после фиксации, сохранять порядок request, enqueue, commit, ACK и restart, сверять состояние независимым читателем. При F проверять эффект W только в подтверждённой ветви. Для локальных операций эквивалент commit — устойчивая запись состояния, ACK — наблюдаемый результат для инициатора, ID — идентификатор операции или поколения. Если механизма нет, фиксировать пробел или неоднозначность. Внешняя доставка и локальная запись проверяются отдельно. Не приписывать всем операциям HTTP receipt.

Источники — [writer](../../aw-server-rust/aw-datastore/src/worker.rs), [Engine](../../apps/aw-engine/src/lib.rs), [мутации v1](../../apps/aw-engine/src/v1_mutations.rs), [M6](../../apps/aw-engine/src/m6.rs), [клиент секундомера](../../webui/src/lib/api/native-m6.ts) и PROFILE §§5–6. Каждая запись с request_id проверяется вместе с его областью видимости, fingerprint и чтением старой квитанции после restart. Для CAS проверять исходное событие целиком.

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| W-CreateBucket | G2 | DATA | Новый ID и metadata | POST с request_id, повторить с другой metadata | Один бакет, прежняя квитанция или явный конфликт | Bucket и receipt | NOT_RUN |
| W-create-plain | G2 | API | Тот же ID без request_id | Повторить POST с той же и иной metadata | Тот же BucketResponse либо 409, без вымышленной квитанции | JSON и count | NOT_RUN |
| W-UpdateBucket | G2 | DATA | Бакет с историей | PUT и GET, сменить тип | Согласованные metadata либо явный отказ без потери истории | Metadata и hash событий | NOT_RUN |
| W-DeleteBucket | G2 | DATA | Бакет с очередью | Удалить с force=1, воспроизвести старую доставку | Нет каскадных остатков или неявного воскрешения | List и tombstone/readback | NOT_RUN |
| W-Events | G2 | DATA | Один элемент | Вставить через events и прочесть по ID | Один устойчивый ID, ACK после commit | ID и время commit | NOT_RUN |
| W-bulk | G2 | DATA | Массив, равные payload, mixed | Вставить и сопоставить все позиции | Все разрешённые ID либо атомарный отказ, нет дедупликации по payload | Массив ID и count | NOT_RUN |
| W-Heartbeat | G2 | DATA | Первый pulse и изменённые data | Послать в пустой бакет и за границей окна | Новая запись по правилу pulse, успех после commit | ID и интервалы | NOT_RUN |
| W-merge | G2 | DATA | Равные data и граница ±1 нс | Продлить, повторить, поменять порядок pulse и AFK | Merge и duration по oracle, старый повтор не продлевает дважды | Хронология и receipt | NOT_RUN |
| W-UpdateEvent | G2 | DATA | ID в A и чужой ID | PUT без условия, проверить соседний бакет | Меняется только адресованная запись, ID стабилен | Оба бакета | NOT_RUN |
| W-CompareAndUpdateEvent | G2 | DATA | expected_event и правка в 1 нс | PUT со свежим и устаревшим значением | Одно обновление либо 409 event_conflict | Before/after и receipt | NOT_RUN |
| W-DeleteEvents | G2 | DATA | Один ID с heartbeat | DELETE без CAS с force=1 | Удалён точный ID, кеш очищен, GET 404 | Count и GET | NOT_RUN |
| W-delete-many | G2 | DATA | 1/128/129 ID, пропуск, повтор | POST events/delete с force=1 | Только заявленные ID, превышение лимита без частичного удаления | ID до/после и ошибка | NOT_RUN |
| W-CompareAndDeleteEvent | G2 | DATA | Изменённый expected_event | DELETE с CAS и force=1 | Устаревший снимок даёт 409, актуальный удалён один раз | GET и конфликт | NOT_RUN |
| W-DurableImport | G2 | DATA | JSON map, явные ID и без ID | Импортировать несколько бакетов и сравнить квитанцию | Точный mapping ID, при ошибке хвоста нет записей | Import receipt и полный hash | NOT_RUN |
| W-multipart | G3 | API | Legacy multipart обеих реализаций | Проверить поля и конфликт, повторить через выбранный адаптер | Подтверждённая форма атомарна, неподдерживаемая отклонена явно | MIME и manifest | NOT_RUN |
| W-parts | G2 | DATA | Многочастный набор | Прервать между частями и перед финальной фиксацией | До commit нет записей, после commit повтор файла возвращает прежнюю квитанцию без дублей | Журнал частей и digest | NOT_RUN |
| W-DurableSettingWrite | G2 | DATA | webui.appearance, aw-notify.enabled | POST допустимого значения и false для bool | GET и list отражают согласованное значение | JSON и receipt | NOT_RUN |
| W-setting-null | G2 | DATA | Существующее значение | POST value null | Ключ удалён, GET отсутствует | GET/list и receipt | NOT_RUN |
| W-setting-delete | G2 | DATA | Существующий и отсутствующий ключ | DELETE и повтор | Нет восстановления старого значения | GET/list и receipt | NOT_RUN |
| W-m6-categories | G2 | UI+DATA | Две вкладки и A/B | Сохранить правила, скрыть и вернуть слово, сбросить всё | Сохранены порядок и слова после reload, конфликт revision явный, B неизменён | Две ревизии и receipt | NOT_RUN |
| W-m6-views | G2 | UI+DATA | Два порядка views | Сохранить и повторить с устаревшей ревизией | Нет потерянного обновления | Views и receipt | NOT_RUN |
| W-m6-alerts | G2 | UI+DATA | Два правила alerts | Изменить и восстановить после reload | Сохранён полный набор одной ревизии | Alerts и receipt | NOT_RUN |
| W-m6-preferences | G2 | UI+DATA | Разные preferences A/B | Сменить активный профиль во время записи | Видны только настройки выбранного профиля | Два GET и receipt | NOT_RUN |
| W-m6-privacy | G2 | PRIV+DATA | Drop, redact, сбой зеркала | Записать privacy, сразу insert и heartbeat | Правило и зеркало атомарны, фильтрация или no-op явно учтены, rollback восстанавливает политику | Очищенный diff и receipt | NOT_RUN |
| W-timer-start | G2 | UI+DATA | Пустой general.stopwatch | Создать бакет и начать таймер, прервать между шагами | Один начатый интервал либо явное состояние незавершённого шага | ID шагов и GET | NOT_RUN |
| W-timer-stop | G2 | UI+DATA | Действующий таймер | Завершить через CAS | Одна точная duration_ns | Event и receipt | NOT_RUN |
| W-timer-edit | G2 | UI+DATA | Таймер с тегами | Изменить label и tags через CAS | Время и ID прежние, правка одна | Event и receipt | NOT_RUN |
| W-timer-delete | G2 | UI+DATA | Таймер с историей | Удалить через CAS | Остальные интервалы не затронуты | Список и receipt | NOT_RUN |
| W-timer-pulse | G2 | DATA | general.stopwatch heartbeat | Проверить поддерживаемую форму обновления и отказ | Нет двойного продления или скрытого изменения при отказе | Границы после restart | NOT_RUN |
| W-DurableSyncPublication | G2 | DATA | Replica и устаревшая base revision | Опубликовать снимок в целевой профиль | Одна ревизия либо конфликт, Research запрещает публикацию | Generation, scope и receipt | NOT_RUN |
| W-enqueue | G4 | NATIVE | 256 пакетов и 16 МиБ, ±1 | Сохранить очередь и переполнить | Порядок устойчив, перегрузка явна | Размер и журнал очереди | NOT_RUN |
| W-dequeue | G4 | NATIVE | Доставка и отзыв согласия | Подтвердить или потерять ACK, повторить после согласия | Удаление только подтверждённого, запрещённое не отправлено | Offset и серверные ID | NOT_RUN |
| W-pull | G7 | DATA | Удаления и конфликт peer | Принять поколение | Нет возврата удалений или ложного подтверждения | Manifest и cursor | NOT_RUN |
| W-push | G7 | DATA | Изменённые ACL и peer | Отправить поколение | Отказ явный, локальный отчёт не доказывает удалённый ACK | Оба журнала | NOT_RUN |
| W-stage | G7 | DATA | Неполная staging-копия | Зафиксировать manifest и переключить поколение | Активна только проверенная версия | Digest поколений | NOT_RUN |
| W-lease | G7 | NATIVE | Истёкшая lease и DST | Обновить lease конкурентно | Один действующий владелец | Lease и время | NOT_RUN |
| W-notify | G7 | NATIVE | DND, DST и 4096 записей | Разделить отправку и фиксацию delivery | Нет слепого повтора неоднозначной отправки | Счётчик и receipt | NOT_RUN |
| W-config | G5 | NATIVE | Настройки A/B | Записать конфигурацию | Предыдущая версия доступна при отказе | Два digest | NOT_RUN |
| W-module | G5 | NATIVE | Отключённый модуль | Переключить desired/effective | Явная ошибка или ожидаемое состояние без лишнего процесса | Список процессов и intent | NOT_RUN |
| W-autostart | G5 | NATIVE | Тестовый сеанс Windows | Изменить согласованный автозапуск | Эффект ОС соответствует сохранённому намерению либо явный отказ | Состояние после входа | NOT_RUN |
| W-profile | G5 | NATIVE | A/B и отложенные записи | Сменить профиль во время доставки | Старая очередь не пишет в B | Журнал ID профилей | NOT_RUN |
| W-backup | G2 | DATA | Активный WAL | Зафиксировать снимок и manifest | Неполная копия не объявлена готовой | Хеши и фазы | NOT_RUN |
| W-restore | G2 | DATA | Новый и занятый каталоги | Восстановить проверенный снимок | Новый root целостен, занятый не изменён | Integrity и хеши | NOT_RUN |

Дополнительные команды writer из PROFILE §5 проверяются только на синтетических копиях. Для legacy установить фактический момент commit, зафиксировать несовместимости, подтвердить отсутствие неявного запуска преобразований в новом профиле. Это не требование переноса старых профилей. Для общих CreateBucket, DeleteBucket, Heartbeat дополнительно сравнить обычный и durable пути соответствующих W. DurableWrite покрывают девять вариантов DurableMutation, ImportArchive соответствует W-parts. Экспорт проверяется по P07 и H-EXPORT, FilterEvents, RefreshPrivacyFilter, ReloadBuckets и query не образуют самостоятельного durable ACK. Для сессий без сохранения после restart допустимо явное истечение с безопасным началом заново.

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| W-InitializeDurable | G2 | DATA | Новый и непригодный root | Открыть writer повторно | WAL/FULL подтверждены либо явный отказ без повреждения | Журнал writer и readback | NOT_RUN |
| W-InsertEvents | G2 | DATA | Legacy single, batch, POST с ID | Различить вставку и замену, проверить владельца ID | Сохранены границы бакета и явная классификация accepted до commit | Журнал writer и readback | NOT_RUN |
| W-DeleteEventsById | G2 | DATA | Legacy один и несколько ID | Удалить с последующим flush | Удалены только назначенные записи, прежний ACK проверен отдельно | Журнал writer и readback | NOT_RUN |
| W-SetKeyValue | G2 | DATA | Типизированный JSON и фильтр | Сменить значение до flush | Видимость в памяти и на диске различена, rollback восстановил фильтр | Журнал writer и readback | NOT_RUN |
| W-SetKeyValueAndCommit | G2 | DATA | Значение и предыдущая версия | Записать с фиксацией | После успеха значение читается после restart | Журнал writer и readback | NOT_RUN |
| W-SetJsonFieldAndCommit | G2 | DATA | Два поля одного объекта | Обновить поля конкурентно | Одно поле не затирает несвязанное, чтение и запись атомарны | Журнал writer и readback | NOT_RUN |
| W-DeleteKeyValue | G2 | DATA | Ключ и privacy mirror | Удалить и обновить фильтр | После фиксации нет ключа, недопустимое изменение зеркала отклонено | Журнал writer и readback | NOT_RUN |
| W-RenameBucket | G2 | DATA | Два ID и конфликт назначения | Переименовать и сверить привязки | Сохранена идентичность событий, нет подмены соседнего бакета | Журнал writer и readback | NOT_RUN |
| W-MigrateHostname | G2 | DATA | Копия с несколькими hostname | Сверить отображение ID, прервать между бакетами | Частичный результат обнаружим, повтор контролируем, исходная копия цела | Журнал writer и readback | NOT_RUN |
| W-MigrateTestBucketNames | G2 | DATA | Тестовые имена, повтор и коллизия | Проверить нулевой и ненулевой результат | Нет двойного переноса, частичная ошибка различима | Журнал writer и readback | NOT_RUN |
| W-ForceCommit | G2 | DATA | Очередь принятых операций | Принудительно зафиксировать и перечитать | Успешный flush подтверждён независимым чтением, ошибка явна | Журнал writer и readback | NOT_RUN |
| W-Close | G2 | DATA | Заполненный WAL и открытый reader | Закрыть с drain и открыть повторно | Подтверждённое сохранено, исход checkpoint измерен отдельно | Журнал writer и readback | NOT_RUN |

Условия F наследуют gate и владельца W. Их доказательство дополняет артефакт W.

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| F-denied | W | W | Нет права на запись | Отказать при записи данных и отдельно receipt | Нет нового эффекта или подтверждения | Ошибка и diff | NOT_RUN |
| F-full | W | W | Исчерпан лимит тома | Вызвать отказ записи и commit | Нет ложного успеха или половины транзакции | Ошибка и integrity | NOT_RUN |
| F-before | W | W | Неподтверждённая операция | Остановить процесс перед commit | Нет видимой незавершённой записи, accepted учтены отдельно | Лог restart и readback | NOT_RUN |
| F-after | W | W | Commit завершён | Остановить до ответа | Эффект устойчив, исход сначала ambiguous, доступна сверка | Время и независимое чтение | NOT_RUN |
| F-loss | W | W | Потерянный ответ | Отбросить ответ без остановки процесса | Не объявлять отказ или успех без сверки, нет повторной доставки | Trace и состояние | NOT_RUN |
| F-disconnect | W | W | Клиент отключён | Разорвать до и во время исполнения | Отмена либо целая фиксация, отсутствие ответа не означает rollback | Журнал барьеров | NOT_RUN |
| F-retry | W | W | Подтверждённая операция | Повторить тот же ID и тело сразу и после restart | Прежний результат в пределах договора, нет нового эффекта | Обе квитанции или эквивалент | NOT_RUN |
| F-conflict | W | W | Тот же ID с другим содержимым | Попытаться заменить подтверждённую операцию | Конфликт, старый результат неизменён | Ответ и хеши | NOT_RUN |
| F-distinct | W | W | Разные ID с одинаковыми данными | Выполнить подряд | Независимые операции по правилам предметной области, нет общего дедупа payload | Два исхода | NOT_RUN |
| F-race | W | W | Два writer-запроса и reader | Запустить через барьер в обоих порядках, с одинаковыми и разными ID | Сериализуемый результат или явный конфликт, промежуточное состояние не видно | Порядок commit и снимки | NOT_RUN |
| F-busy | W | W | Предел очереди и таймаут | Заполнить слоты до границы и сверх, затем освободить | Отказ или сверяемый исход, нет тихой потери, слот возвращён | Очередь и время ожидания | NOT_RUN |
| F-scope | W | W | A/B и другая версия | Повторить из старого контекста после смены | Нет переноса эффекта или старой квитанции между профилями | Оба manifest | NOT_RUN |

## HTTP

Один ID на метод и шаблон. Короткие обозначения B = /buckets/{bucket_id}, E = B/events. Префикс V = /api/v1, связанный P = V/profile-bound, связанный R = V/version-bound. Проверять каждый указанный префикс. Успешное чтение и запись в durable режиме ожидают 200 и схему обработчика, кроме явных отказов. Для каждой строки проверять метод, тело, тип содержимого, заголовки, код и message ошибки, отсутствие побочных эффектов, HEAD для GET, OPTIONS и неподдерживаемый метод. Для каждой мутации проверять соответствующие W × F. При отсутствии механизма повтора фиксировать фактический исход и блокировать зачёт до решения ADR-003. Это проверяемые ожидания среза, не утверждение о фактическом результате.

Исторические 24 пары метода и пути /api/0 из [API](baseline/API.md) сопоставляются по нормализованному суффиксу с V. В Engine среза адаптер /api/0 отсутствует. Для всех пар подтвердить явный отказ legacy пути и проверить эквивалент возможности в v1. [53 fixtures](../../scripts/tests/migration_api/cases.json) проигрывать в исходном порядке на изолированных legacy-серверах. Сохранять bind, reject, volatile, body_checks и expect как заданы, включая две ошибки ожиданий. Колонка Cases из DECISIONS задаёт ровно 37 отличий с решениями, остальные 16 сохраняются как MATCH. Для каждого хранить два ответа и отдельное сравнение с целевой политикой, без переноса legacy status на v1.

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| HTTP-GET /health | G3 | API | V | Проверить готовность API | Версия API и status ok | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /info | G3 | API | VPR | Сопоставить режим, сборку и версию | Идентичность запущенного кандидата | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /buckets | G3 | API | VPR | Сравнить пустой и заполненный профиль | Точный набор доступных бакетов | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET B | G3 | API | VPR | Получить metadata и отсутствующий ID | Свой бакет или 404 | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST B | G3 | API | VPR | Создать с !local и повторить | W-CreateBucket и W-create-plain | Запрос, ответ и readback | NOT_RUN |
| HTTP-PUT B | G3 | API | VPR | Изменить metadata | W-UpdateBucket | Запрос, ответ и readback | NOT_RUN |
| HTTP-DELETE B | G3 | API | VPR | Менять force, ID и права | W-DeleteBucket или явный отказ | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET E | G3 | API | VPR | Пройти страницы с равными временами, DST и cursor | Все ID по одному разу на неизменном наборе | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST E | G3 | API | VPR | Вставить один и много через events | W-Events и W-bulk | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET E/count | G3 | API | VPR | Менять start/end, включая пустой диапазон | Count равен независимому перебору | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET E/{event_id} | G3 | API | VPR | Читать по ID в своём и другом бакете | Точный event либо 404 | Запрос, ответ и readback | NOT_RUN |
| HTTP-PUT E/{event_id} | G3 | API | VPR | Изменить с expected_event и без | W-UpdateEvent и W-CompareAndUpdateEvent | Запрос, ответ и readback | NOT_RUN |
| HTTP-DELETE E/{event_id} | G3 | API | VPR | Удалить с expected_event и без | W-DeleteEvents и W-CompareAndDeleteEvent | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST E/delete | G3 | API | VPR | Удалить список ID | W-delete-many | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST B/heartbeat | G3 | API | VPR | Пройти границу merge | W-Heartbeat и W-merge | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET B/receipts/{request_id} | G3 | API | VPR | После потери ответа и с чужим бакетом | Старая квитанция только в своём scope, иначе 404 | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST /import | G3 | API | VPR | Валидный map, duplicate key, поздняя ошибка | W-DurableImport, нет частичного успеха | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /import/receipts/{request_id} | G3 | API | VPR | Сверить импорт после restart | ID всех бакетов и событий либо 404 | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /export | G3 | API | VPR | Сверить все бакеты | aw-buckets-export.json по P07 | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET B/export | G3 | API | VPR | Проверить ID и пустой бакет | Только выбранный источник, aw-bucket-export.json | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET B/export/csv | G3 | API | VPR | Unicode, кавычки, CRLF, новые поля, пустой, limit и отмена | UTF-8 с charset, attachment aw-bucket-export.csv, без скрытого усечения, Research 403 research_csv_disabled | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST /query | G3 | API | VPR | Выполнить DSL по периодам | Результаты по порядку, без частичного успеха | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /log | G3 | API | VPR | После разрешённых и отклонённых вызовов | Ограниченный журнал без содержимого данных и секретов | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /settings | G3 | API | VPR | До и после изменения | Только публичные ключи и актуальные типы | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST /settings | G3 | API | VPR | Пропустить ключ | 400 bad_request | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /settings/{key} | G3 | API | VPR | Разрешённый, удалённый и внутренний ключ | Доступ только к разрешённым значениям | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST /settings/{key} | G3 | API | VPR | Значение, null и неверный тип | W-DurableSettingWrite, W-setting-null или отказ | Запрос, ответ и readback | NOT_RUN |
| HTTP-DELETE /settings/{key} | G3 | API | VPR | Удалить и перечитать | W-setting-delete | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /settings/{key}/receipts/{request_id} | G3 | API | VPR | Проверить соответствие ключу | Только своя квитанция либо 404 | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /m6/capabilities | G3 | API | PR | Проверить обе редакции | Нет обещаний недоступных действий | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /m6/settings/{resource} | G3 | API | PR | Каждый ресурс и неизвестный | Значение и ревизия либо 404 | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST /m6/settings/{resource} | G3 | API | PR | Каждая W-m6 с исходной ревизией | Обновление или явный конфликт | Запрос, ответ и readback | NOT_RUN |
| HTTP-GET /m6/settings/{resource}/receipts/{request_id} | G3 | API | PR | Потерять ответ и сменить ресурс | Квитанция в исходном scope либо 404 | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST /m6/actions/{action} | G3 | API | PR | Проверить неподдерживаемое действие | 404, нет фиктивного успеха | Запрос, ответ и readback | NOT_RUN |
| HTTP-POST /sync/publish | G3 | API | PR | Проверить revision и scope | W-DurableSyncPublication либо 403 research_sync_disabled | Запрос, ответ и readback | NOT_RUN |

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| H-AUTH | G3 | PRIV | Auth on/off, non-testing | По каждому пути проверить корректный, отсутствующий и неверный Bearer, неверный Host и Origin отдельно и вместе | Приоритет Host 400 invalid_host, Origin 403 invalid_origin, затем 401 unauthorized с challenge при обязательном ключе кроме V/health и V/info | Статусы, обезличенные headers, readback | NOT_RUN |
| H-CORS | G3 | PRIV | Same-origin, иной origin, extension и без Origin | Проверить preflight и реальный запрос, redirect и методы | Запрещённые запросы не меняют данные, нет расширения доступа, GET/HEAD безопасны, 405 на неподдерживаемый метод известного пути | HTTP и хеш БД | NOT_RUN |
| H-PIN | G3 | API | A/B, текущая и старая версии | Убрать, повторить и заменить x-aw-profile-id и x-aw-product-version | P и R требуют профиль, R также версию, пропуск 400, несовпадение 409, нет fallback в V | Версия ответа и две БД | NOT_RUN |
| H-PARSE | G3 | API | Пустое тело, битый JSON, неправильная схема и MIME | Разделить parse/schema, неизвестные поля, отрицательные duration, NaN, overflow и неверный тип data | Явная классификация, 400 bad_request для отклонённого JSON, 415 для неверного MIME, нет записи | Матрица ошибок и count | NOT_RUN |
| H-LIMIT | G3 | API | Нет limit, 0, 1, 100, 101, −1, overflow, неверный cursor | Прочесть страницы и проверить перевёрнутый диапазон, отдельно CSV и pulse | В GET E допустимы 1–100, default 100, ошибочные значения отклонены, pulse конечный и неотрицательный | Параметры, статус, ID | NOT_RUN |
| H-BODY | G3 | API | Граница ±1 байт и ±1 объект | Проверить body 16 КиБ, события и M6 256 КиБ, PUT event 528 КиБ, import 4 МиБ/128 бакетов/4096 событий | Сверх body 413, превышение семантического лимита явно отклонено без частичной записи | Размеры, коды и хеши | NOT_RUN |
| H-EXPORT | G3 | API+PRIV | 4096 событий, 4 МиБ минус 256 байт, ±1 | Проверить старый JSON, Research allowlist и замены, недопустимое последнее событие, реимпорт | При превышении старого лимита 422 export_limit_exceeded, ошибка обезличивания 409 research_export_refused без выдачи данных, замены стабильны в архиве | Размер, статус, разбор JSON и обратное чтение | NOT_RUN |
| H-BUSY | G3 | API | 16 HTTP и 4 datastore слота, ±1 | Нагрузить, отменить и повторить после освобождения, проверить read-only mode | 503 server_busy при насыщении, 504 при HTTP deadline, 503 datastore_unavailable при недоступности, запись вне durable отклонена | Трасса занятости, latency и receipts | NOT_RUN |
| H-STATIC | G3 | UI+API | Embedded on/off, /, deep link, immutable, неизвестный путь, /api/0, /pages | Сравнить MIME, encoding, redirect, HEAD, ETag, 304 и fallback | Корректный asset или маршрут UI, нет HTML вместо API, неизвестное 404, HEAD/304 без тела | HTTP и digest assets | NOT_RUN |
| H-LEGACY | G3 | API | 24 пары legacy, реальные сценарии потребителей | Для каждой сверить адаптацию метода, формы и ошибки, прочесть состояние | Неподдерживаемое явно отказано, применимые P01–P08 проверены отдельно в v1 | Таблица consumer, маршрут, diff | NOT_RUN |

Следующие семь пар относятся к параллельной работе 01 поверх среза, [archive.rs](../../apps/aw-engine/src/v1_mutations/archive.rs). Один файл и атомарный импорт согласованы 12.12.2026. Подробности в [контракте архива](ARCHIVE.md). У сессий до commit проверять временное состояние и очистку, не требовать durable ACK за загрузку части. По [archive_fixtures.py](../../scripts/migration/archive_fixtures.py) сверять семантический хеш, отдельно проверять порядок и политику ID.

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| HTTP-POST /archives/export | G3 | API | PR | Выбрать один и все, поменять источник | Один manifest согласованного снимка только после проверки последней части | HTTP, manifest и состояние сессии | NOT_RUN |
| HTTP-POST /archives/import | G3 | API | PR | Проверить awarchive-1, manifest 512 КиБ, 4096 частей, 256 МиБ суммарно и 1 млн событий, на границах и сверх | Новая сессия или явный отказ без записи в профиль | HTTP, manifest и состояние сессии | NOT_RUN |
| HTTP-GET /archives/{id}/parts/{index} | G3 | API | PR | Скачать повторно, после отмены и вокруг TTL 600 с | Одинаковые байты и SHA-256 либо 410 archive_expired | HTTP, manifest и состояние сессии | NOT_RUN |
| HTTP-PUT /archives/{id}/parts/{index} | G3 | API | PR | Повтор, пропуск, подмена, пределы части 2 МиБ и 4096 событий | 204 без дублей, неверный порядок и хеш отвергнуты | HTTP, manifest и состояние сессии | NOT_RUN |
| HTTP-POST /archives/{id}/commit | G3 | API | PR | Неполный набор, потеря ACK, повтор всего импорта | Только полный набор даёт durable receipt, W-parts | HTTP, manifest и состояние сессии | NOT_RUN |
| HTTP-DELETE /archives/{id} | G3 | API | PR | Отменить загрузку и скачивание дважды | 204 при отмене активной сессии, 409 archive_not_cancellable при повторе или уже начатом commit, без ложного подтверждения отмены | HTTP, manifest и состояние сессии | NOT_RUN |
| HTTP-GET /archives/receipts/{digest} | G3 | API | PR | Проверить digest после потери ACK и restart, до commit, в другом профиле и с неверным форматом | Подтверждение только завершённого импорта в своём профиле, неизвестный digest 404, неверная форма 422 | Ответ и независимое чтение | NOT_RUN |

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| W-archive-export | G3 | API | Снимок под нагрузкой | Создать экспортную сессию | Нет частичного доступа, writer доступен при скачивании | Manifest, latency и TTL | NOT_RUN |
| W-archive-import | G3 | API | Manifest нескольких частей | Начать загрузку | До commit целевой профиль неизменён | Сессия и digest БД | NOT_RUN |
| W-archive-upload | G3 | API | Та же часть дважды | Записать часть и проверить позицию | Принята одна копия, следующая часть доступна для записи | Offset и SHA-256 | NOT_RUN |
| W-archive-cancel | G3 | API | Активная сессия | Отменить и повторить запрос | Сессия закрыта, нет новой записи | Список сессий и digest БД | NOT_RUN |

## Query DSL

Каждую функцию вызывать через RETURN в POST /query и через применимый исторический сервер. Для общих функций сохранять обе версии. Проверять неверную арность, типы и coercion с учётом вариативных аргументов, пустой вход, тип результата, порядок, границы периодов, точность, ошибку и отсутствие побочных эффектов. Сравнение по [P05](baseline/DECISIONS.md) требует отдельного решения при несовпадении эталонов. Для [known_failures](../../scripts/tests/query_parity/known_failures.txt) сохранять исходную формулу причин из [known_issues](../../scripts/tests/query_parity/known_issues.py), включая альтернативы. Автоматически не переписывать список.

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| DSL-categorize | G3 | QUERY | Пересекающиеся правила и Unicode | Переставить правила | Категории и приоритеты совпадают с golden | Периоды, тип, golden и diff | NOT_RUN |
| DSL-chunk_events_by_key | G3 | QUERY | Соседние A,A,B,A | Сгруппировать по app | Границы групп и форма полей сравнены отдельно от merge | Периоды, тип, golden и diff | NOT_RUN |
| DSL-concat | G3 | QUERY | Два списка с дублем | Соединить в обоих порядках | Порядок списков сохранён, нет удаления дубля | Периоды, тип, golden и diff | NOT_RUN |
| DSL-contains | G3 | QUERY | Список и словарь | Искать значение и ключ, включая отсутствующий | Bool по наличию, неверный контейнер даёт ошибку | Периоды, тип, golden и diff | NOT_RUN |
| DSL-exclude_keyvals | G3 | QUERY | A,B и пропуск ключа | Исключить A | Нет A, судьба отсутствующего поля по golden | Периоды, тип, golden и diff | NOT_RUN |
| DSL-filter_keyvals | G3 | QUERY | A,B и null | Оставить A | Только выбранное значение в исходном порядке | Периоды, тип, golden и diff | NOT_RUN |
| DSL-filter_keyvals_regex | G3 | QUERY | Unicode и испорченная регулярка | Сопоставить шаблон с полем | Верная выборка либо явная ошибка выражения | Периоды, тип, golden и diff | NOT_RUN |
| DSL-filter_period_intersect | G3 | QUERY | Пересекающиеся фильтры и точки на краях | Обрезать интервалы | Границы и суммарное время без скрытого двойного счёта | Периоды, тип, golden и diff | NOT_RUN |
| DSL-find_bucket | G3 | QUERY | Один тип на двух хостах | Искать с hostname и без | Возвращён подходящий ID, отсутствие явно обработано | Периоды, тип, golden и diff | NOT_RUN |
| DSL-flood | G3 | QUERY | Промежутки вокруг pulsetime | Проверить default и заданный порог | Сверены заполнение разрывов, порядок и нулевые события | Периоды, тип, golden и diff | NOT_RUN |
| DSL-limit_events | G3 | QUERY | Три события | Взять 0, 1, 4 и неверный count | Пусто, первый, все, ошибка по oracle | Периоды, тип, golden и diff | NOT_RUN |
| DSL-merge_events_by_keys | G3 | QUERY | A,B,A с двумя полями | Объединить по одному и двум ключам | Суммы по группам сохранены, форма остальных полей сверена | Периоды, тип, golden и diff | NOT_RUN |
| DSL-merge_subwatcher_fields | G3 | QUERY | База и пересекающийся subwatcher | Сравнить default, явную стратегию и конфликт | Приоритет base_wins по умолчанию, границы и поля сверены | Периоды, тип, golden и diff | NOT_RUN |
| DSL-nop | G3 | QUERY | Пустые аргументы | Вызвать напрямую и во вложении | Числовая единица | Периоды, тип, golden и diff | NOT_RUN |
| DSL-period_union | G3 | QUERY | Перекрытые и соседние интервалы | Объединить в обоих порядках | Покрытие равно объединению без повторного времени | Периоды, тип, golden и diff | NOT_RUN |
| DSL-print | G3 | QUERY | Синтетический маркер | Проверить возвращаемый тип и разрешённость вывода | Нет значения Rust None, чувствительный маркер не доступен через диагностику | Периоды, тип, golden и diff | NOT_RUN |
| DSL-query_bucket | G3 | QUERY | События до, внутри и после периода | Читать несколько окон | Состав, обрезка и порядок по периоду | Периоды, тип, golden и diff | NOT_RUN |
| DSL-query_bucket_eventcount | G3 | QUERY | Пустой и заполненный бакет | Посчитать для того же периода | Число соответствует независимому count | Периоды, тип, golden и diff | NOT_RUN |
| DSL-query_bucket_names | G3 | QUERY | Два профиля с разными ID бакетов | Запросить без аргументов | Только имена текущего профиля, порядок зафиксирован | Периоды, тип, golden и diff | NOT_RUN |
| DSL-simplify_window_titles | G3 | QUERY | Строка (2) * FPS: 60, отсутствующий ключ | Упростить title с app и без | Префикс удалён, для окна FPS нормализован, неверное поле явно обработано | Периоды, тип, golden и diff | NOT_RUN |
| DSL-sort_by_duration | G3 | QUERY | Длины 2,1,2 и дробь | Отсортировать | В Rust длительность убывает, равные сохраняют порядок входа, отдельно сверить golden | Периоды, тип, golden и diff | NOT_RUN |
| DSL-sort_by_timestamp | G3 | QUERY | Обратный порядок, равные instant и DST | Отсортировать | В Rust UTC по возрастанию, равные сохраняют порядок входа, отдельно сверить golden | Периоды, тип, golden и diff | NOT_RUN |
| DSL-split_url_events | G3 | QUERY | URL example.invalid с портом, path и query | Разобрать валидный и неверный URL | Компоненты и исходные поля по oracle | Периоды, тип, golden и diff | NOT_RUN |
| DSL-sum_durations | G3 | QUERY | 1,5 с и 2,25 с, отдельный 1 нс | Сложить и повторить на пустом входе | 3,75 с и ноль, погрешность наносекунд измерена отдельно | Периоды, тип, golden и diff | NOT_RUN |
| DSL-tag | G3 | QUERY | Два совпадающих правила и отсутствие совпадений | Назначить метки | Состав и порядок тегов по golden | Периоды, тип, golden и diff | NOT_RUN |
| DSL-union_no_overlap | G3 | QUERY | Вложение, равные начала, нулевая длительность | Поменять приоритет списков | Нет положительных перекрытий, приоритет и точки сверены | Периоды, тип, golden и diff | NOT_RUN |

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| Q-LANGUAGE | G3 | QUERY | TIME, RETURN, вложенные вызовы, пустой и многопериодный вход | Проверить переменные, парсер, синтаксис, неизвестные функции и ошибки transform | Один результат на период, пустой список допустим, ошибки имеют код и message, legacy type где предусмотрен | AST или диагностический класс и JSON | NOT_RUN |
| Q-CACHE | G3 | QUERY | query-cache-before-delete и after-delete | В legacy сравнить cache on/off из тела и URL, в v1 повторять запросы после каждой записи и rollback | В историческом наборе 8,5 → 7 с, target читает актуальное состояние независимо от реализации кеша | Запросы и поколение данных | NOT_RUN |
| Q-BOUND | G3 | QUERY | 8 периодов, 4096 байт DSL, 64 КиБ ответа, бюджет 250 мс, ±1 | Превысить каждую границу отдельно, проверить лимит событий и освобождение слота | По срезу для периодов и DSL 422 invalid_query, для ответа 500 response_too_large, для бюджета исполнения 503 query_unavailable, без обрезанного успеха | Статус, время, bytes и число событий | NOT_RUN |
| Q-CORPUS | G0 | QUERY | Полный corpus, scenarios и invariants | Собрать список кейсов обоих серверов, replay со строгими known failures | Нет пропущенных, каждый XFAIL, XPASS и новый diff разобран, запуск без сервера не засчитан | Список IDs, логи и классификация | NOT_RUN |

## Baseline Q1–Q4 и UI

Параметры измерений и проект порогов приведены в [реестре решений](VERIFICATION-DECISIONS.md). Основания — [QUALITY-GATES](QUALITY-GATES.md), [BENCHMARKS](baseline/BENCHMARKS.md), [FIXTURES](baseline/FIXTURES.md). Q4 связывает baseline с последующими gates, не расширяя этот этап до исполнения G4–G9.

| ID | Gate | Владелец | Fixture | Проверка | Ожидаемый результат | Доказательство | Статус |
|---|---|---|---|---|---|---|---|
| Q1-RAM | G0 | PERF | Idle и Activity, UI closed | Померить всё фоновое дерево 1 Гц | p95 суммы Private Bytes, отдельно WS и private WS по сценарию | Samples CSV и PID | NOT_RUN |
| Q1-CPU | G0 | PERF | Idle, Activity и AFK | Посчитать дельту CPU time к wall time | Mean, p50 и p95 на ядро и машину с интервалами неопределённости | Счётчики и нагрузка | NOT_RUN |
| Q1-START | G0 | PERF | Чистый и прогретый старт | Разделить Engine API ready и Agent ready | p95 каждого процесса и режима, все сбои учтены | Времена запуска и probe | NOT_RUN |
| Q1-WRITE | G0 | PERF+DATA | Insert и heartbeat, отдельно bulk и конкуренция | Измерить от отправки до durable ответа включая очередь | p95 и доля отказов, accepted и ambiguous отдельно | Request, commit, ACK | NOT_RUN |
| Q1-QUERY | G0 | PERF+QUERY | Dashboard и timeline, 7/365 дней | Сравнить одинаковые запросы cold/warm и при ingest | p95 по выборке, корректные строки и hash | Трасса клиента и SQL plan | NOT_RUN |
| Q1-PROC | G0 | NATIVE | Standard без UI | Перечислить дочерние процессы | Предложено два фоновых процесса, лишние объяснены | PID tree | NOT_RUN |
| Q1-UI | G0 | UI | Dashboard 7/365 дней | Действие до стабильного экрана | p95 отдельно от API, total blocking time и long tasks измерены | Browser trace | NOT_RUN |
| Q1-HEAP | G0 | UI | Первый route и 100 навигаций | Измерить compressed JS+CSS и retained heap | Известны размер и дрейф после стабилизации | Bundle manifest и heap series | NOT_RUN |
| Q1-ACK | G0 | DATA | W × F | Считать потери, воскрешения и возраст backlog | Ноль потерянных подтверждений и возвратов, ambiguous отдельно | Сверка ACK и состояния | NOT_RUN |
| Q1-SOAK | G0 | PERF | 72 часа medium и large | Измерить slope, panic и restart | Известен дрейф, нет неконтролируемого роста и неожиданных остановок | Ряд samples и события | NOT_RUN |
| Q1-RATE | G0 | QA | Ledger всех применимых вариантов | Проверить знаменатель и P0/P1 | Цель 100% обязательных PASS, ноль открытых P0/P1 | Разбивка по статусам | NOT_RUN |
| Q2-QUEUE | G0 | DATA | Burst и import | Снять depth, bytes, wait и overflow | Известны max/p95, перегрузка явна | Queue trace | NOT_RUN |
| Q2-IO | G0 | DATA | Cold/warm и WAL | Снять page cache, checkpoint и disk IO | Пределы измерены без ослабления FULL | SQLite stats и OS counters | NOT_RUN |
| Q2-WAKE | G0 | NATIVE | Idle и AFK | Снять wakeups, polls и threads | Нет busy loop, частота наблюдения не ухудшена | OS counters | NOT_RUN |
| Q2-SIZE | G0 | API | Все маршруты чтения | Снять bytes и row count при пагинации | Полный результат при соблюдении границ | Bytes, p95 и diff | NOT_RUN |
| Q2-DOM | G0 | UI | Длинные списки, смена route | Измерить сеть, chunks, DOM, task >50 мс и отмену | Нет устаревшего экрана или скрытой ошибки | Network и trace | NOT_RUN |
| Q2-PRIV | G0 | PRIV | Синтетические маркеры и выключенные модули | Проверить экспорт, логи, Origin, зависимости и capabilities | Нет утечек и неустранённых high/critical | Очищенный отчёт | NOT_RUN |
| Q3-ENV | G0 | PERF | Эталон Windows x64 владельца | Закрепить hardware, power, фон, ОС, версии, конфиг, сборки | Сравнимые отдельные серии baseline/candidate | Environment manifest | NOT_RUN |
| Q3-DATA | G0 | DATA | Seed 42, small/medium/large, empty, corrupt, privacy | Сверить состав, payload, периоды, DST и копии | Одинаковые digest входов, изоляция профилей | Fixture manifest | NOT_RUN |
| Q3-RUN | G0 | PERF | Все девять workloads BENCHMARKS | Выполнить чередующиеся серии с ограничением времени, ресурсов и очисткой | Сохранены объём выборки, разброс, ошибки, отдельные cold/warm, процессы остановлены | CSV, JSON и cleanup | NOT_RUN |
| Q3-FACTORS | G0 | PERF | Одна настройка за опыт | Менять polling, очередь, индексы, агрегацию, размер, LTO, allocator или split по одному | До сравнения подтверждена корректность, сохранены и отрицательные результаты | Парные diff и параметры | NOT_RUN |
| Q4-G0 | G0 | QA | Все источники и oracle | Сверить ревизии, fixtures и расхождения | Нет необъяснённого исключения | Manifest, hashes, golden | NOT_RUN |
| Q4-G1 | G1 | BUILD | G1 и ADR-002 | Сопоставить граф, пути, лицензии и portability | Все применимые проверки имеют evidence | Metadata и audit | NOT_RUN |
| Q4-G2 | G2 | DATA | G2, W × F и ADR-003 | Сверить ACK, isolation, parity, WAL и restore | Один writer, нет потерь и дублей | Fault report и integrity | NOT_RUN |
| Q4-G3 | G3 | API | HTTP, DSL и P01–P08 | Проверить v1, legacy scope, отказы и повторы | Контракт подтверждён без скрытых расхождений | Трассы и golden diff | NOT_RUN |
| Q4-G4 | G4 | NATIVE | AFK, window, aggregate input | Проверить opt-in, фильтры, сон, смену сеанса и доставку | До согласия нет сбора, разрешённое доставлено один раз | Synthetic replay и platform smoke | NOT_RUN |
| Q4-G5 | G5 | NATIVE | Tray, CLI и startup | Проверить single-instance, shutdown, паузу и restart | Нет лишних процессов и циклов рестарта | Process trace | NOT_RUN |
| Q4-G6 | G6 | UI | UI.md, 209 строк и 24 набора | Svelte types, unit, Playwright, axe, keyboard, offline, гонки, зоны и визуальная проверка | Все обязательные действия доступны и приняты владельцем | Поимённые traces и screenshots | NOT_RUN |
| Q4-G7 | G7 | NATIVE | Notify, Sync, Tauri и Research | Сравнить enabled/disabled, конфликт, потерю Engine, версию и авторизацию | Нет смешения профилей и повторной доставки, неподдерживаемое явно отказано | Feature reports | NOT_RUN |
| Q4-G8 | G8 | BUILD | Installer, portable, ADR-007 | Сверить подписи, SBOM, установку, удаление, restore, нагрузку и soak | Проверенный native-only хеш, данные сохранены | Signed manifest и независимое review | NOT_RUN |
| Q4-G9 | G9 | OWNER | Тот же SHA-256 | Подтвердить установленный артефакт и готовность к восстановлению | Явная приёмка владельцем того же хеша | Протокол приёмки | NOT_RUN |

[UI.md](baseline/UI.md) входит в матрицу целиком по ссылке. В выгрузке для каждой пары M03-UI-R001…R209 и M03-UI-C001…C209 сохраняются fixture, роль, маршрут, действие, состояние, API, ожидаемый результат и источник. Каждую строку дополнить отдельным trace, для спорного состояния приложить screenshot, для нескольких контролов сохранить отдельные subcases. Все 24 спецификации остаются обязательными, файлы и хеши будущих данных потребуются отдельно.

Начать с C065–C068 (отмена, прогресс, точная причина ошибки, JSON и исходный CSV), C165–C167 (две вкладки, быстрые изменения, reload и A/B), C189–C190 (редакция и presets). C094/C095 проверять независимо от C067. Недопустимы заглушки, ложная готовность, обрезанные действия, устаревшие данные и несогласованные фильтры. Визуальное решение принимает владелец.
