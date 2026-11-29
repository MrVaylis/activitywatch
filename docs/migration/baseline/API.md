# M0.2 / M0.6 — контракт API и harness

Статус: статический инвентарь и offline-проверки подготовлены. Фактический differential replay двух серверов — **NOT_RUN**. Ни один ответ из синтетического набора не является записанным golden-ответом работающего сервера.

## Исходная точка

| Репозиторий | SHA |
|---|---|
| activitywatch | `3b9553f5439e24741ba4264cf2ee7fb32b330fad` |
| aw-core | `d1dc5703167e312965bb6f20dee83cd10a6be454` |
| aw-server | `511c173c0c4ab64d20317e414941d77bcd2a0596` |
| aw-server-rust | `8a9ae4d3b206d58fbead1808a9fa613c764b05a8` |

Инвентарь строится из `aw-server/aw_server/rest.py` (AST классов Resource и декораторов), монтирований и атрибутов маршрутов в `aw-server-rust/aw-server/src/endpoints/`, регистраций функций в `aw-core/aw_query/functions.py` и `aw-server-rust/aw-query/src/functions.rs`. Скрипт `scripts/tests/migration_api/inventory.py` выводит исходный путь, нормализованный method/path, имя handler, строку и SHA-256 прочитанных файлов. Он не импортирует серверные модули и не открывает сокеты.

Нормализация убирает конечный `/`, параметры query и типы path-параметров Flask только для сравнения ключей. Исходные маршруты сохраняются; доступность альтернативного слеша, редиректы, типы path-параметров и content negotiation требуют HTTP-проверок. Flask: 23 явные пары; Rocket: 22 регистрации, 21 уникальная пара (две регистрации import); объединение 24 пары, пересечение 20. Автоматические HEAD/OPTIONS, Swagger, статика и пользовательские монтирования учитываются отдельно.

## HTTP /api/0

Ниже ожидаемое поведение по исходникам, не результат HTTP-запуска. `B` = `/buckets/{bucket_id}`, `E` = `B/events`. `P` — Python/Flask, `R` — Rust/Rocket. Отсутствие маршрута означает отсутствие явной регистрации; конкретный статус router/fallback необходимо измерить.

| Метод и путь | Вход | Python | Rust |
|---|---|---|---|
| GET `/info` | — | JSON info | JSON info |
| GET `/buckets/` | — | map bucket_id → metadata | map bucket_id → metadata |
| GET `B` | bucket_id | metadata | metadata |
| POST `B` | type, client, hostname; опциональные created/name/data | 200 `{}`, повтор 304 | 200 пусто, повтор 304 |
| PUT `B` | metadata update | зарегистрирован | отсутствует |
| DELETE `B` | `force=1` вне testing в P | удаление, предохранитель | удаление без аналогичного route-предохранителя |
| GET `E` | start, end, limit | список Event | список Event |
| POST `E` | JSON Event или массив Event | вставка | вставка |
| GET `E/count` | start, end | количество | количество |
| GET `E/{event_id}` | event_id | Event | Event |
| DELETE `E/{event_id}` | event_id | `{success:…}` | пустой ответ |
| POST `E/delete` | список идентификаторов в JSON-объекте | пакетное удаление | пакетное удаление |
| POST `B/heartbeat` | Event, `pulsetime` | объединение/вставка, Event | объединение/вставка, Event |
| GET `B/export` | bucket_id | JSON download | JSON download |
| GET `B/export/csv` | start, end, limit | CSV download | CSV download |
| GET `/export` | — | JSON download всех bucket | JSON download всех bucket |
| POST `/import` | JSON export или multipart | JSON `message`, rollback при ошибке | JSON и multipart `buckets`, пустой success; возможен частичный multi-bucket import |
| POST `/query/` | `timeperiods`, `query`, cache; P принимает name | массив результатов по периодам | массив результатов по периодам |
| GET `/log` | — | зарегистрирован; форма ответа нуждается в проверке | отсутствует |
| GET `/settings` | — | map settings | map settings |
| GET `/settings/{key}` | key | JSON value | JSON value |
| POST `/settings` | нет key | зарегистрирован, missing-key error | отсутствует |
| POST `/settings/{key}` | произвольное JSON value | возвращает value, null удаляет key | 201 пусто, null — значение |
| DELETE `/settings/{key}` | key | отсутствует | отдельное удаление key |

В таблице нет утверждения о равенстве status/body у общих routes. Для точных деклараций, включая `?<start>&<end>&<limit>`, `?<pulsetime>`, `?<cache>`, см. вывод `inventory.py`. Источники: `rest.py` (`InfoResource`…`SettingsResource`), `api.py` и Rust `endpoints/{mod,bucket,export,import,query,settings,util}.rs`.

### Данные, ошибки и границы

- Event: timestamp ISO 8601 с часовым поясом, duration в секундах, data — JSON-объект, id — назначаемый хранилищем идентификатор. Зафиксировать отдельно precision, UTC/DST, нулевую и отрицательную duration, отсутствующее/невалидное data, числовые типы и стабильность порядка. Удаление по id требует символической связи с ответом предыдущей вставки, а не совпадения физических id разных БД.
- Bucket metadata: id, type, client, hostname, created, name, data, last_updated и связанные metadata. ID в URL и в export должны быть согласованы. Различия optional/null, hostname и server-generated timestamps фиксируются отдельно.
- Export: на проводе `{"buckets":{"bucket_id":{"id":"bucket_id","events":[...]}}}`. Python stream формирует map и исключает event.id. Историческая JSON Schema `aw-core/aw_core/schemas/export.json` описывает массив; несовпадение схемы и реализации является кандидатом в дефект документации. Не применять схему буквально к import/export без сверки. Rust модели — `aw-models/src/{event,bucket,query}.rs`; Python схемы — `aw-core/aw_core/schemas/{event,bucket,export}.json`. CSV проверять вместе с `Content-Type`, `Content-Disposition`, порядком и экранированием.
- Ошибки: отсутствие bucket/event, duplicate, отсутствующий/невалидный параметр, невалидный JSON и типы, импорт с конфликтом, ошибки query/parser/transform, превышение лимитов, ошибки хранилища. Python RESTX и Rocket guards/catchers имеют разные источники ошибок (application error и framework error). Нельзя объявлять единый `{message:…}` обязательной формой для всех ошибок: записать точный status, Content-Type, JSON либо текст по каждой реализации. Редиректы и 304 с пустым body не интерпретируются как JSON. Различие 4xx и 5xx важно даже при одинаковом body.
- Пагинация, отрицательный limit, границы start/end, сортировка, heartbeat merge window и cache invalidation требуют runtime-проверки. Python query ограничивает число событий (конфиг `query_max_events`, default 1 000 000); Rust `query_timeout_secs` default 300 секунд. Эти ограничения не эквивалентны.
- В Python Host-проверка реализована в REST-декораторах; в Rust fairings порядок extension CORS → Host → API key. Источники `aw-server/aw_server/{server,rest,auth,extension_cors}.py` и `endpoints/{mod,cors,hostcheck,apikey,extension_cors}.rs`. Проверить Host, Origin, preflight, отсутствие/невалидность ключа, приоритет ошибок, отсутствие побочных эффектов rejected mutation, расширения браузера и same-origin. Общий контракт безопасности нельзя выводить только из числа совпадающих routes.
- Python Flask обслуживает `/pages/` и `/pages/<name>/<path>`, Swagger/RESTX и статику. Rust монтирует `/pages/<name>` для настроенных pages, обслуживает статические маршруты, OPTIONS catch-all. HEAD/OPTIONS, redirect, path encoding, MIME, 404 и fallback — отдельная поверхность, не включённая в 24 пары.

### Query DSL

Регистрации: Python 23, Rust 23, общие 20. Общие: `categorize`, `chunk_events_by_key`, `concat`, `exclude_keyvals`, `filter_keyvals`, `filter_keyvals_regex`, `filter_period_intersect`, `find_bucket`, `flood`, `limit_events`, `merge_events_by_keys`, `merge_subwatcher_fields`, `period_union`, `query_bucket`, `sort_by_duration`, `sort_by_timestamp`, `split_url_events`, `sum_durations`, `tag`, `union_no_overlap`.

Python-only: `nop`, `query_bucket_eventcount`, `simplify_window_titles`. Rust-only: `contains`, `print`, `query_bucket_names`. Проверять синтаксис, arity, аргументы, type coercion, return type, порядок, время, precision и ошибки отдельно от наличия регистрации. `TIME`/периоды и `RETURN` — часть языка, а не дополнительные зарегистрированные функции. Python принимает cache override из тела и параметров, Rust route объявляет `cache` в query. Проверить одинаковость результата с cache on/off, инвалидацию после write и расхождения invalid query.

## CLI, config, schema и lifecycle

| Контракт | Python | Rust |
|---|---|---|
| CLI | `--testing`, `--profile`, `--verbose`, `--version`, `--log-json`, `--host`, `--port`, `--storage`, `--cors-origins`, `--custom-static` | `--testing`, `--profile`, `--verbose`, `--host`, `--port`, `--dbpath`, `--config` / `-c`, `--webpath`, `--custom-static`, `--device-id`, `--no-legacy-import`, `--import-legacy`, `--legacy-dbpath`, `--db-password` (feature-dependent), Clap help/version |
| Общие env | `AW_PROFILE`, `AW_ALLOW_EMPTY_DATA` | `AW_PROFILE`, `AW_ALLOW_EMPTY_DATA`; `AW_DB_PASSWORD` при соответствующем feature |
| Конфиг | `[server]`: host, port, storage, cors_origins, custom_static, query_cache, query_max_events, auth.api_key; legacy `[server-testing]` | address, port, cors, cors_regex, auth, custom_static, query_cache, query_timeout_secs |
| Profiles/ports | default 5600, testing 5666; profile определяет каталоги, есть legacy layout | default 5600, testing 5666; profile и explicit dbpath/config, отдельная логика legacy import |
| Хранилище | Python Peewee и альтернативные backend; схема зависит от backend | SQLite, schema v6 в текущем исходнике; отдельно SQLCipher feature |
| Lifecycle | config → host/port → datastore/API → Flask; testing не гарантирует изоляцию пользовательских каталогов | config/profile → legacy checks/migration → datastore → Rocket; background write batch/cache, acknowledged write может ещё ожидать commit |

Источники: Python `aw-server/aw_server/{main,config,server,api}.py`, `aw-core/aw_core/dirs.py`, datastore storages; Rust `aw-server-rust/aw-server/src/{main,config,dirs}.rs`, `aw-server-rust/aw-server/src/endpoints/query.rs`, `aw-server-rust/aw-datastore/`. Не подтверждены `--help` обоих серверов, precedence CLI/config/env, реальные path resolution Windows/macOS/Linux, schema migration/reopen, flush/shutdown durability и recovery после crash. Для них нужен отдельный изолированный тест с двумя свежими profile roots, затем fixture restart и проверка на диске; не открывать пользовательскую БД.

## Классификация расхождений

| ID | Наблюдение из исходников | Предварительный класс / следующий шаг |
|---|---|---|
| D01 | Python-only PUT bucket, GET log, POST settings без key; Rust-only DELETE settings/key | историческое поведение-кандидат; проверить клиентов, ошибки и решение владельца |
| D02 | 200 `{}`/пустой body, event delete success shape, settings POST 200 vs 201, import message vs пусто | историческое поведение-кандидат; точный golden и consumer tests |
| D03 | Python `force=1` вне testing, Rust не имеет такого guard в handler | кандидат в дефект/регрессию безопасности; не ослаблять защиту автоматически |
| D04 | Разные Host/Origin/auth order и guard errors | кандидат в security regression; отдельная матрица и доказательство отсутствия side effect |
| D05 | Три уникальные query-функции с каждой стороны, cache и разные лимиты | историческое поведение-кандидат; запросы потребителей и нагрузочные границы |
| D06 | Python rollback и возможный частичный Rust multi-bucket import, разные multipart fields | кандидат в дефект целостности или исторический контракт; проверить state после ошибки |
| D07 | Export schema array vs wire map | кандидат в дефект документации, проверить оба export/import |
| D08 | null/delete settings, optional metadata, event precision/order/merge | историческое поведение-кандидат до differential replay |
| D09 | CLI/config/profile/storage schema и durability | историческое поведение-кандидат; отдельные изолированные fixture lifecycle tests |

Согласованных изменений и waiver в рамках этого поручения нет. Классы предварительные; `FAIL` в новом сравнении не скрывается по этим ID. Не изменять исходные серверы для достижения формального PASS.

## M0.6 — текущие harness и перенос

| Источник | Что проверяет / ограничение | Статус |
|---|---|---|
| `scripts/tests/query_parity/` | Два реальных сервера, подготовка buckets/scenarios, сравнение query, строгие xfail из `known_failures.txt` (98 непустых записей). `--update-known-failures` переписывает файл. `AW_PARITY_REQUIRE=1` запрещает тихое отсутствие сервера. | статический аудит PASS; полный replay NOT_RUN |
| `scripts/tests/query_parity/servers.py` | Временный HOME/USERPROFILE/XDG, Rust explicit dbpath и no-legacy-import. Windows known folders Local/Roaming не гарантированно изолированы этими переменными. | статический аудит PASS; запуск на хосте NOT_RUN |
| `scripts/tests/integration_tests.py` | Старый smoke поиска aw-server, `--testing`, ожидание, сканирование ERROR. Default testing port может конфликтовать; изоляция пользовательских каталогов недостаточна. | статический аудит PASS; запуск NOT_RUN |
| `scripts/tests/test_makefile_aw_version.py` и packaging/release workflow | Проверки AW_VERSION, getversion, package scripts и release orchestration. GNU make не найден в PATH текущего Windows-сеанса. | статический аудит PASS; packaging/release tests NOT_RUN |
| `scripts/tests/migration_api/` | Независимый inventory, synthetic HTTP fixture и transport-agnostic replay; без зависимостей сервера. | offline PASS; runtime NOT_RUN |

Перенос: сохранить query_parity как специализированный DSL suite и существующий known-failure ledger; запускать в disposable Linux с явными `AW_PARITY_PYTHON_SERVER`/`AW_PARITY_RUST_SERVER`, `AW_PARITY_REQUIRE=1`. Сначала устранить риск обращения к чужим профилям/портам, затем заменить legacy integration smoke на проверяемый startup/readiness/owned listener/shutdown. Packaging запускать в отдельном build workspace с нужным toolchain, без публикации. Полный CI/release, установка и platform matrix не входят в текущий изолированный прогон.

## Воспроизводимость нового harness

Из корня activitywatch, Python 3.11+ (используется `hashlib.file_digest` для capture):

```powershell
python -X utf8 -B scripts/tests/migration_api/inventory.py
python -X utf8 -B scripts/tests/migration_api/test_offline.py -v
python -X utf8 -B scripts/tests/migration_api/capture.py --help
```

`cases.json` — 46 последовательных HTTP cases: info/bucket CRUD, event insert/read/delete/count/filter, heartbeat, query/cache/error, JSON и CSV export, import malformed/cross-origin, settings и различия методов. Значения синтетические; отдельная база для каждого engine, negative pulse вынесен в отдельный bucket после основной последовательности. Добавлены range readback, merge/count, cache до/после удаления и структурные проверки JSON/CSV. `parity.py` связывает event ID с ответом вставки, применяет только явно заданные volatile projections, проверяет полный набор case ID и fixture SHA-256, сравнивает status, content type, выбранные заголовки и canonical JSON/текст. Проверки отдельных полей, количества и значений предотвращают одинаковые null-ответы в критических cases; полнота семантических assertions и отсутствие side effects во всех отрицательных cases остаются открытыми. Типы `synthetic`/`runtime` не смешиваются. Результаты characterization — `MATCH`, `DIFFERENT`, `EXPECTATION_MISMATCH`, `UNASSERTED`; CLI возвращает ненулевой код, если есть не-MATCH. Ни один статус не означает parity PASS: `gate_status=NOT_RUN` всегда, target gate и отдельная классификация различий требуют утверждения. Offline unit tests проверяют механику на явно синтетических ответах, runtime остаётся NOT_RUN.

Запись characterization traces **только в одноразовой Linux VM/контейнере без пользовательских профилей, существующих сервисов, host mounts и внешней сети во время исполнения**. Заранее установить именно baseline Python server в отдельный venv и предоставить именно baseline Rust binary. Сборка/установка и подтверждение внешней изоляции не автоматизированы и здесь не выполнялись. Внешний проверенный build manifest JSON для каждого engine должен содержать `engine`, `source_label` (точный baseline SHA), `executable_sha256`, `artifact_sha256` (hash полного артефакта установки/сборки, для Python включая набор пакетов; для Rust бинарника). Manifest проверяет оператор изолированной сборки до запуска. Сам скрипт сверяет hash executable до запуска и привязывает trace к canonical manifest hash, source hashes и version. Пример команд для такого окружения, traces и manifests вне Git:

```bash
python -X utf8 -B scripts/tests/migration_api/capture.py python /isolated/venv/bin/python --source-label 511c173c0c4ab64d20317e414941d77bcd2a0596 --build-manifest /isolated/python.manifest.json --isolated-linux > /isolated/python.trace.json
python -X utf8 -B scripts/tests/migration_api/capture.py rust /isolated/bin/aw-server --source-label 8a9ae4d3b206d58fbead1808a9fa613c764b05a8 --build-manifest /isolated/rust.manifest.json --isolated-linux > /isolated/rust.trace.json
python -X utf8 -B scripts/tests/migration_api/parity.py /isolated/python.trace.json /isolated/rust.trace.json --python-manifest /isolated/python.manifest.json --rust-manifest /isolated/rust.manifest.json
```

Capture не принимает URL; запускает один явно указанный executable на loopback ephemeral port, исключает стандартные порты, создаёт свежие HOME/XDG/TMP во временном каталоге вне репозитория, Rust получает explicit dbpath и `--no-legacy-import`. До каждого запроса проверяет принадлежность listening socket запущенному PID через `/proc`, проверяет `testing=true`, использует direct HTTP без proxy/redirect, таймаут startup 20 с, socket timeout 5 с, лимит body 1 MiB, cleanup child в finally с terminate/kill timeout. Флаг `--isolated-linux` является декларацией оператора, а не sandbox: остаётся TOCTOU между проверкой сокета и connect, завершение потомков должно обеспечиваться уничтожением всей VM/container. На Windows capture отказывается запускаться. Comparator отвергает runtime без внешних manifests и несовпадающих provenance/source hashes. Соответствие установленного набора Python-пакетов заявленному artifact hash и фактическая внешняя изоляция требуют отдельной проверяемой build/orchestration evidence; сам manifest может быть ошибочным. Runtime traces ещё не сняты, G0 открыт.

### Результаты текущего Windows-прогона

- Python 3.12.10; `inventory.py` exit 0, 23/22 регистрации, три Python-only и один Rust-only route; 23/23 query-функции.
- После независимого review: `python -X utf8 -B -m pytest -p no:cacheprovider --tb=no -q scripts/tests/migration_api/test_offline.py`: 9 PASS, exit 0 (0,12 с). `capture.py --help`: exit 0. Указанные тесты не требуют сервера; `flask`, `flask_restx`, `aw_server` недоступны текущему интерпретатору. `pytest` и `requests` доступны.
- `$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; python -X utf8 -B -m pytest -p no:cacheprovider -q scripts/tests/query_parity/test_harness.py::test_record_report_ignores_skipped_calls`: 1 PASS (0,50 с), exit 0. Проверен существующий offline-тест учёта skipped; серверы не запускались.
- Fixture: 46 cases, SHA-256 `320dde3428959605011f0583466cea553b6f76e92333a246d7220de9f295b1dd`.
- HTTP golden Python/Rust, live parity, full query_parity, auth-enabled matrix, positive/multipart import, route/slash/OPTIONS/static matrix, restart/flush/migration, полный packaging/release и производительность: **NOT_RUN**. Для них не получены status/body/headers; исходные ожидания не заменяют результаты. Частичные legacy packaging tests отдельно описаны в [BENCHMARKS.md](BENCHMARKS.md).

M0.2 и M0.6 подготовлены к runtime-проверке частично: инвентарь и offline harness готовы, golden и изолированное исполнение старых suite остаются открытыми. ROADMAP, QUALITY-GATES и состояние пользовательской установки не менялись.
