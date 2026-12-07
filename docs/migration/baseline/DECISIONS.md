# G0 — решения по историческим API-расхождениям

**P01–P08 OWNER_APPROVED. P09 PARTIALLY_APPROVED. G0 OPEN.** Источники наблюдений — [Windows runtime evidence от 01.12.2026](API.md#windows-runtime-evidence-01122026), [Linux runtime capture от 02.12.2026](API.md#фактический-linux-runtime-capture), закреплённые исходники и статический инвентарь. В каждом прогоне каждый сервер вернул 53 ответа; 16 MATCH, 35 DIFFERENT и 2 EXPECTATION_MISMATCH. Windows Job Object ограничивает процессы, но не обеспечивает полной изоляции; Linux capture прошёл внутри отдельных network-none контейнеров в disposable VM. Все 37 различающихся IDs совпали между платформами, что подтверждено повторным офлайн-сравнением Linux evidence. Утверждение контракта не является waiver проверок, изменением production API или разрешением на cutover.

## Утверждённая политика и границы

Основной целевой контракт — типизированный `/api/v1`. Полная обратная wire-совместимость `/api/0` со сторонними Python/Rust клиентами и расширениями не является требованием выпуска. Утверждённые P01–P08 определяют поведение соответствующих возможностей, включая указанные legacy-формы там, где такой адаптер реализуется. Потребители основной поставки переходят на целевой контракт; для legacy-маршрутов фиксируются явные решения о наличии или отсутствии поддержки. Приоритет — целостность данных, проверяемый durable ACK и защита мутаций. Расхождение в синтаксисе не разрешает потерю данных или идентичности. Исторические fixtures и их 53 characterization cases остаются неизменными; target проверяется против утверждённого oracle и перечня обязательных возможностей.

## Контракты P01–P09

| ID | Предлагаемый контракт | Критерий приёмки |
|---|---|---|
| P01 (D01) | Сохранить PUT bucket, GET log с ограниченным безопасным содержимым, историческую ошибку POST settings без key и добавить DELETE settings key. POST settings с null сохраняет Python-семантику удаления; для хранения явного null нужен однозначный новый контракт. | Инвентарь потребителей; проверка методов, status, GET/list после записи и удаления, авторизации и отсутствия утечки логов. |
| P02 (D02) | Legacy ACK: create/delete bucket `200 {}`, duplicate `304` без body, DELETE event `200 {"success":1}`, settings POST `200` с сохранённым значением, import `200 {"message":"Import successful"}`. Multi-insert `/api/0` возвращает `200 []`, одиночная вставка — массив записанных Event. Отсутствующий bucket/event — 404 с исторической формой, включая null для отсутствующего event. Стабильные коды ошибок и явная выдача всех IDs/durable receipt — в v1. | Golden wire и тесты реальных потребителей; счётчики, чтение ID, restart после ACK и отсутствие частичной записи. Текст сообщения не исключать из сравнения без явного правила. |
| P03 (D03/D04) | Сохранить `force=1` для destructive bucket delete вне testing; авторизация, допустимый Host/Origin и CORS проверяются до мутации. Ошибки безопасности не превращать в success. | Отдельная auth-enabled/non-testing матрица на синтетической БД: разрешённые и запрещённые вызовы, preflight, readback после отказа. |
| P04 (D04/D08) | Валидный одиночный JSON Event и массив поддерживаются. Для `/api/0` некорректный JSON/тип параметра/схема возвращают 400 с JSON `message`; Origin-запрет — 403 с JSON. В v1 различать parse/schema errors по утверждённой схеме. Неразбираемый, отрицательный или выходящий за диапазон limit и отрицательный/неконечный pulsetime отвергать до записи или выборки. | Отдельные cases для отсутствующего/нулевого/отрицательного/overflow limit, неверных типов и mixed bulk; состояние до/после отказа идентично. Успешный object insert и merge читаются обратно. |
| P05 (D05) | Сохранить объединение 26 зарегистрированных query-функций: 20 общих, Python-only `nop`, `query_bucket_eventcount`, `simplify_window_titles`, Rocket-only `contains`, `print`, `query_bucket_names`. DSL errors имеют стабильную машинно-читаемую классификацию и message, legacy `type` там, где он ожидается. Не менять semantics, ordering, cache и invalidation без differential oracle. | Полный legacy query suite и отдельная матрица функций, ошибок, диапазонов, cache invalidation, timeout/event limits и отказа при превышении бюджета. |
| P06 (D06) | Import принимает проверенный исторический `buckets` map и legacy multipart-варианты после подтверждения их поведения на fixtures. Атомарность на согласованной границе: некорректный импорт не оставляет частичных записей; конфликты ID/metadata решаются по явной политике. ACK только после durable commit. | Positive/multi-bucket/multipart fixtures, повреждённый payload, прерывание/повтор, rollback и restart с проверкой полных данных и идентичности. |
| P07 (D07/D08) | Исправить export schema под наблюдаемый map, portable `/api/0` JSON следует Python-форме без event ID, импорт распознаёт исторические IDs Rocket по согласованному правилу. Полноценный backup/profile snapshot сохраняет физическую идентичность отдельно. Export all всегда `aw-buckets-export.json`; CSV UTF-8 с charset и корректно экранированным Content-Disposition. | Wire/schema consumer validation; JSON/CSV round-trip с Unicode, пустыми и несколькими buckets, дубликатами и точностью. Полный backup/restore ID и metadata отдельно. |
| P08 (D08) | Для legacy wire сохранить Python UTC `+00:00` и обязательные nullable поля, в частности `name:null`; семантический oracle сравнивает UTC instant, а не произвольно отбрасывает различия. Дополнительные metadata не должны исчезать при миграции. Сохранить точность, порядок, ID и heartbeat merge/AFK semantics. | Wire oracle и отдельный semantic oracle; дробные timestamps, DST, optional/null, дополнительные metadata, stable IDs, ordering и readback до/после restart. |
| P09 (D09) | Первый Windows x64 выпуск создаёт новый plaintext-профиль. Автоматический перенос legacy-профиля, SQLCipher и обратный перенос в legacy исключены из первого выпуска. `insert` и `heartbeat` в `/api/v1` возвращают успех после SQLite commit. | ADR-002/003/007 для применимых требований. Изоляция профилей, негативные сценарии discovery, WAL/backup/restore нового профиля, сбой до и после commit, потеря ответа и повтор запроса. |

## Трассировка 37 наблюдаемых расхождений

Ниже приведено каждое различающееся case ID ровно один раз; состав различий подтверждён и Windows, и изолированным Linux evidence, а proposed oracle требует утверждения.

| Cases | Python → Rocket | Proposed decision |
|---|---|---|
| `create-bucket`, `negative-pulse-create`, `object-insert-create`, `bucket-delete`, `negative-pulse-cleanup`, `object-insert-cleanup` | 200 JSON `{}` → 200 без тела | P02, P03 |
| `duplicate-bucket` | 304 пусто, разный Content-Type | P02 |
| `missing-bucket`, `import-cross-origin-readback`, `bucket-deleted`, `deleted-single` | 404 у обоих; различия JSON message или null | P02 |
| `delete-single` | 200 JSON success → пустой 200 | P02 |
| `bucket-meta` | Nullable/optional metadata и UTC encoding | P08 |
| `insert-single`, `get-single`, `limit-one`, `range-one`, `heartbeat`, `heartbeat-merge` | Разное UTC encoding при совпавших проверенных instant и merge readback | P08 |
| `query-invalid` | 400 с type/message → 400 с message | P05 |
| `malformed-json`, `bulk-delete-invalid` | 400 → 422; оба отказа | P04 |
| `object-insert`, `object-insert-readback` | 200 и count 1 → 422 и count 0 | P04, P02 |
| `export-bucket`, `export-all` | Map у обоих; IDs, metadata, UTC и filename различаются | P07, P08 |
| `export-csv` | Одинаковые данные; charset и filename различаются | P07 |
| `import-empty`, `import-invalid` | 200 JSON ACK → 200 пусто; 400 → 422 | P02, P04, P06 |
| `import-cross-origin` | 403 JSON → 403 HTML, readback отсутствующего bucket одинаков | P03, P04 |
| `settings-set`, `settings-delete` | 200 echo → пустой 201; 405 → 200 | P01, P02 |
| `bucket-update` | PUT 200 → 404 | P01 |
| `heartbeat-negative-pulse`, `negative-pulse-readback` | 200 и count 1 → 400 и count 0 | P04 |
| `insert-bulk` | 200 `[]` → 200 массив двух Event; count-three=3 у обоих; mismatch fixture | P02 |
| `invalid-limit` | 400 → 200 со всеми тремя событиями; mismatch fixture | P04 |

Оставшиеся 16 MATCH сохраняются в denominator. Отсутствие отличия в них не доказывает target parity, durability или полный охват API. В частности P03/P05/P06/P09 включают ещё не измеренные обязательные сценарии, а P08 требует дополнительных fixtures точности и границ. Полный legacy query suite, auth-enabled матрица, positive/multipart import, rollback, restart/flush/migration остаются отдельными проверками.

## Ответ владельца

07.12.2026 владелец утвердил P01–P08 по предложенным вариантам, включая Python-совместимый bulk ACK (`200 []` для legacy) в P02 и portable export без event ID в P07. P03/P04/P06 сохраняют обязательные гарантии безопасности и целостности. Решения по P09 вынесены в следующий раздел. Полная legacy wire-совместимость исключена из обязательств выпуска. Все 209 UI cases обязательны. Общий denominator остальных проверок и бюджет критериев ещё не утверждены. Полный baseline Q1–Q4 и связанные ADR остаются открытыми. `G0=OPEN`, `RELEASE_NO_GO`.

### Уточнение первого Windows x64 выпуска

- **Профиль.** Чистая установка с отдельным plaintext SQLite-профилем. Существующий legacy-профиль остаётся доступен старой установке. Автоматический перенос профиля и SQLCipher вне scope первого выпуска. Утверждённые P01–P08, включая пользовательский импорт и экспорт, и все 209 UI cases входят в scope.
- **ACK.** Для `insert` и `heartbeat` в `/api/v1` успешный ответ отправляется после подтверждённого SQLite commit. Утверждённый legacy ACK из P02 относится к legacy wire contract. ADR-003 ещё должен определить identity/retry и обработку потери ответа после commit.
- **Восстановление.** Обратный перенос новых записей в legacy не требуется. Проверки WAL, crash recovery, backup/restore и целостности собственного профиля входят в приёмку. Численный RTO остаётся предварительным.
- **Среда.** Эталон Windows x64 для приёмки и ресурсных замеров — локальная машина владельца с изолированным тестовым профилем. Артефакты собираются на `trust-test`. Численные бюджеты Q1 утверждаются после baseline.

P09 частично согласован. Применимые ADR-002/003/007, полная матрица проверок и приёмка остаются открыты. `G0=OPEN`, `RELEASE_NO_GO`.
