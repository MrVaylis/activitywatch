# aw-engine

Первый M3 slice предоставляет отдельный versioned API `/api/v1`. Все ответы
помечены `api_version: "v1"`. По умолчанию данные создаются при старте в новом
in-memory datastore и ответы указывают `mode: "synthetic"`.

Для явного доступа к существующей БД можно задать абсолютный `AW_ENGINE_DB_PATH`.
В этом режиме используется `Datastore::open_read_only`, а ответы указывают
`mode: "read_only"`. Путь не определяется автоматически из профиля. Datastore
открывает существующий файл через `mode=ro&immutable=1`, проверяет поддерживаемую
версию и не создаёт файл, WAL/SHM или миграции. Неподтверждённые версии БД
отклоняются при старте. Из-за `immutable=1` незаписанные в основной файл WAL
frames не видны до checkpoint. Поэтому engine отклоняет файл с любым из
sidecars `-wal`, `-shm`, `-journal` и проверяет готовность worker до начала
обслуживания. Предоставляйте остановленную checkpointed копию и исключите
параллельные writers: отсутствие sidecars само по себе этого не доказывает.
SQLCipher в текущем slice не реализован; наличие `AW_DB_PASSWORD` вызывает
ошибку при старте без вывода значения и без fallback на synthetic/plaintext.

## Native durable профиль

Для записи из Obsidian задайте `AW_ENGINE_WRITE_DIR` — абсолютный путь к новому
пустому каталогу (или ранее созданному native-профилю). Например, в PowerShell:

```powershell
$env:AW_ENGINE_WRITE_DIR = 'C:\ActivityWatch\native-profile'
$env:AW_ENGINE_PORT = '5600'
& '.\aw-engine.exe'
```

Этот режим создаёт собственную SQLite БД `engine.sqlite3`, сохраняет WAL и
`synchronous=FULL` и сообщает `mode: "durable", durable_writes: true` в info.
Не совмещайте его с `AW_ENGINE_DB_PATH`, существующими profile overrides или
legacy БД. Каталог проверяется, повторное открытие требует native-маркера и
таблицы receipts; одновременно допускается только один engine. При отсутствии
файла уже созданного профиля запуск отклоняется. API локальный и доверяет
локальным процессам; он не предоставляет отдельной Bearer-аутентификации.

### Привязка операции к профилю

В durable mode `GET /api/v1/info` возвращает постоянный `profile_id`
(32 шестнадцатеричных символа). Идентификатор сохраняется в БД и не
меняется при перезапуске engine. В synthetic/read-only он равен `null`.
Локальные потребители, сохраняющие операции для повторной доставки,
должны сохранять также этот идентификатор. Используйте отдельный префикс
`/api/v1/profile-bound/` для info, settings, buckets, events (включая
count и event ID), query, heartbeat и receipts, передавая `X-AW-Profile-Id`.
На поддерживаемых маршрутах без
заголовка или с некорректным заголовком возвращается 400; несовпадение
профиля даёт 409. Отдельный префикс не позволяет старому engine молча
принять запрос без проверки идентичности. Обычные v1-маршруты сохранены.
WebUI использует привязанные маршруты для настроек профиля. При явном
desktop attach все native API-запросы WebUI закрепляются за выбранным ID.
Info содержит `embedded_webui`, отражающий наличие встроенного UI.
Идентификатор не является секретом или механизмом авторизации и
копируется вместе с БД; правила восстановления и fork профилей требуют
отдельного решения по P09.

### Durable ACK

Создание bucket через POST принимает `{client, type, hostname: "!local", data}`.
Повтор с теми же metadata безопасен; несовпадение возвращает 409. Мутации
событий в режиме durable:

- `POST .../events`: `{"request_id":"unique-batch-id","events":[{"timestamp":"2025-01-01T10:00:00Z","duration":0,"data":{"eventType":"create"}}]}`;
- `POST .../heartbeat`: `{"request_id":"unique-pulse-id","event":{"timestamp":"2025-01-01T10:00:00Z","duration":0,"data":{"segment":"example"}},"pulsetime":7}`.

Успешный ответ (HTTP 200) имеет форму:

```json
{"api_version":"v1","mode":"durable","durable":true,"bucket_id":"example","receipt":{"request_id":"unique-batch-id","accepted":1,"event_ids":["1"]}}
```

Мутация и receipt с SHA-256 отпечатком нормализованной операции фиксируются
в одной транзакции SQLite. HTTP 200 возвращается после успешного commit.
В рамках одного профиля и bucket повтор того же `request_id` с тем же payload
возвращает исходный receipt без повторной записи; другое содержимое — 409.
После потери ответа можно повторить исходный запрос или прочитать receipt
через GET `.../receipts/{request_id}` (404, если receipt отсутствует). ID
сохранённых событий передаются строками для точности JavaScript. Heartbeat
может обновить существующий event; `accepted` учитывает входные события, а
`event_ids` — только сохранённые после серверной фильтрации приватности.
Receipt — подтверждение операции, а не бессрочная гарантия наличия события
после последующего изменения данных. Ledger хранится в native БД без TTL;
его объём растёт с числом уникальных записей. Это отдельный write-slice,
не завершение ADR-003, G2/G3, миграции legacy-профилей или SQLCipher.

## Endpoints

| Method | Path | Назначение |
|---|---|---|
| GET | `/api/v1/health` | liveness без сведений о профиле или данных |
| GET | `/api/v1/info` | версия aw-engine, mode и durable_writes |
| GET | `/api/v1/buckets` | список buckets выбранного datastore |
| GET | `/api/v1/buckets/{bucket_id}` | metadata одного bucket |
| GET | `/api/v1/buckets/{bucket_id}/events` | ограниченная выдача events с диапазоном и курсором |
| GET | `/api/v1/buckets/{bucket_id}/events/count` | число events в том же диапазоне |
| GET | `/api/v1/buckets/{bucket_id}/events/{event_id}` | один event |
| POST | `/api/v1/buckets/{bucket_id}` | создание bucket (durable) |
| POST | `/api/v1/buckets/{bucket_id}/events` | атомарная запись до 16 events (durable) |
| POST | `/api/v1/buckets/{bucket_id}/heartbeat` | heartbeat с durable ACK |
| GET | `/api/v1/buckets/{bucket_id}/receipts/{request_id}` | сохранённый receipt (durable) |
| POST | `/api/v1/query` | read-only Query DSL поверх выбранного datastore |
| GET | `/api/v1/settings/webui.appearance` | тема выбранного профиля |
| POST | `/api/v1/settings/webui.appearance` | сохранение темы с durable ACK |
| DELETE | `/api/v1/settings/webui.appearance` | удаление настройки с durable ACK |
| GET | `/api/v1/settings/webui.appearance/receipts/{request_id}` | сохранённый receipt настройки |
| GET | `/api/v1/settings/aw-notify.enabled` | разрешение ручных уведомлений |
| POST | `/api/v1/settings/aw-notify.enabled` | сохранение boolean с durable ACK |
| DELETE | `/api/v1/settings/aw-notify.enabled` | удаление разрешения с durable ACK |
| GET | `/api/v1/settings/aw-notify.enabled/receipts/{request_id}` | сохранённый receipt настройки |

### Настройки профиля

Публичный контракт включает `webui.appearance` со значениями
`system`, `light` и `dark`, а также `aw-notify.enabled` (`true`/`false`).
POST принимает `{"request_id":"unique-id","value":"dark"}` либо
`{"request_id":"unique-id","value":true}` для разрешения уведомлений,
DELETE — `{"request_id":"unique-id"}`. Отсутствующая настройка даёт 404;
`null` в POST недопустим. Запись и удаление доступны только в durable mode.
Receipt фиксируется в одной SQLite-транзакции с настройкой. Повтор того же
request_id и нормализованной операции возвращает исходный receipt, не меняя
более новое состояние. При конфликте операции или значения возвращается 409.
После неоднозначного результата допускается прочитать receipt либо повторить
неизменный запрос в том же профиле. Удаление выполняется только по явной команде.
Embedded WebUI позволяет сохранить, применить и удалить тему выбранного профиля;
локальная тема браузера остаётся самостоятельной настройкой.
Отсутствующее или удалённое разрешение уведомлений означает opt-out.
Изменение разрешения в WebUI не запускает Notify автоматически.

### Чтение событий

Параметры `start` и `end` (RFC 3339) необязательны. Выбираются исходные
события, пересекающие включительный диапазон; timestamp и duration не
обрезаются. `limit` — целое число от 1 до 100, по умолчанию 100. Ответ
содержит `events` и `next_cursor` (строка либо `null`). Для следующей
страницы передайте полученный курсор в `cursor` с теми же диапазоном и
bucket. Сортировка: start DESC, end ASC, id ASC. Размер ответа ограничен
512 KiB, поэтому страница может содержать меньше `limit` событий; продолжать
нужно до `next_cursor: null`. Если одна запись превышает лимит, возвращается
явная ошибка. Невалидные параметры дают JSON 400. `events/count` принимает
тот же диапазон. Чтение идёт по текущему состоянию: страницы не образуют
транзакционный snapshot при параллельных изменениях. Курсор передаётся
строкой без преобразования чисел в JavaScript.

Неизвестные API-пути возвращают JSON 404, неподдерживаемый метод известного
пути — JSON 405. Legacy `/api/0` пока не объявляется реализованным или
совместимым. Контракт ответов v1 намеренно отделён от baseline API, поскольку
runtime golden для legacy endpoints ещё не получены.

## Встроенный WebUI

Сборка aw-engine с Cargo feature `embedded-webui` включает статический WebUI
из `webui/build/` в исполняемый файл. Соберите его командой `bun run build:static`
в том же checkout до запуска Cargo. Для запуска достаточно бинарника. Axum
обслуживает `/`, известные маршруты WebUI и выбранные ресурсы на том же loopback
origin, что и `/api/v1`. При стандартной сборке без feature доступен только API.

HTML, favicon и `/_app/version.json` поддерживают условные GET/HEAD по ETag.
Хешированные ресурсы в `/_app/immutable/` имеют годовой срок кэширования.
Отсутствующие ресурсы и неизвестные маршруты получают JSON 404. Стандартные
проверки Host и Origin применяются и к UI. Встроенные экраны Dashboard,
Activity, Timeline, Buckets и Trends читают выбранный datastore через
`/api/v1`; Query Explorer выполняет явные запросы к тому же API. Встроенный
режим не подменяет ошибку сервера fixture-данными. Standalone/dev остаются
демонстрационными режимами с fixture transport. Диапазон чтения WebUI
ограничен 20 000 событий и 16 MiB; при превышении необходимо сузить период.

## Границы

- bind только на `127.0.0.1`, порт по умолчанию `5600`, override через
  `AW_ENGINE_PORT`;
- Host должен быть `127.0.0.1:{port}` или `localhost:{port}`;
- Origin, если передан, должен быть HTTP same-origin с Host;
- не более 16 одновременных запросов и 4 blocking datastore/query tasks;
- request timeout 3 секунды, JSON body до 16 KiB (events/heartbeat до 256 KiB);
- Query DSL ограничен 8 timeperiods, 4 KiB кода, 250 ms и 64 KiB результата;
- без `AW_ENGINE_DB_PATH` и `AW_ENGINE_WRITE_DIR` datastore создаётся через
  `Datastore::new_in_memory(false)` и заполняется двумя фиксированными
  synthetic events;
- с `AW_ENGINE_DB_PATH` открывается только существующая совместимая БД в
  read-only режиме, без миграций и создания файлов.

Приложение входит в корневой Cargo workspace. Сборка и проверки выполняются
вручную на `trust-test` по [BUILD.md](../../docs/migration/BUILD.md).
Команда `cargo test -p aw-engine` проверяет API без пользовательского профиля.
