# M0.2 / M0.6 — контракт API и harness

Статус: **PARTIAL**. Статический инвентарь и усиленный offline harness подготовлены. Фактический differential replay двух серверов — **BLOCKED / NOT_RUN** на текущем Windows-хосте. Ни один ответ из синтетического набора не является записанным golden-ответом работающего сервера. G0 остаётся открытым.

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
| POST `E` | JSON Event или массив Event | принимает объект и массив | `ApiJson<Vec<Event>>`, ожидает массив; отдельная runtime characterization объекта |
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

`cases.json` — 53 последовательных HTTP cases: info/bucket CRUD, event insert/read/delete/count/filter, heartbeat, query/cache/error, JSON и CSV export, import malformed/cross-origin, settings и различия методов. Значения синтетические; отдельная база для каждого engine, negative pulse и object insert вынесены в отдельные buckets. Общий prerequisite `insert-single` отправляет массив с одним Event, так как Python `EventsResource.post` принимает оба формата, а Rust `bucket_events_create` принимает `ApiJson<Vec<Event>>`, делегируя десериализацию `Json<T>` в `util.rs`. Прежний объект мог оборвать Rust replay до получения ID. Отдельные cases проверяют объект и его side effect (`200/1` для Python, предположение `422/0` для Rust по исходникам). Добавлены readbacks после malformed JSON и cross-origin import с непустым синтетическим payload, metadata/settings assertions и финальный пустой список buckets. Runtime останавливается до первой мутации при непустом начальном списке buckets. `parity.py` связывает event ID с ответом вставки, применяет только явно заданные volatile projections, проверяет полный набор case ID и fixture SHA-256, сравнивает status, content type, выбранные заголовки и canonical JSON/текст. Полнота семантических assertions и отсутствие side effects во всех отрицательных cases остаются открытыми. Типы `synthetic`/`runtime` не смешиваются. Результаты characterization — `MATCH`, `DIFFERENT`, `EXPECTATION_MISMATCH`, `UNASSERTED`; CLI возвращает ненулевой код, если есть не-MATCH. Ни один статус не означает parity PASS: `gate_status=NOT_RUN` всегда, target gate и отдельная классификация различий требуют утверждения. Offline unit tests проверяют механику на явно синтетических ответах, runtime остаётся NOT_RUN.

Linux capture требует заранее подготовленный одноразовый контейнер без пользовательских профилей, существующих сервисов, host mounts и внешней сети во время исполнения. Windows capture использует отдельный временный профиль и Windows Job Object, однако ОС не ограничивает сетевой egress процесса. Для обоих вариантов заранее установить именно baseline Python server и aw-core в отдельный venv и предоставить именно baseline Rust binary. Сборка/установка и проверка образа не выполнялись в этой задаче. Внешний независимо проверенный build manifest JSON для каждого engine содержит `engine`, `source_label` (точный baseline SHA), `executable_sha256`, `artifact_sha256` и `source_tree_sha256` (словарь из `inventory.py`). Для Rust оба hash равны SHA-256 бинарника; для Python `artifact_sha256` вычисляется через `isolation.artifact_hash('python', executable)` по canonical JSON отсортированных записей полного venv (относительные имена, тип записи, SHA-256 файлов, symlink target и hash target-файла). Внешние symlinks допускаются только для interpreter alias внутри `bin`, с совпадающим hash interpreter; system-site-packages запрещены. Проверку baseline commit, чистоты исходников и соответствия сборки исходникам, base interpreter/stdlib, native libraries и immutable image digest выполняет оператор сборки независимо от capture. Из каталога `scripts/tests/migration_api` измерения можно воспроизвести командами:

```bash
python -B -c 'from pathlib import Path; from isolation import artifact_hash,file_hash; p=Path("/isolated/venv/bin/python"); print(file_hash(p)); print(artifact_hash("python",p))'
python -B -c 'from pathlib import Path; from isolation import file_hash; print(file_hash(Path("/isolated/bin/aw-server")))'
python -B -c 'from inventory import inventory; import json; print(json.dumps(inventory()["source_sha256"],sort_keys=True))'
```

Пример команд **внутри заранее проверенного контейнера**, исходники и manifests заранее включены в read-only rootfs. Traces и внешние manifests хранить вне Git. Скрипт сверяет измеренный hash executable и полного артефакта, source hashes и привязывает trace к canonical manifest hash и reported version:

```bash
python -X utf8 -B scripts/tests/migration_api/capture.py python /isolated/venv/bin/python --source-label 511c173c0c4ab64d20317e414941d77bcd2a0596 --build-manifest /isolated/python.manifest.json --isolated-linux
python -X utf8 -B scripts/tests/migration_api/capture.py rust /isolated/bin/aw-server --source-label 8a9ae4d3b206d58fbead1808a9fa613c764b05a8 --build-manifest /isolated/rust.manifest.json --isolated-linux
```

На Windows передать отдельный venv `Scripts/python.exe` и baseline `aw-server.exe`, а manifests и traces хранить вне checkout:

```powershell
python -X utf8 -B scripts/tests/migration_api/capture.py python C:\baseline\venv\Scripts\python.exe --source-label 511c173c0c4ab64d20317e414941d77bcd2a0596 --build-manifest C:\evidence\python.manifest.json --isolated-windows
python -X utf8 -B scripts/tests/migration_api/capture.py rust C:\baseline\aw-server.exe --source-label 8a9ae4d3b206d58fbead1808a9fa613c764b05a8 --build-manifest C:\evidence\rust.manifest.json --isolated-windows
```

Windows launcher создаёт процесс приостановленным, назначает его в Job Object и только затем возобновляет primary thread. Job Object ограничивает дерево процессов, память, CPU rate и процессорное время, а `KILL_ON_JOB_CLOSE` завершает потомков при cleanup. Изолируются `AW_*`, `APPDATA`, `LOCALAPPDATA`, `USERPROFILE`, `HOME`, `TEMP` и `TMP`; проверяется владелец IPv4 loopback listener через `GetExtendedTcpTable`. В trace hostname заменяется синтетическим значением, а строковый device ID при наличии заменяется на `synthetic-device`. Comparator требует точный список redacted fields и сверяет его с provenance metadata. Исходный info body фиксируется SHA-256. `network_egress_restricted=false` явно отражает отсутствие сетевой изоляции Windows. Для строгой изоляции внешней сети используйте Linux-вариант с `--network none`.

После обоих запусков, из корня checkout и с сохранёнными stdout/manifest файлами вне Git, выполнить offline comparator (пути примера для Linux):

```bash
python -X utf8 -B scripts/tests/migration_api/parity.py /isolated/python.trace.json /isolated/rust.trace.json --python-manifest /isolated/python.manifest.json --rust-manifest /isolated/rust.manifest.json
```

`isolation.py` до запуска проверяет `/proc/self/status` (non-root, CapEff/CapBnd=0, NoNewPrivs=1), синтетический hostname `aw-migration`, единственный интерфейс `lo`, private cgroup v2 (`0::/`), конечные cgroup limits (RAM ≤ 1 GiB, swap=0, CPU ≤ 1 core, pids ≤ 64), read-only rootfs, writable tmpfs `/tmp` и allowlist mountpoints. Неожиданные mounts, включая host data/workspace mounts, блокируют запуск; системные proc/sys/dev mount types и стандартные `/etc/{hosts,hostname,resolv.conf}` допускаются. Это проверяемые локальные predicates, а не доказательство происхождения rootfs/namespace; нужны независимые inspect/config/image evidence и отсутствие host devices/binds. Пример **не исполненной** внешней конфигурации Docker для подготовленного образа: `--network none --cgroupns private --memory 1g --memory-swap 1g --cpus 1 --pids-limit 64 --cap-drop ALL --security-opt no-new-privileges --user 65534:65534 --hostname aw-migration --read-only --tmpfs /tmp:rw,nosuid,nodev,size=128m,mode=1777`; не добавлять `-v`, `--mount`, `--device`, `--privileged`, host namespaces, port publishing. Оператор фиксирует immutable image digest и эффективный container inspect (без секретов), после прогона уничтожает контейнер. Внутренние команды выше запускать по одному engine в отдельном контейнере и сохранять stdout снаружи (не пытаться писать `/isolated/*.trace.json` внутри read-only rootfs).

Capture не принимает URL; запускает один явно указанный executable на loopback ephemeral port и исключает стандартные порты. Linux создаёт свежие HOME/XDG/TMP под `/tmp`, проверяет принадлежность listening socket PID через `/proc`, применяет child RLIMIT и process-group TERM/KILL cleanup. Windows создаёт отдельные known folders и storage roots, запускает suspended process внутри Job Object и проверяет listener PID через `GetExtendedTcpTable`. Оба варианта задают profile `testing`, Rust получает explicit dbpath, `--no-legacy-import` и синтетический device ID, используют direct HTTP без proxy/redirect, startup timeout 20 с, socket timeout 5 с, общий deadline 120 с и response limit 1 MiB. Readiness требует `testing=true`, `profile=testing` и nonempty version. Полный trace включает `wire_responses` с разрешённым request, status/reason/version, упорядоченными HTTP header pairs и entity bytes в base64 (без TCP/chunk framing). `responses` остаётся явно нормализованным представлением; comparator повторно воспроизводит binding и projection из raw records, отвергает несовпадение. Пустой body, JSON null, malformed JSON и non-UTF8 различаются. `provenance` содержит измеренные ограничения и readiness evidence. Comparator отвергает runtime без внешних manifests, совпадающих source/artifact hashes, isolation fields или полного wire trace. Остаются TOCTOU между проверкой сокета и connect, риск ошибочного/поддельного внешнего manifest, отсутствие доказательства происхождения build/image из самого trace и отсутствие сетевого egress restriction в Windows-варианте.

### Проверка Windows capture 30.11.2026

- `scripts/tests/migration_api/` — **29 passed** на Windows Python 3.12.10. Включены реальные тесты Windows Job Object, запуск suspended parent с дочерним процессом, подтверждение process-tree membership и завершение дерева через Job Object. `scripts/tests/query_parity/test_harness.py::test_record_report_ignores_skipped_calls` — ещё **1 passed**.
- Проверены AST пяти Python-файлов, `git diff --check`, изоляция временных каталогов, лимиты Job Object, loopback ownership, redaction info body и повторная реконструкция wire trace. Отрицательные тесты подтверждают отказ при raw device ID и несовпадении redaction metadata с provenance.
- Baseline Python venv, Rust executable и внешние build manifests в проверенных стандартных каталогах отсутствуют. Реальный capture, runtime golden и differential replay поэтому **NOT_RUN**. Windows Job Object не обеспечивает запрет внешнего сетевого egress.

### Исторический прогон 29.11.2026

- Python 3.12.10; `inventory.py` exit 0, 23/22 регистрации, три Python-only и один Rust-only route; 23/23 query-функции.
- После независимого review: `python -X utf8 -B -m pytest -p no:cacheprovider --tb=no -q scripts/tests/migration_api/test_offline.py`: 9 PASS, exit 0 (0,12 с). `capture.py --help`: exit 0. Указанные тесты не требуют сервера; `flask`, `flask_restx`, `aw_server` недоступны текущему интерпретатору. `pytest` и `requests` доступны.
- `$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; python -X utf8 -B -m pytest -p no:cacheprovider -q scripts/tests/query_parity/test_harness.py::test_record_report_ignores_skipped_calls`: 1 PASS (0,50 с), exit 0. Проверен существующий offline-тест учёта skipped; серверы не запускались.
- Fixture: 46 cases, SHA-256 `320dde3428959605011f0583466cea553b6f76e92333a246d7220de9f295b1dd`.
- HTTP golden Python/Rust, live parity, full query_parity, auth-enabled matrix, positive/multipart import, route/slash/OPTIONS/static matrix, restart/flush/migration, полный packaging/release и производительность: **NOT_RUN**. Для них не получены status/body/headers; исходные ожидания не заменяют результаты. Частичные legacy packaging tests отдельно описаны в [BENCHMARKS.md](BENCHMARKS.md).

### Дополнительная проверка 29.11.2026 — runtime blockers и усиление harness

- `git submodule status aw-server aw-core aw-server-rust` подтвердил три исходных SHA из таблицы. Python 3.12.10: `importlib.util.find_spec` для `aw_server`, `flask`, `flask_restx` вернул False. `Get-Command docker,podman,nerdctl` не нашёл CLI; стандартный путь Docker Desktop `C:\Program Files\Docker\Docker\resources\bin\docker.exe` отсутствует; `wsl --status` завершился кодом 50, `wsl --list --quiet` показал справку. Windows Rust binary отсутствует в проверенных `aw-server-rust/target/{debug,release}/aw-server.exe`. Это не глобальный поиск артефактов. Подтверждённой disposable Linux-среды, проверенного venv/binary, внешнего build manifest или image/inspect evidence для обеих реализаций нет. Windows не поддерживается capture. Установка, сборка и доступ к пользовательским профилям не выполнялись.
- Текущий fixture: 53 cases, SHA-256 `f40f793136ab3bd5a6589491993192790c156bbef0db5d41e71dcf1e8c08dbbb`. Старые 46 cases и hash выше относятся к предыдущему прогону. Измерение Python venv дополнительно отвергает известные editable installs (`.egg-link`, `__editable__*`, `direct_url.json` с `editable=true`) и внешние path-only записи `.pth`. Исполняемые `.pth` требуют review в независимой сборке.
- Финальная targeted-проверка harness и старого offline query теста, из корня checkout:

  ```powershell
  $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
  python -X utf8 -B -m pytest -p no:cacheprovider -q --tb=short scripts/tests/migration_api/test_offline.py scripts/tests/query_parity/test_harness.py::test_record_report_ignores_skipped_calls
  ```

  **20 PASS**, exit 0, 0,19 с (19 API offline, 1 legacy query harness). Проверены fail-closed Windows preflight, синтетические isolation predicates, mismatch artifact/source/manifest до Popen, Python package digest, editable/path rejection, wire reconstruction/tamper rejection, nonempty profile stop, object/array prerequisite. Никаких серверов в тестах не запущено. `inventory.py` exit 0 (23/22 регистрации, 9 source files), `capture.py --help` exit 0, AST пяти Python файлов и UTF-8 документа PASS, scoped `git diff --check` PASS. Для реального запуска внешняя orchestration должна ограничивать и сам preflight (например, deadline всего контейнера 150 с с гарантированным teardown), поскольку alarm capture применяется после чтения isolation predicates.
- Runtime golden, differential replay, Linux preflight/child lifecycle, полноценная auth-enabled/security, import/export/restart/flush/migration и full legacy query_parity остаются **NOT_RUN**. Конкретные предположения status/body (включая object insert) требуют реальных HTTP-ответов; нельзя считать их golden.

M0.2 и M0.6 остаются PARTIAL: инвентарь и усиленный offline harness готовы, golden и изолированное исполнение старых suite остаются открытыми. ROADMAP, QUALITY-GATES, STATUS и состояние пользовательской установки не менялись.
