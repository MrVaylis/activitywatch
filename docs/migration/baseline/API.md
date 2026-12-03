# M0.2 / M0.6 — контракт API и harness

Статус **PARTIAL**. 01.12.2026 сняты Windows runtime capture закреплённых Python/Flask и Rust/Rocket baseline на синтетических данных; 02.12.2026 повторены в изолированных Linux-контейнерах. Каждый trace содержит 53 HTTP cases. Сравнение дало **16 MATCH / 35 DIFFERENT / 2 EXPECTATION_MISMATCH**, состав 37 различий воспроизведён. Отчёт фиксирует наблюдаемое поведение исторических серверов. `gate_status=NOT_RUN`, G0 остаётся открытым.

## Исходная точка

| Репозиторий | SHA |
|---|---|
| activitywatch | `3b9553f5439e24741ba4264cf2ee7fb32b330fad` |
| aw-client | `7c11f03bb797cfc1faccf3cb277b880fa579c854` |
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
| `scripts/tests/query_parity/servers.py` | Явный профиль testing, отдельные AW_HOME/paths.toml и временные HOME/USERPROFILE/APPDATA/LOCALAPPDATA/XDG, Rust explicit dbpath и no-legacy-import. Loopback, проверка собственного listener до и после запросов, без redirect и environment proxy. | offline/synthetic harness; полный replay обеих реализаций NOT_RUN |
| `scripts/tests/integration_tests.py` | Старый smoke поиска aw-server, `--testing`, ожидание, сканирование ERROR. Default testing port может конфликтовать; изоляция пользовательских каталогов недостаточна. | статический аудит PASS; запуск NOT_RUN |
| `scripts/tests/test_makefile_aw_version.py` и packaging/release workflow | Проверки AW_VERSION, getversion, package scripts и release orchestration. GNU make не найден в PATH текущего Windows-сеанса. | статический аудит PASS; packaging/release tests NOT_RUN |
| `scripts/tests/migration_api/` | Независимый inventory, synthetic HTTP fixture и transport-agnostic replay. Offline compare обходится без зависимостей сервера. | offline PASS, два Windows runtime capture по 53 cases |

Перенос: сохранить query_parity как специализированный DSL suite и существующий known-failure ledger; запускать в disposable Linux с явными `AW_PARITY_PYTHON_SERVER`/`AW_PARITY_RUST_SERVER`, `AW_PARITY_REQUIRE=1`. Сначала устранить риск обращения к чужим профилям/портам, затем заменить legacy integration smoke на проверяемый startup/readiness/owned listener/shutdown. Packaging запускать в отдельном build workspace с нужным toolchain, без публикации. Полный CI/release, установка и platform matrix не входят в текущий изолированный прогон.

## Воспроизводимость нового harness

Из корня activitywatch, Python 3.11+ (используется `hashlib.file_digest` для capture):

```powershell
python -X utf8 -B scripts/tests/migration_api/inventory.py
python -X utf8 -B scripts/tests/migration_api/test_offline.py -v
python -X utf8 -B scripts/tests/migration_api/capture.py --help
```

`cases.json` задаёт 53 последовательных HTTP cases на синтетических данных в отдельной БД каждого сервера. Общий prerequisite `insert-single` отправляет массив из одного Event и связывает назначенный ID с последующими запросами. Отдельные buckets изолируют negative pulse и object insert. Есть readbacks после отклонённых malformed JSON и cross-origin import, проверки metadata/settings и финальный пустой список buckets. Capture останавливается до первой мутации при непустом начальном списке. `parity.py` сверяет полный набор case ID и SHA-256 fixture и сравнивает status, Content-Type, выбранные заголовки и canonical JSON/текст после явно заданных volatile projections. Результаты characterization — `MATCH`, `DIFFERENT`, `EXPECTATION_MISMATCH`, `UNASSERTED`. CLI возвращает 1 при любом результате кроме `MATCH`, а `gate_status` остаётся `NOT_RUN`.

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

Capture не принимает URL; запускает один явно указанный executable на loopback ephemeral port и исключает стандартные порты. Linux создаёт свежие HOME/XDG/TMP под `/tmp`, проверяет принадлежность listening socket PID через `/proc`, применяет child RLIMIT и process-group TERM/KILL cleanup. Windows задаёт переменные для временных пользовательских каталогов и явные storage roots, запускает suspended process внутри Job Object и проверяет listener PID через `GetExtendedTcpTable`. Оба варианта задают profile `testing`, Rust получает explicit dbpath, `--no-legacy-import` и синтетический device ID, используют direct HTTP без proxy/redirect, startup timeout 20 с, socket timeout 5 с, общий deadline 120 с и response limit 1 MiB. Readiness требует `testing=true`, `profile=testing` и nonempty version. Полный trace включает `wire_responses` с разрешённым request, status/reason/version, упорядоченными HTTP header pairs и entity bytes в base64 (без TCP/chunk framing). `responses` остаётся явно нормализованным представлением; comparator повторно воспроизводит binding и projection из raw records, отвергает несовпадение. Пустой body, JSON null, malformed JSON и non-UTF8 различаются. `provenance` содержит измеренные ограничения и readiness evidence. Comparator отвергает runtime без внешних manifests, совпадающих source/artifact hashes, isolation fields или полного wire trace. Остаются TOCTOU между проверкой сокета и connect, риск ошибочного/поддельного внешнего manifest, отсутствие доказательства происхождения build/image из самого trace и отсутствие сетевого egress restriction в Windows-варианте.

### Проверка Windows capture 30.11.2026

- `scripts/tests/migration_api/` — **29 passed** на Windows Python 3.12.10. Включены реальные тесты Windows Job Object, запуск suspended parent с дочерним процессом, подтверждение process-tree membership и завершение дерева через Job Object. `scripts/tests/query_parity/test_harness.py::test_record_report_ignores_skipped_calls` — ещё **1 passed**.
- Проверены AST пяти Python-файлов, `git diff --check`, изоляция временных каталогов, лимиты Job Object, loopback ownership, redaction info body и повторная реконструкция wire trace. Отрицательные тесты подтверждают отказ при raw device ID и несовпадении redaction metadata с provenance.
- На дату этой проверки в стандартных каталогах отсутствовали baseline Python venv, Rust executable и внешние build manifests. Статус runtime capture и differential replay тогда был **NOT_RUN**. Фактический прогон от 01.12.2026 приведён ниже.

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
- На дату этой проверки runtime capture, differential replay, Linux preflight/child lifecycle, полноценная auth-enabled/security, import/export/restart/flush/migration и full legacy query_parity имели статус **NOT_RUN**.

## Windows runtime evidence 01.12.2026

Оба сервера завершили по 53 запроса из одного fixture. В каждом trace есть 53 `wire_responses` и 53 нормализованных `responses`. Офлайн-повтор `parity.py` с обоими манифестами воспроизвёл сохранённый `parity.json` при сравнении разобранного JSON. Exit 1 соответствует найденным расхождениям. В отчёте `trace_kind=runtime`, `evidence_kind=characterization`, `gate_status=NOT_RUN`, всего **16 MATCH / 35 DIFFERENT / 2 EXPECTATION_MISMATCH / 0 UNASSERTED**. В числе совпадений пустые buckets до и после сценария, `count-three=3`, счётчик `4` после malformed JSON и query cache readback `[8.5]` до удаления / `[7.0]` после него.

### Происхождение артефактов и SHA-256

Четыре ZIP получены из gitlinks исторического корня из таблицы «Исходная точка». У каждого ZIP комментарий `git archive` совпадает с закреплённым commit SHA. Списки архивных файлов и байты всех 350 blobs сверены с деревьями этих коммитов (52 aw-client, 90 aw-core, 56 aw-server, 152 aw-server-rust). В обоих манифестах совпадает словарь SHA-256 девяти файлов статического инвентаря из закреплённых исходников. Дополнительно сверены 66 файлов `*.py` установленных пакетов проекта с архивами и повторно измерены hashes обоих локальных артефактов.

Python capture использовал Windows x64 venv на CPython 3.12.10 с `include-system-site-packages=false`. В нём установлены архивные aw-core 0.5.18, aw-client 0.5.15, aw-server 0.14.0 и зависимости из `constraints.txt`. `/api/0/info` сообщил `v0.13.2`, а build log фиксирует версию пакета `0.14.0`. Первая совместная установка получила `ResolutionImpossible`: пакет aw-server запрашивает git-ревизию aw-core `4496e2eec94af4ccf04b13be38d76d8eaaa49725`, а baseline корня закрепляет `d1dc570…`. Успешные логи показывают раздельную установку архивных core/client с Flask-зависимостями и затем архивного server с уже установленными зависимостями. Rust capture использовал x64 `rocket-aw-server.exe`, собранный из архива Rocket. `rocket-build.log` фиксирует dev profile и Rocket 0.5.1, а `/api/0/info` сообщил `v0.14.0 (rust)`. Полный исходный argv pip/Cargo и версия rustc в сохранённых логах отсутствуют. SHA venv покрывает его содержимое, а базовый Python, stdlib вне venv и системные/native библиотеки требуют отдельного provenance.

Артефакты и raw traces хранятся во временном каталоге за пределами Git. В таблице приведены измеренные SHA-256.

| Объект | SHA-256 |
|---|---|
| Fixture `scripts/tests/migration_api/cases.json` | `f40f793136ab3bd5a6589491993192790c156bbef0db5d41e71dcf1e8c08dbbb` |
| `python-client.zip` | `ecf562e04182ea34931a2e5ba3574dcea3b89bc659f07f10101d4f03918c3a34` |
| `python-core.zip` | `2a8f37557d5e6ac6e31621886a540a8b61a4d87220acc165ec2736dea745d6fd` |
| `python-server.zip` | `aca2b7eb6a3f4b37788687f7536cf3eae671d6e2bce0cc6be2892fa0dfa5ad9f` |
| `rocket.zip` | `52b791aa7ffd8ee091bbc22731b2a49aaba0dd751ecc26ba7eff90ab775e15f7` |
| `constraints.txt` | `3f391273e982a2e10ac7cc79d58f33e0332f1bc956b03a515281048ec1721871` |
| Python executable `venv/Scripts/python.exe` | `0b471133e110cfb53a061cad528ce8e517d7b9ac41a0a396c39ad795a487fc14` |
| Python venv, `artifact_sha256` | `d693cfedb5f056e38cdf247e1897e6fa9e5f75ba4fab3d0012d10fd46cf2c1bc` |
| `rocket-aw-server.exe`, executable и artifact | `349d9f0b909b20054542fda0ed63da7ca7bc93acacc79790b503d3e38380aeb9` |
| `python.manifest.json`, байты файла | `2132f19c8a0195e638f105f878f57235393d61550991fceb4071d8b767bc68ea` |
| Python manifest, canonical JSON в trace | `a150128b7986985e7ff1bb386d615392894731711442815b912e5a4b3f691a47` |
| `rust.manifest.json`, байты файла | `6c6bcf4beac35dc3f1e1b27da142036ba485f09d42e78a6c5862d8a1bd80fc7f` |
| Rust manifest, canonical JSON в trace | `0b70ecd5eecee383cf1f9a443c322003104d8200888fd639f9f21b34e98715d3` |
| `python.trace.json` | `738ad017c94920d293ebc1cb13586c58194746d58ea1c57c38f0280abdc8f100` |
| `rust.trace.json` | `8f704164b3bea87e79269094b94278f4d4e5cdc8a63b820c60f3bfedaa813752` |
| `parity.json` | `fa9beea5aff4e72cbb8791d7a5da6ca771c5ce6d38cb5f5f88a2fe86fae405c5` |
| `python-build.log` | `4b8c9a02f81b69fc1ecbd87850fa25663040413f71fb7546d98b0e80d31bba5e` |
| `python-deps.log` | `4e3518d910dce52b4e6b7fcd55b553d304a6d307059386b20d257c46c1b1a845` |
| `python-server.log` | `0ff5b895ce044fb1ce482e4f7ffd38fbf43d5d81374e7a093f2cb53caf5bb65c` |
| `rocket-build.log` | `568d198bf5dac2bbbe53b25062aaea18834de0e99b73e7fd59753b4e5a2b310a` |

### Команды и границы изоляции

Для подготовки артефактов каждый исходный checkout экспортировался командой `git -C <submodule> archive --format=zip -o <archive> <pin>` по историческим gitlinks. После распаковки в отдельные каталоги создан venv через `python -m venv`. Версии транзитивных зависимостей ограничены runtime-группой `aw-server/poetry.lock` с добавлением Windows `tzdata` из `aw-client/poetry.lock`. После установки проверены `pip check` и совпадение установленных Python-исходников с архивами. Основные команды сборки, выполненные из отдельных каталогов:

```powershell
& $venv -I -m pip --isolated --disable-pip-version-check install --no-input --retries 1 --timeout 15 --constraint "$evidence/constraints.txt" "$evidence/python-core" "$evidence/python-client" flask flask-restx flask-cors werkzeug
& $venv -I -m pip --isolated --disable-pip-version-check install --no-input --retries 1 --timeout 15 --no-deps "$evidence/python-server"
& $venv -I -m pip check
cargo build --locked --offline --jobs 1 --target-dir $cargoTarget -p aw-server --bin aw-server
```

`$venv` — `Scripts/python.exe` отдельного окружения. Cargo запускался в распакованном `rocket/`, `CARGO_INCREMENTAL=0`, `RAYON_NUM_THREADS=1`, `AW_WEBUI_DIR` указывал на локальный legacy Vue dist. В этой Windows-среде активен `rustc 1.100.0-nightly (bff8e12ff 2026-08-26)`. Содержимое статических ресурсов не было частью 53 HTTP-сценариев.

Команды воспроизведения из корня checkout в PowerShell 7.4+. `$evidence` указывает на внешний каталог с готовыми артефактами и манифестами. При новом capture сохранять stdout в новые файлы. Последняя команда читает исходные два trace и оба манифеста, сравнение выполняется офлайн.

```powershell
python -X utf8 -B scripts/tests/migration_api/capture.py python "$evidence/venv/Scripts/python.exe" --source-label 511c173c0c4ab64d20317e414941d77bcd2a0596 --build-manifest "$evidence/python.manifest.json" --isolated-windows > "$evidence/python.replay.trace.json"
python -X utf8 -B scripts/tests/migration_api/capture.py rust "$evidence/rocket-aw-server.exe" --source-label 8a9ae4d3b206d58fbead1808a9fa613c764b05a8 --build-manifest "$evidence/rust.manifest.json" --isolated-windows > "$evidence/rust.replay.trace.json"
python -X utf8 -B scripts/tests/migration_api/parity.py "$evidence/python.trace.json" "$evidence/rust.trace.json" --python-manifest "$evidence/python.manifest.json" --rust-manifest "$evidence/rust.manifest.json"
```

Оба trace подтверждают профиль `testing`, временные каталоги пользователя и storage roots, отключённый legacy import и проверенного владельца IPv4 loopback listener. Зафиксирован Windows Job Object с `KILL_ON_JOB_CLOSE`, лимитами 1 GiB на процесс и job, 64 процесса, CPU hard cap `625/10000` на хосте с 16 логическими CPU (эквивалент одного логического CPU), по 60 секунд CPU time на процесс и job. В `info` скрыты `hostname` и `device_id`, исходное тело представлено SHA-256. В обоих trace `host_filesystem_restricted=false`, `registry_access_restricted=false`, `network_egress_restricted=false`. Приложения используют выделенные каталоги, но процесс технически сохраняет доступ к файловой системе хоста, реестру и внешней сети. Между проверкой владельца listener и подключением остаётся окно TOCTOU. Disposable Linux capture в подтверждённой контейнерной изоляции остаётся **NOT_RUN**.

### Два сбоя ожиданий

Здесь и ниже D01–D09 относятся к исторической классификации в [этом документе](#классификация-расхождений). В [PARITY-MATRIX.md](../PARITY-MATRIX.md) используется своя нумерация.

| Case / ошибка | Наблюдение и причина | Исторический класс |
|---|---|---|
| `insert-bulk` / `rust.body` | Fixture ожидает `200 []` от обоих. Python вернул `200 []`. Rocket вернул `200` с двумя записанными Event и назначенными ID. `ServerAPI.create_events` в Python `api.py` после multi-insert намеренно возвращает `[]`, а Rocket `bucket_events_create` в `endpoints/bucket.rs` возвращает `Json(events)` из результата `insert_events`. Последующий `count-three` дал 3 у обоих. | **D02**, историческое различие тела подтверждения записи. Общее ожидание зафиксировало только форму Python. |
| `invalid-limit` / `rust.reject` | Fixture требует 4xx. Python вернул `400` с JSON-ошибкой невалидного `limit` через `_parse_arg(..., int)` в `EventsResource.get`. Rocket вернул `200` и все три события. В `bucket_events_get` параметр имеет тип `Option<u64>`. В Rocket 0.5.1 `FromForm` для `Option<T>` возвращает `Ok(T::finalize(this).ok())`, превращая ошибку разбора `oops` в `None`. Handler передаёт `None` в datastore как отсутствие ограничения. | Кандидат в дефект валидации query-параметра. Исторический **D08** по границе выборки и **D04** по поведению guard на неверном вводе. |

### 35 наблюдаемых различий

В столбце «Наблюдение» ответы приведены в порядке Python → Rocket. Имена исходников относятся к закреплённым архивам.

| Cases | Наблюдение по телу, status и заголовкам | Класс и источник |
|---|---|---|
| `create-bucket`, `negative-pulse-create`, `object-insert-create`, `bucket-delete`, `negative-pulse-cleanup`, `object-insert-cleanup`, `duplicate-bucket` | У шести успешных create/delete `200 {}` с JSON → пустой `200` без Content-Type. У дубля оба `304` с пустым телом, Content-Type отсутствует → `application/json`. | **D02**, историческая форма ACK и заголовка. `BucketResource` и `endpoints/bucket.rs`. Удаление выполнялось в testing, guard `force=1` из **D03** требует отдельного прогона вне testing. |
| `missing-bucket`, `import-cross-origin-readback`, `bucket-deleted`, `deleted-single` | Все четыре возвращают `404`. Для отсутствующего bucket обе стороны возвращают JSON `message` с разными формулировками. После удаления event Python возвращает JSON `null`, Rocket — объект с `message`. | **D02**, историческая форма ошибки чтения. `BucketResource`, `EventResource.get`, Rust `endpoints/bucket.rs` и преобразование datastore errors в `HttpErrorJson`. |
| `delete-single` | `200 {"success":1}` → пустой `200` без Content-Type. | **D02**, историческая форма ACK. `EventResource.delete` и `endpoints/bucket.rs`. |
| `bucket-meta` | Python включает `name:null`, Rocket пропускает `name` и включает объект `metadata`, `events:null` и `last_updated:null`. `created` использует `+00:00` → `Z`. Проверки ID, type, client, hostname и fixture data прошли. | **D08**, optional/null и представление UTC. `BucketResource.get` и Rust `aw-models/src/bucket.rs`. |
| `insert-single`, `get-single`, `limit-one`, `range-one`, `heartbeat`, `heartbeat-merge` | Тела различаются представлением одинакового UTC instant (`+00:00` → `Z`) после fixture projection IDs. В merge обе стороны вернули длительность 5 с, readback дал 4 события. | **D08**, историческая сериализация времени и наблюдение merge. Python `Event.to_json_dict`, Rust `aw-models/src/event.rs` и `endpoints/bucket.rs`. Проверка потери точности требует отдельных входных данных. |
| `query-invalid` | Оба `400` для неизвестной DSL-функции. Python возвращает `type` и `message`, Rocket возвращает `message` с собственным текстом ошибки. | **D05**, историческая форма ошибок DSL. `QueryResource` и `endpoints/query.rs`. |
| `malformed-json`, `bulk-delete-invalid` | Оба запроса отклонены. Python `400` с сообщением обработчика → Rocket `422` с сообщением guard/catcher. В `malformed-json` передано незавершённое JSON-тело из одного байта `{`, а в bulk delete передан boolean вместо integer ID. Счётчик после первого запроса остался 4 у обоих. | **D04**, исторические различия валидации. `EventsResource.post`, `EventsDeleteResource.post`, Rust `ApiJson` и API catchers. |
| `object-insert`, `object-insert-readback` | Валидный одиночный JSON-объект принят Python (`200`, массив из одного Event), Rocket отклонил его (`422`, JSON `message`) как значение неподходящего типа. Счётчик `1` → `0` подтверждает различие записи. | **D04/D08**, различие формата входа с эффектом на состояние. `EventsResource.post` принимает dict и list, `bucket_events_create` использует `ApiJson<Vec<Event>>`. |
| `export-bucket`, `export-all` | Оба JSON содержат map `buckets`. Python исключает event IDs, Rocket включает их. Различаются представление времени и optional metadata. Rocket заключает filename в кавычки и при экспорте всех buckets с единственным bucket использует имя экспорта этого bucket, Python — `aw-buckets-export.json`. | **D07/D08**, wire/schema, форма данных и download header. Python stream export и Rust `BucketsExportRocket`/`export_filename` в `endpoints/util.rs`. Оба wire-ответа подтверждают map вопреки исторической array-схеме. |
| `export-csv` | Оба `200`, одна строка данных и совпадающее тело. Python добавляет `charset=utf-8` к `text/csv`, Rocket заключает filename в кавычки в Content-Disposition. | **D07**, исторический download header. `BucketExportCsvResource` и Rust CSV responder в `endpoints/util.rs`. |
| `import-empty`, `import-invalid` | Для `{"buckets":{}}` Python вернул `200 {"message":"Import successful"}`, Rocket — пустой `200` без Content-Type. Для `{}` Python вернул `400` с сообщением об отсутствующем `buckets`, Rocket — `422` с JSON-ошибкой десериализации этого поля. | **D02/D04**, ACK и валидация. `ImportAllResource.post` и Rust `ApiJson<BucketsExport>`. Rollback, multipart и атомарность **D06** требуют отдельных payloads. |
| `import-cross-origin` | Оба вернули `403`. Python после проверки Origin возвращает JSON `message`, Rocket через CORS guard возвращает HTML. Последующий GET вернул `404` у обоих для bucket из запроса. | **D04**, проверка одного запрета и отсутствия этого побочного эффекта. `_import_origin_allowed`, Rust `endpoints/cors.rs` и регистрация catchers в `endpoints/mod.rs`. |
| `settings-set`, `settings-delete` | POST возвращает `200` с переданным JSON → пустой `201`; GET после POST совпал. DELETE возвращает `405` с JSON `message` и `Allow: OPTIONS, HEAD, POST, GET` → пустой `200`. | **D01/D02/D08**, историческое различие методов и ACK. `SettingsResource` и `endpoints/settings.rs`. Для DELETE сравниваются HTTP-ответы. Отдельный readback после DELETE отсутствует. |
| `bucket-update` | PUT возвращает `200 {}` → `404` с JSON `message`. | **D01**, историческое различие маршрутов. Python регистрирует `BucketResource.put`. В списке монтирования Rust отсутствует PUT bucket. |
| `heartbeat-negative-pulse`, `negative-pulse-readback` | При `pulsetime=-1` Python возвращает `200` с Event и записывает его, Rocket возвращает `400` с JSON `message`. Readback `1` → `0`. | **D08**, кандидат в дефект валидации с подтверждённым эффектом. `HeartbeatResource.post` проверяет конечность, Rocket `bucket_events_heartbeat` также требует неотрицательное значение. |

M0.2 и M0.6 остаются **PARTIAL**. Следующие проверки остаются открытыми: независимая изоляция baseline, полный legacy query suite, auth-enabled матрица, positive/multipart import и rollback, restart/flush/migration и target parity. Утверждённых waiver для обнаруженных расхождений нет. G0 остаётся **OPEN**.

## Воспроизводимый контейнерный baseline 02.12.2026

В `2f4be512f58ed1668f87013c9510086fb7b62e10` добавлены `scripts/tests/migration_api/container_baseline.py`, `Containerfile`, offline regression tests и исторический `workflow_dispatch` [migration-api-baseline.yml](https://github.com/MrVaylis/activitywatch/blob/2f4be512f58ed1668f87013c9510086fb7b62e10/.github/workflows/migration-api-baseline.yml), исключённый из текущего дерева по решению владельца. Повторный запуск — вручную на `trust-test` по [BUILD.md](../BUILD.md). На этапе `prepare` сверяются исторические gitlinks root `3b9553f5439e24741ba4264cf2ee7fb32b330fad`, архивируются только pinned tracked sources четырёх репозиториев и фиксируются SHA-256 lock-файлов: Python `b3f68e8d7f17a5f6c66371e538eb29aa94a01bf0f67b8194553606509eb7cd31`, Rocket `af39ccf5595d809d552f6fa4f256ea875d3c661e3b85ab8e9c8543d7f2855ae5`. Локальный экспорт завершён успешно. Сборка использует immutable base-image digests, Cargo `--locked`, Poetry runtime lock с markers и hashes, установку трёх локальных пакетов `--no-deps`, `pip check` и сравнение установленных `.py` с исходниками. Build-system зависимости и сам базовый образ требуют отдельного provenance; сетевой доступ допускается на стадии сборки, не capture.

Операторский `run` независимо проверяет Docker inspect и создаёт отдельный контейнер на engine: network none, non-root, read-only rootfs, `/tmp` tmpfs, private IPC/cgroup, cap-drop ALL, no-new-privileges, отсутствие host mounts/ports/devices, RAM 1 GiB, swap 0, CPU 1, pids 64. `capture.py --isolated-linux` повторно проверяет фактические границы внутри контейнера перед стартом, сохраняет 53 wire-ответа и provenance, затем оператор проверяет exit code и удаляет контейнеры. SHA-256 evidence и результат повторного сравнения формируются отдельно от статуса gate.

Локальная проверка harness и одного offline legacy query case:

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
python -X utf8 -B -m pytest -q -p no:cacheprovider --tb=short scripts/tests/migration_api scripts/tests/query_parity/test_harness.py::test_record_report_ignores_skipped_calls
```

Результат **36 PASS**, exit 0. Два запуска `gh workflow run migration-api-baseline.yml --repo MrVaylis/activitywatch --ref master` отклонены GitHub с HTTP 422 `Actions has been disabled for this repository`, хотя GET actions/permissions вернул `enabled=true`, а workflow имеет state `active`. CI run ID не получен; причину расхождения ответов API не установили. Настройки репозитория не изменялись. Предложения по всем 37 различающимся cases и дополнительным историческим контрактам — [DECISIONS.md](DECISIONS.md), статус OWNER_APPROVAL_REQUIRED.

### Фактический Linux runtime capture

Вместо недоступного CI создана отдельная временная VMware Workstation VM: Ubuntu 24.04.5 LTS, 2 vCPU, 6 GiB RAM, 30 GiB virtual disk, без shared folders/clipboard и без подключения пользовательского профиля. SHA-256 исходного Ubuntu cloud VMDK `9a1e3959c9f4ad9d4752101fd4ff9a43191fb7d72e61fa20e033f9fd235ce794` совпал с опубликованным HTTPS SHA256SUMS. Сетевой NAT использовался для подготовки образов. Архив только исторических исходников и harness был передан на read-only ISO; внутри VM подтверждён SHA-256 `09560cd25780d7679a2c7e0152f46c8e1872577659441130e86b5b9164108708`. Docker 29.1.3, с установленным buildx. Первый старт VM исправлен заменой vmxnet3 на e1000 после ошибки отсутствующего PCIe-слота, SSH до key exchange закрывался; запуск и получение evidence выполнены через cloud-init/serial. Первый build остановился из-за отсутствующего buildx, повтор после его установки успешен. Ни один из этих сбоев не потребовал ослабления runtime isolation или изменения настроек Windows/GitHub.

Собраны и проверены CPython 3.12.16 (GCC 12.2.0), 66 установленных Python source files, Rust `1.99.0` x86_64-unknown-linux-gnu, Cargo `1.99.0`, dev profile. Python info сообщает `v0.13.2`, Rocket — `v0.14.0 (rust)`. Сборка Cargo по lock завершилась за 1m21s; это техническое время сборки, не benchmark приложения. Два последовательных контейнера одного неизменного образа имели разные container ID, независимо подтверждённые external inspect и внутренним preflight:

| Параметр | Фактический результат у обоих engines |
|---|---|
| Network / host mounts | `NetworkMode=none`, только `lo`, mounts `[]`, запрет host binds/devices/ports проверен |
| Identity / privilege | UID:GID `10001:10001`, hostname `aw-migration`, non-root, CapDrop ALL, capabilities zero, no-new-privileges |
| Storage | read-only rootfs, `/tmp` tmpfs 128 MiB, `rw,noexec,nosuid,nodev`, mount allowlist PASS |
| Namespaces / budgets | private cgroup v2 и IPC, RAM 1,073,741,824 B, swap 0 B, CPU 100000/100000, pids 64 |
| Profile / transport | `testing`, синтетический профиль, owned IPv4 loopback listener, 53 wire-ответа на engine |
| Exit / cleanup | оба `ExitCode=0`, `Running=false`, `OOMKilled=false`, пустые stderr; контейнеры удалены, VM остановлена (`vmrun list`: 0 running VMs) |

| Артефакт | SHA-256 / image digest |
|---|---|
| Python base image | `sha256:5f0cc9bc924d72614831d2b1575de5d7c4114609a0d42ca60dfc2f0abca10dd6` |
| Rust base image | `sha256:114c7a4425406451c2866b6aafe69fe29b1b298832db1277d411ac73c82d04d6` |
| Итоговый image ID | `sha256:380e6894beeead6374681f2aa7bb0b41f201c493447fb4b80131cae3b4de8400` |
| Python executable | `837a48d7afd08447fb43e28b282026fadb59368620072e57e01f66d12977e5ce` |
| Python artifact / venv | `837a8ff75908ced2f7ecd1cee3898a57233d4b3e5085e6ef76307d033f6ae728` |
| Rocket executable / artifact | `76b950df280719863b28033654194159dfad457c7bbabd96f3d29e0a6073b9b1` |
| Python manifest | `8322673d2d30fd03f775e6068fe50a970a3796af218caa682e455fe536786d48` |
| Rocket manifest | `7ffa678c4faaa55e59f4219f6f21cac83e5fd0ef2a086f3ba99d30381779f7c3` |
| Python external isolation | `0e53d7718ac8d5b2757cca0446ee1c7ee7a59ffc9421bd8e99593b3401d0fa22` |
| Rocket external isolation | `cf3596a7a50c9a1300dd4f40f216332fceb960bafdc0b024051df2cccd1e2b8f` |
| Python trace | `5d6040203dc3265e7d4063e13af6fdebe0d6e14f8e3a3e8a53292fa384e3a10d` |
| Rocket trace | `25277a10a291331061d4b6548b5a0b794b7dd99dab0df298385c0c3404072a38` |
| Parity report | `77de369a8bdd13f5332b308cbd5b1861926d40f5ca8aec35651ac17275c167cf` |
| `evidence.tar.gz` (16 768 bytes) | `63e5cbe84580a19820fe3920e8b47d5c6417a465800ceb1147e70a13ee0a6a3f` |

Архив содержит оба trace, manifests, external isolation, exit states, stderr, `parity.json`, `sha256.json` и base-image digests. На хосте архив восстановлен из serial output, SHA-256 и все 11 записей `sha256.json` подтверждены. Независимый офлайн-вызов `parity.compare()` с архивными pinned источниками и обоими манифестами воспроизвёл весь `cases` массив из `parity.json`; у обоих engines ровно 53 `responses` и 53 `wire_responses`, fixture hash `f40f793136ab3bd5a6589491993192790c156bbef0db5d41e71dcf1e8c08dbbb`.

**Результат: 16 MATCH / 35 DIFFERENT / 2 EXPECTATION_MISMATCH / 0 UNASSERTED**. Набор всех 37 отличающихся case IDs совпадает с Windows characterization без добавлений и исключений. `insert-bulk` вновь дал `200 []` против `200` с двумя Event, `count-three` — 3 у обоих. `invalid-limit` вновь дал 400 против 200 со всеми тремя событиями. Валидный одиночный JSON object записан Python (`count=1`) и отклонён Rocket (`count=0`); отрицательный pulsetime записан Python (`count=1`) и отклонён Rocket (`count=0`). Merge вернул duration 5.0 с одинаковым instant. Таким образом, текущий 53-case baseline в заявленной Linux-изоляции выполнен; Windows-наблюдения подтверждены по составу различий и ключевым семантическим проверкам. Это runtime characterization, не target parity или gate PASS (`gate_status=NOT_RUN`). Raw evidence сохранён вне Git в выделенном временном каталоге; его хеши зафиксированы здесь.

G0 остаётся OPEN: owner approval P01–P09, agreed scope/denominator, полный исторический baseline Q1–Q4, согласованный oracle и обязательные дополнительные characterization cases не завершены. Полный target legacy query/API parity, auth-enabled/security, positive/multipart import, rollback, restart/flush/migration проверяются на соответствующих последующих gates (G2/G3/G8). Все требования сохраняются. Доступ к raw evidence из стабильного хранилища на 03.12.2026 не подтверждён (`artifact retrieval: NOT_VERIFIED`). Независимый GitHub-hosted CI прогон исторически не состоялся; новые сборки выполняются вручную на `trust-test`. M0.2/M0.6 остаются PARTIAL; RELEASE_NO_GO.
