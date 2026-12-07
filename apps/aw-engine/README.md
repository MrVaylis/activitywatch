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

## Endpoints

| Method | Path | Назначение |
|---|---|---|
| GET | `/api/v1/health` | liveness без сведений о профиле или данных |
| GET | `/api/v1/info` | версия aw-engine и синтетический `aw_models::Info` |
| GET | `/api/v1/buckets` | список buckets выбранного datastore |
| GET | `/api/v1/buckets/{bucket_id}` | metadata одного bucket |
| GET | `/api/v1/buckets/{bucket_id}/events` | до 100 events одного bucket |
| GET | `/api/v1/buckets/{bucket_id}/events/count` | число events |
| GET | `/api/v1/buckets/{bucket_id}/events/{event_id}` | один event |
| POST | `/api/v1/query` | read-only Query DSL поверх синтетического datastore |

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
проверки Host и Origin применяются и к UI. Query Explorer обращается к реальному
`/api/v1` в синтетическом режиме. Экраны активности пока используют fixture transport.

## Границы

- bind только на `127.0.0.1`, порт по умолчанию `5600`, override через
  `AW_ENGINE_PORT`;
- Host должен быть `127.0.0.1:{port}` или `localhost:{port}`;
- Origin, если передан, должен быть HTTP same-origin с Host;
- не более 16 одновременных запросов и 4 blocking datastore/query tasks;
- request timeout 3 секунды, JSON body до 16 KiB;
- Query DSL ограничен 8 timeperiods, 4 KiB кода, 250 ms и 64 KiB результата;
- без `AW_ENGINE_DB_PATH` datastore создаётся через
  `Datastore::new_in_memory(false)` и заполняется двумя фиксированными
  synthetic events;
- с `AW_ENGINE_DB_PATH` открывается только существующая совместимая БД в
  read-only режиме, без миграций и создания файлов.

Приложение входит в корневой Cargo workspace. Сборка и проверки выполняются
вручную на `trust-test` по [BUILD.md](../../docs/migration/BUILD.md).
Команда `cargo test -p aw-engine` проверяет API без пользовательского профиля.
