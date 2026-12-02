# M0.7 — baseline полного состояния профиля и подтверждения мутаций

Статус: статический source-backed inventory, 2026-11-29. Решения владельца и
runtime evidence остаются открытыми. Область: [M0.7/G0](../ROADMAP.md),
[A3/A4/A4.1](../ARCHITECTURE.md), [Q0/Q3/G2/G8](../QUALITY-GATES.md),
[compatibility](../COMPATIBILITY.md), [ADR register](../RISK-REGISTER.md).

## 1. Evidence и границы

Root HEAD `3b9553f5439e24741ba4264cf2ee7fb32b330fad`, ветка master;
проверены исходники checkout и gitlink через `git submodule status`.
Сокращённые SHA: aw-core d1dc570, aw-client 7c11f03, aw-server 511c173,
aw-server-rust 8a9ae4d, aw-qt 00f1db3, aw-tauri c67e23f, aw-notify e5031b1,
awatcher 6e3aeee, aw-watcher-afk e1adf55, aw-watcher-window b14928c,
aw-watcher-input bd3b0a6. Ссылки ниже относительны к этому checkout;
номера строк и функции обозначают точки проверки, а не стабильный API.
**SOURCE** — наблюдение из кода; **TARGET** — требование roadmap;
**OPEN** — решение или evidence ещё отсутствует. Ни один runtime case
не получает PASS по результатам чтения. Реальный профиль, каталоги данных,
ключи, процессы и личные события не исследовались.

## 2. Discovery и ownership

Источник: [STORAGE.md](../../../STORAGE.md), [paths.example.toml](../../../paths.example.toml),
[Python paths](../../../aw-core/aw_core/paths.py), [Python dirs](../../../aw-core/aw_core/dirs.py),
[Rust paths](../../../aw-server-rust/aw-models/src/paths.rs),
[Rust dirs](../../../aw-server-rust/aw-server/src/dirs.rs).

| Приоритет (сверху вниз) | SOURCE: разрешение | Проверка для кандидата |
|---|---|---|
| CLI override конкретного объекта | Rust `--dbpath` задаёт сам файл, `--legacy-dbpath` источник legacy import; Python custom filepath на уровне storage | Оба пути отдельно в manifest, не считать data root источником DB автоматически |
| Переменная категории | AW_DATA_DIR / AW_CONFIG_DIR / AW_LOG_DIR / AW_CACHE_DIR | независимые абсолютные пути |
| AW_HOME | корень + data/config/logs/cache | отдельные тома и конфликт с override |
| [paths] категория | выбранный paths.toml | абсолютность и отсутствие диска |
| [paths] root | root + категория | перенос всех категорий |
| Штатный resolver | platformdirs (Python), dirs (Rust); XDG на Linux | сравнение effective paths каждого модуля |

Discovery file: AW_PATHS_FILE (явный абсолютный путь, отсутствие — ошибка);
иначе системный paths.toml: Windows %LOCALAPPDATA%/activitywatch, Linux
$XDG_CONFIG_HOME/activitywatch (обычно ~/.config/activitywatch), macOS
~/Library/Application Support/activitywatch. Это адрес входа, независимо
от переопределённого config. Rust data/config на Windows штатно используют
%LOCALAPPDATA%/activitywatch; v0.14.0 ошибочно использовал %APPDATA%.
Python platformdirs имеет также вложенный activitywatch/activitywatch.
Linux использует XDG data/config/cache, legacy логи имеют собственные
правила совместимости. Не экстраполировать desktop на Android (Rust dirs
имеет отдельный Android data dir).

| Профиль | SOURCE | Риск / target |
|---|---|---|
| default / пустой AW_PROFILE | appname activitywatch, bare имена, обычный порт 5600 | не путать с именованным |
| named | appname activitywatch-&lt;name&gt;; override roots содержат profiles/&lt;name&gt;; bare имена | валидировать имя и физическую изоляцию, порт должен быть настроен |
| testing | при полностью переопределённых data+config изолирован; иначе новый activitywatch-testing при наличии нового root или отсутствии legacy markers; legacy shared root сохраняет -testing suffix | частичный override, обе истории, не объединять автоматически |
| research | build identity патчей Qt/Tauri, default research и порт 5667 | не подменять default; preserve privacy preset и disabled state |

Источники: [Qt profile](../../../aw-qt/aw_qt/profile.py),
[Qt config](../../../aw-qt/aw_qt/config.py) (profile-specific ports, fallback
config-<profile>.toml / [server-<profile>]), [Tauri profile](../../../aw-tauri/src-tauri/src/profile.rs)
(CLI --profile выше AW_PROFILE; --testing конфликтует с несовместимым CLI),
[research patch](../../../scripts/patch_research_edition_profile.py).
Tauri требует начальную букву, Rust server допускает начальную ASCII
букву или цифру (dirs.rs 1036–1066). Различия в валидации имён и fallback альтернативных оболочек требуют
согласования ADR-002; STORAGE.md подтверждает интеграцию комплекта aw-qt,
а aw-tauri/awatcher обозначает отдельной проверкой.

Rust [main](../../../aw-server-rust/aw-server/src/main.rs) (494–540):
обычный DB path вычисляется для профиля, explicit dbpath отключает
автоимпорт по умолчанию; auto legacy import только default без dbpath;
`--import-legacy` явно включает импорт вне auto-default сценария;
`--legacy-dbpath` только задаёт источник и сам импорт не активирует.
`--no-legacy-import` имеет приоритет.
Импортёр [legacy_import.rs](../../../aw-server-rust/aw-datastore/src/legacy_import.rs)
48–82 выбирает explicit override непосредственно; иначе существующий
aw-server/peewee-sqlite.v2.db в configured default data root, затем
%LOCALAPPDATA%/activitywatch/activitywatch/aw-server/peewee-sqlite.v2.db
на Windows или dirs::data_dir()/activitywatch/aw-server/peewee-sqlite.v2.db
на остальных ОС. Это discovery импортёра, не перечень всех возможных
профилей и не доказательство наличия файла.
[dirs.rs](../../../aw-server-rust/aw-server/src/dirs.rs) (203–338,
380–765, 1086–1230) содержит выбор/миграцию исторически misplaced
v0.14.0 каталогов, ranking именно целевого файла и recovery sources.
Не запускать эти функции при инвентаризации: они могут создавать каталоги,
открывать или мигрировать БД. AW_ALLOW_EMPTY_DATA=1 отключает guard
отсутствующей целевой DB при найденном штатном источнике, но не обнаруживает
произвольный старый override. Python require_existing_database_copy
имеет аналогичный ограниченный guard.

TARGET: authoritative source задаётся подтверждённым профилем, resolved
paths snapshot и выбранным файлом, а не размером/mtime. Несколько
кандидатов, недоступный том, alias/junction/symlink, ACL, неподдерживаемая
ФС и unknown recovery outcome блокируют переключение. Writer lock должен
учитывать физическую идентичность файла/тома и действующего writer, старый
автозапуск останавливается перед передачей. Источник и все sidecars
(-wal/-shm/-journal) принадлежат одной истории. Копирование активной
SQLite одним файлом недопустимо; согласованная остановка или SQLite
backup API, проверка integrity и семантики. В M0 только схема discovery,
authoritative файл реальной установки намеренно неизвестен.

## 3. Полное состояние профиля: manifest inventory

В колонке «проверка» указан TARGET для синтетического rehearsal, не
выполненная проверка. Для каждого объекта manifest хранит logical ID,
source resolver/path (относительный или редактированный), profile ID,
schema/format version, классификацию, presence/absence, file hash или
semantic digest, migration policy, verification result и recovery action.
Хеши реальных личных данных и ключей в evidence не включаются.

| ID / состояние | SOURCE / формат и происхождение | Политика / проверка и recovery |
|---|---|---|
| P01 discovery/config roots | paths.toml, env, CLI, [STORAGE](../../../STORAGE.md) | preserve precedence; сравнить resolved roots и identity; при конфликте остановиться |
| P02 Rust история | data/aw-server-rust/sqlite.db или sqlite-testing.db, manual dbpath, WAL/journal, recovery copies; [schema](../../../aw-server-rust/aw-datastore/src/datastore.rs), [dirs](../../../aw-server-rust/aw-server/src/dirs.rs) | согласованный snapshot; schema/row counts, semantic hash, integrity; исходник неизменяемый |
| P03 Python история | data/aw-server/peewee-sqlite[-testing].v2.db (default storage), sqlite[-testing].v1.db (optional), [config](../../../aw-server/aw_server/config.py), [peewee](../../../aw-core/aw_datastore/storages/peewee.py), [sqlite](../../../aw-core/aw_datastore/storages/sqlite.py) | различить обе схемы и custom path; не считать любой Python SQLite автоматически импортируемым; reconciliation и mapping ID |
| P04 настройки server/UI | Python config/aw-server/settings.json или settings-testing.json через [Settings](../../../aw-server/aw_server/settings.py) 25–39; Rust key_value namespace settings.* через [settings endpoints](../../../aw-server-rust/aw-server/src/endpoints/settings.rs) | сохранить все ключи, типы JSON, отсутствие vs null, неизвестные значения; мигрировать отдельно от событий; сравнение canonical JSON |
| P05 категории/views/preferences | [webui settings](../../../aw-server-rust/aw-webui/src/stores/settings.ts) хранит classes/category_sets/views и остальные preferences, server wins, localStorage fallback | отдельная классификация browser-origin state и fallback; сохранить исходный набор/порядок правил, темы, locale, device/time settings; не перезаписывать server defaults |
| P06 privacy/exclusion | [privacy engine](../../../aw-server-rust/aw-datastore/src/privacy_filter.rs), [worker](../../../aw-server-rust/aw-datastore/src/worker.rs), [watcher filters](../../../awatcher/watchers/src/config/filters.rs) | preserve effective rules, opt-in/deny, порядок применения и unknown rules; запрет collection/export до проверки |
| P07 identity | Python [get_device_id](../../../aw-server/aw_server/api.py), Rust [device_id.rs](../../../aw-server-rust/aw-server/src/device_id.rs) и CLI --device-id; bucket hostname/data.device_id | сохранить файл device_id и explicit override, mapping peer/bucket; никакого нового ID для старой истории |
| P08 server/client config | [Rust config](../../../aw-server-rust/aw-server/src/config.rs), [Python config](../../../aw-server/aw_server/config.py), [client config](../../../aw-client/aw_client/config.py) | сохранить TOML, endpoint/port/auth, CORS/Host/origin и custom pages; secret refs отдельно; не расширять доступ |
| P09 launcher/profile | [Qt config](../../../aw-qt/aw_qt/config.py), [Qt manager](../../../aw-qt/aw_qt/manager.py), [Tauri manager](../../../aw-tauri/src-tauri/src/manager.rs), [awatcher config](../../../awatcher/src/config.rs) | сохранить module_args, порядок запуска, explicit disabled, profile selection, autostart intent, custom modules; lock/PID проверять и пересоздавать, не копировать как действующий |
| P10 collectors | [AFK config](../../../aw-watcher-afk/aw_watcher_afk/config.py), [window config](../../../aw-watcher-window/aw_watcher_window/config.py), [awatcher config](../../../awatcher/watchers/src/config.rs), [input module](../../../aw-watcher-input) | сохранить polling/threshold/filter/opt-in и custom args; runtime last sample реконструировать; permissions заново проверить, не обходить OS |
| P11 Python pending queue | [client.py](../../../aw-client/aw_client/client.py) 651–688: data/aw-client/queued/&lt;client&gt;[suffix].v&lt;VERSION&gt;.persistqueue, FIFOSQLiteQueue auto_commit=False, custom path, current pending | остановить producer/sender; согласованный snapshot очереди, order/bucket/action/payload semantic check, in-flight ambiguous; не считать HTTP 2xx гарантией commit |
| P12 Rust pending queue | [queue.rs](../../../aw-server-rust/aw-client-rust/src/queue.rs) 235–252, 653–748: aw-client/queued/&lt;name&gt;[-testing].v1.jsonl + .offset (число доставленных строк), temp+sync_all+rename, directory sync Unix only | сохранить пару очередь/offset и recovery state, порядок и неподтверждённые записи; проверить fsync/rename для Windows отдельно |
| P13 sync | [dirs](../../../aw-server-rust/aw-sync/src/dirs.rs), [staging](../../../aw-server-rust/aw-sync/src/staging.rs), [sync wrapper](../../../aw-server-rust/aw-sync/src/sync_wrapper.rs), [v2](../../../aw-server-rust/aw-sync/src/v2/mod.rs), [report](../../../aw-server-rust/aw-sync/src/report.rs): config.toml, sync directory hostname/device_id/sync.db или исторический test.db + sidecars, v2 devices/device_id/manifest.json + generation JSONL.zst, last-sync-report.json | inventory local staging, peer/generation IDs, cursors/receipts/reports, exclusions, pull/push mode; freeze remote writes, verify hashes/peer identity, reconcile pending, no resend without policy |
| P14 notify | [dirs](../../../aw-notify/src/dirs.rs), [lease](../../../aw-notify/src/lease.rs) 28–155: config.toml, lease.json with desired/effective state, heartbeat, last successful delivery/payload | preserve enabled/disabled and receipt; lease staleness/runtime identity re-evaluated; no duplicate notification on recovery; sensitive payload never logged |
| P15 stopwatch | Rust bucket type general.stopwatch, [worker](../../../aw-server-rust/aw-datastore/src/worker.rs) 311, 725–821; UI settings and events | preserve event IDs/times/data incl running/manual timers; verify state across restart and partial edit |
| P16 encrypted state / auth | [main](../../../aw-server-rust/aw-server/src/main.rs) 380–395, 544–577; [datastore features](../../../aw-server-rust/aw-datastore/Cargo.toml) | retain mode/key reference and access policy, key material via protected channel only; synthetic wrong/missing/correct key tests |
| P17 logs/cache/assets | [STORAGE](../../../STORAGE.md), [Python dirs](../../../aw-core/aw_core/dirs.py), [Rust dirs](../../../aw-server-rust/aw-server/src/dirs.rs), A5 custom pages | logs preserve per policy/rotation; cache rebuild only classified derived items, preserve user-owned pages/assets and custom config; check path permissions and asset references |
| P18 OS integration | [Qt manager](../../../aw-qt/aw_qt/manager.py), [Tauri manager](../../../aw-tauri/src-tauri/src/manager.rs), [manual build](../BUILD.md) | inventory installed edition/version, launcher/autostart/permissions and feature availability; reinstall only authorized; stale process state excluded |

**Исключения из общей изоляции, подтверждённые исходниками.**
Rust queue default_queue_path использует profile-aware configured data root,
но без override выбирает Windows %LOCALAPPDATA%/activitywatch/activitywatch
или dirs::data_dir()/activitywatch на остальных ОС; имя очереди зависит
от testing bool. Named profile без override может разделять путь очереди.
aw-notify configured_root также добавляет profiles/&lt;name&gt;, но штатные
fallback config/log/state не добавляют profile suffix: config —
dirs::config_dir()/activitywatch/aw-notify/config.toml; state —
Linux $XDG_STATE_HOME/activitywatch/aw-notify (fallback ~/.local/state),
Windows %LOCALAPPDATA%/activitywatch/aw-notify,
macOS ~/Library/Application Support/activitywatch/aw-notify. Для lease
добавляется lease.json. Источник [notify dirs](../../../aw-notify/src/dirs.rs)
68–188. Для обоих модулей collision/isolation остаётся отдельным
обязательным rehearsal; единый resolver ADR-002 должен учесть исключения.

Browser/WebView inventory включает отдельные origin-local значения:
[locale](../../../aw-server-rust/aw-webui/src/i18n/index.ts),
[Home](../../../aw-server-rust/aw-webui/src/views/Home.vue)
(nudge/engagement counters), [AI summary config](../../../aw-server-rust/aw-webui/src/util/aiSummary.ts),
[multidevice note](../../../aw-server-rust/aw-webui/src/util/multideviceNote.ts),
[supporter settings](../../../aw-server-rust/aw-webui/src/views/settings/SupporterSettings.vue);
[watcher liveness](../../../aw-server-rust/aw-webui/src/components/WatcherLivenessBanner.vue)
использует sessionStorage aw-watcher-dismissals (transient session state).
Сохранять согласованные persistent preferences отдельно от session state;
не экспортировать реальные origin storage или credentials в evidence.

Неизвестный файл/ключ не классифицируется автоматически как cache.
Manifest допускает дополнительные opaque user state entries: preserve and
inspect on isolated fixture; unresolved state blocks cutover. OS-specific
browser/WebView storage, exact per-watcher state and external custom modules
need per-platform fixture enumeration; static source inventory cannot prove
absence of other user-generated data.

## 4. Legacy schema и encryption

| Формат | SOURCE: schema | Миграция / ограничения |
|---|---|---|
| Python Peewee v2 | bucketmodel: key, id, type, client, hostname, created, nullable name и datastr; eventmodel: id, bucket_id, timestamp, duration, datastr; [models](../../../aw-core/aw_datastore/storages/peewee.py) | legacy importer читает bucketmodel/eventmodel; сохранить timestamp/duration, JSON и bucket relationship; не переносить Python settings через event import |
| Python sqlite v1 | buckets(rowid,id,name,type,client,hostname,created,datastr), events(id,bucketrow,starttime,endtime,datastr), timestamps integer microseconds UTC; [schema](../../../aw-core/aw_datastore/storages/sqlite.py) 15–65 | отдельный fixture/adapter; отличать от Rust даже при одинаковых именах таблиц |
| Rust v0–6 | v0 init; v1 buckets(id INTEGER PK,name UNIQUE,type,client,hostname,created), events(id INTEGER PK,bucketrow,starttime,endtime,data); v2 bucket data; v3 migration; v4 key_value(key,value,last_modified); v5 composite bucketrow/starttime/endtime index; v6 endtime-first composite index. [schema](../../../aw-server-rust/aw-datastore/src/datastore.rs) 25–300, 596–648 | latest v6; read-only peer supports v4–6 (identical columns, different indices); v0 recovery inference; writer migrates; event timestamps nanos in Rust, precision mapping from legacy explicit; version/columns/index/integrity checks |
| Legacy import/recovery | [legacy_import](../../../aw-server-rust/aw-datastore/src/legacy_import.rs), [recovery](../../../aw-server-rust/aw-datastore/src/recovery.rs), [ensure_legacy_import](../../../aw-server-rust/aw-datastore/src/datastore.rs) 770–799 | first-init vs explicit reimport; fixture for absent legacy, competing sources, invalid rows, interrupted import; identify which source represented, no silent partial loss |
| SQLCipher | default bundled SQLite; encryption = rusqlite/bundled-sqlcipher + zeroize (OpenSSL), encryption-vendored = bundled-sqlcipher-vendored-openssl + zeroize; [Cargo](../../../aw-server-rust/aw-server/Cargo.toml), [datastore Cargo](../../../aw-server-rust/aw-datastore/Cargo.toml) | separate features/build targets; SQLCipher exact runtime version/compat PRAGMAs and encrypted reader/backup interoperability OPEN; no plaintext fallback |

Rust main rejects empty password and AW_DB_PASSWORD with binary lacking
encryption feature. [Worker](../../../aw-server-rust/aw-datastore/src/worker.rs)
401–433 sets key and checks database readability (PRAGMA key alone cannot
validate password); writable connection requests WAL, warns and continues
if WAL unavailable, sets synchronous=FULL. Read-only peers do not change
journal/synchronous settings. SOURCE: при заданном пароле отдельный read-only
query handle отключён, запросы обслуживает writer ([main.rs](../../../aw-server-rust/aw-server/src/main.rs), 545, 582–596).
Это необходимо учитывать при сравнении plaintext/encrypted workload.
Existing plain quick_check helpers are not
evidence of encrypted integrity. TARGET: correct/wrong/missing key,
unsupported binary, wrong mode, existing encrypted data, WAL/checkpoint,
encrypted snapshot/restore, read-only peer, migration across supported
SQLCipher versions. Assert no plaintext data, no empty replacement and
no source modification. Pin actual cipher/library version from synthetic
artifact, never print key or actual database header.

Semantic verification: canonical logical tuples (bucket metadata including
device_id; event bucket, ID/mapped ID, start/end/duration, recursively
canonical JSON; settings key/value/absence/last_modified where meaningful),
counts and SHA-256 per object with deterministic ordering. Do not collapse
duplicate identical events: compare multiplicities and explicit ID mapping.
Use integer/timezone-safe conversions and test rounding, DST, negative/
overflow timestamps. Compare deletion sets and updated values, not counts
alone. Physical backup hash includes a consistent snapshot; semantic hash
permits format/index changes. Preserve original backups until accepted.

## 5. ACK contract — current implementation

Classification: **C** = code waits for successful transaction commit
(power-loss properties remain untested); **A** = accepted before commit is
possible; **N** = successful no-op/filter drop; **M** = mixed/partial
multi-operation; **U** = durability not proven. A lost response after
commit is ambiguous for every mutation. Sources: [Rust worker](../../../aw-server-rust/aw-datastore/src/worker.rs)
518–634, 640–909, [datastore](../../../aw-server-rust/aw-datastore/src/datastore.rs),
[bucket endpoints](../../../aw-server-rust/aw-server/src/endpoints/bucket.rs),
[settings endpoints](../../../aw-server-rust/aw-server/src/endpoints/settings.rs),
[import endpoint](../../../aw-server-rust/aw-server/src/endpoints/import.rs).

Rust writer shares transaction across requests. Ordinary response sent
before tx.commit; forced commit/quit response deferred until success.
Batch closes on timeout (15 seconds, monotonic; after first request),
>100 uncommitted events, forced commit or quit. A commit error returns
error to deferred ACK and logs loss for earlier ACKs; privacy engine
restored to pre-transaction state. This window is neither a strict loss
bound nor proof of recovery. Reader snapshots are per request.

| Mutation | Rust baseline ACK and source | TARGET invariant / retry |
|---|---|---|
| create bucket (POST bucket) | C on CreateBucket success, attached import events same request; existing bucket response may be no change | same ID + same metadata replay; conflict for incompatible identity |
| update bucket metadata (PUT bucket) | отдельного PUT/patch route нет в Rust bucket endpoints; Python PUT существует | зафиксировать parity gap; версионировать явную поддержку/отказ, не подменять успешным create |
| delete bucket (DELETE bucket) | C on success; heartbeat cache invalidated | cascade and tombstone/reconciliation, no resurrection by stale queue |
| insert events (POST events, single/batch) | A except stopwatch; privacy filter may return N | stable operation identity, all-or-explicit-partial, retry without duplicate |
| update event (POST events with ID) | A except stopwatch; INSERT OR REPLACE, validate global event ID ownership before writing (datastore 967–1022) | same-bucket identity, conflict/precondition, no move to other bucket; failed batch must not leak partial writes |
| heartbeat incl extend/update/insert | A except stopwatch; filtered event returns cached/incoming event as N; merge in datastore | preserve pulsetime, timestamp ordering, merge and returned identity, out-of-order and replay |
| delete event single/batch | A except stopwatch; clears last heartbeat cache | no resurrection; replay delete reports consistent outcome, verify exact IDs |
| import JSON/multipart | M: new bucket create C including attached events; existing bucket dedup/merge via insert A (unless stopwatch); loop across buckets, no whole-request transaction | explicit durable per-item receipts or atomic whole import (ADR); conflict/retry mapping, partial result |
| set/delete settings | C: SetKeyValue/DeleteKeyValue force commit; POST null stores JSON null, DELETE removes key; privacy state refreshed; SetKeyValueAndCommit/SetJsonFieldAndCommit C, latter reads inside transaction | JSON version/conflict policy, absence/null/delete, privacy applied before further capture; verify committed state |
| stopwatch insert/update/heartbeat/delete | C for general.stopwatch; N if filter drops all | all manual timer edits acknowledged after commit; multi-step workflows need explicit atomic or partial result |
| rename bucket / migrate hostname / migrate test names | C for successful rename or nonzero migrated count; N for zero; error can follow partial changes (worker comment on test migration) | preserve mapping, atomic or journaled restart, handle partial error/rollback |
| ForceCommit / Close | C on commit success (Close requests WAL checkpoint before response); not proof checkpoint success or storage hardware persistence | drain + readback receipt and explicit failure; no implied durability of excluded side effects |
| RefreshPrivacyFilter / reload buckets / query | runtime changes or reads, no independent durable mutation; query may force commit | distinguish from storage ACK |

Python references: [ServerAPI](../../../aw-server/aw_server/api.py) 282–448,
491–664, 726–730; [Peewee](../../../aw-core/aw_datastore/storages/peewee.py)
170–446; [SQLite](../../../aw-core/aw_datastore/storages/sqlite.py)
72–133, 188–418; [settings](../../../aw-server/aw_server/settings.py) 59–120,
[REST routes](../../../aw-server/aw_server/rest.py) 198–264, 603–629.

| Mutation | Python baseline ACK |
|---|---|
| create/update/delete bucket | Peewee statements autocommit outside outer transaction; delete events then bucket in separate statements, M on failure; SQLite explicit commit C |
| insert/update events | Peewee insert_one/many atomic IMMEDIATE, replace uses scoped update; C at transaction/statement return subject to effective PRAGMAs; SQLite conditional commit A by default |
| heartbeat | merges via replace/replace_last or insert; inherits backend ACK, cached state not durable; no-write branch N |
| delete single/multiple | Peewee scoped delete statement, multi-delete loop M; SQLite delete() 340–346 executes DELETE without calling commit or conditional_commit, A even when lazy commit disabled; replace() calls conditional_commit. No API-wide durable receipt |
| import | API imports across buckets with rollback logic, backend-specific operations; M/U, no single all-profile atomic ACK |
| settings set/delete semantics | Python POST null removes key, false/0/empty values preserved; no separate DELETE in SettingsResource. JSON temp write, fsync(file), os.replace then in-memory state; U for power loss (parent directory durability not proven) |
| stopwatch | inherits Python event backend operations; dedicated Rust commit condition not established for Python |

Peewee explicitly requests WAL (no synchronous override at initialization).
SQLite optional Python lazy commit uses >50 statements or >10s checked
inside conditional_commit, no proof of autonomous timeout flush from this
code. Default server uses Peewee. In-memory storage is not durable.
Atomic rename, transaction success, HTTP success and physical-media
durability are different evidence levels.

### Non-HTTP mutations

| Operation | Current evidence | Target ACK |
|---|---|---|
| queue enqueue/dequeue | Python persistqueue task_done and current request; Rust JSONL temp sync/rename; network response can precede server commit | durable local enqueue receipt; dequeue only after durable server receipt or explicit accepted-loss policy; ambiguous state retained |
| sync pull/push/staging / peer manifests | [sync sources](../../../aw-server-rust/aw-sync/src), reports are separate from DB | durable local commit and manifest generation receipts, reconcile peer conflict; no acknowledgement of remote receipt from local report alone |
| notify send/lease | [lease.rs](../../../aw-notify/src/lease.rs) temp+rename and last delivery fields; send and receipt distinct | distinguish delivered, receipt stored, ambiguous; no silent replay of ambiguous notification |
| config/module toggle/autostart/profile | shell config and OS effect separate ([Qt config](../../../aw-qt/aw_qt/config.py), [Tauri config edit](../../../aw-tauri/src-tauri/src/config_edit.rs)) | durable settings/desired state, separately verify OS effective state; failure recover prior config |
| migration/backup/restore | recovery transaction and file migration, not a cross-profile transaction | durable phase journal, verified manifest/hash/ownership before switch, preserve old backup |

## 6. TARGET ACK protocol (ADR-003 OPEN)

Define rejected (no mutation or explicit partial), accepted (queued,
not durable), committed/durable (successful durable transaction/receipt),
ambiguous (outcome unknown to caller), and explicit filtered/no-op.
For new durable operations 2xx only after commit/receipt, including
delete/import/settings/stopwatch. Existing incompatible 2xx requires a
versioned or explicitly negotiated contract; status codes, operation IDs,
receipt retention, retry horizon, queue bounds, backpressure, conflict
resolution and import atomicity remain OPEN. No unbounded retry or payload
dedup across unrelated events. Count accepted-but-not-durable and age
separately, include failures and ambiguous outcomes in denominator.

For every mutation above: before commit crash, after commit/before reply,
lost reply/retry, duplicate identity, distinct equal payload, conflicting
identity, out-of-order heartbeat, concurrent read/write, disk full,
permission denied, disconnect and restart. Compare exact durable receipts
with fresh independent readback; assert zero loss/resurrection, explicit
partial result and no false durable ACK. Separate process crash from
OS/power fault, backup failure, physical-media failure. Test privacy
drop/redact and settings visibility under rollback. Existing tests are
candidate evidence only: [close durability](../../../aw-server-rust/aw-datastore/tests/close_durability.rs),
[datastore tests](../../../aw-server-rust/aw-datastore/tests/datastore.rs),
[JSON settings](../../../aw-server-rust/aw-datastore/tests/json_settings.rs),
[API](../../../aw-server-rust/aw-server/tests/api.rs),
[queue](../../../aw-server-rust/aw-client-rust/tests/queue.rs),
[Python lazy commit](../../../aw-core/tests/test_sqlite_lazy_commit.py).

## 7. OS / architecture / optional feature matrix

HISTORICAL SOURCE: [release workflow at 48c6132](https://github.com/MrVaylis/activitywatch/blob/48c6132a260bc293ed4f75394339fb3d4ebc43de/.github/workflows/release.yml)
485–533 (Qt), 1197–1242 (Tauri), 1643–1648 (architecture naming),
[ABI gate](../../../scripts/package/host-abi-gate.sh),
[PE gate](../../../scripts/package/assert-windows-pe-arch.py),
[watchers](../../../awatcher/watchers/src/watchers.rs),
[Android JNI](../../../aw-server-rust/aw-server/src/android/mod.rs).
Historical CI configuration is build intent, not evidence of released artifact or
supported OS version. All rows runtime NOT_RUN. Target scope proposals
require owner confirmation (COMPATIBILITY.md).

| OS / architecture | Legacy packaging source | Optional features / required candidate proof | Scope |
|---|---|---|---|
| Windows x64 | windows-latest Qt/Tauri; installer/portable, PE gate | AFK/window/input opt-in, lock/sleep/session, notify/sync, Qt/Tauri WebView, autostart, NTFS alias/ACL, SQLCipher | proposed required |
| Windows ARM64 | windows-11-arm Tauri experimental, Python 3.12; architecture normalization | native PE machine, no accidental x64 payload, collector compatibility, same profile/ACK gates | OPEN experimental |
| macOS Apple Silicon | macos-latest Qt/Tauri, signed/notarized DMG | accessibility/input permissions, native arch, WebView, launch item, notify/sync, SQLCipher | proposed required |
| macOS Intel x64 | macos-15-intel Qt/Tauri full matrix | same as Apple Silicon on separate hardware, signing | proposed required |
| Linux x64 | Qt ubuntu-22.04, manylinux_2_28 x64 zip/AppImage, Tauri ubuntu-24.04 | X11 AFK/window, Wayland protocol/compositor variants, package/ABI, systemd/autostart, WebKit, notify/sync, SQLCipher | proposed required |
| Linux ARM64 | ubuntu-24.04-arm Tauri full matrix | native packaging/ABI, compositor variants, per-feature smoke | OPEN release scope |
| Android ABI(s) | JNI/server source + Android-specific paths/sync, no desktop release proof | JNI entrypoint, WebView, app sandbox, sync/auth, lifecycle/permission; ABI and OS versions OPEN | OPEN |
| Other architectures/OS | no claim in reviewed matrix | separate support decision and evidence | OPEN / not claimed |

Linux feature resolution depends on actual compositor/protocol:
wl_ext_idle_notify, wl_kwin_idle, X11 screensaver, GNOME idle feature;
window support includes Wayland/KWin/GNOME and X11 fallbacks (watchers.rs
84–128). No blanket Wayland feature parity. Desktop optional feature cases
cover disabled/enabled notify, sync, input, Tauri, Research Edition,
custom watchers and permission-denied on each declared applicable target;
Android separate supported-feature list. Exact min OS versions, package
formats and hardware availability are OPEN; no release support inferred
from a CI runner label. SQLCipher feature combinations tracked separately
from plaintext per engine target.

## 8. Q0 denominator and Q3 benchmark ledger

Proposed case families for owner confirmation before running. Each atomic
case ID is expanded by applicable platform/arch × profile × feature/mode ×
fixture × fault scenario; non-applicable combinations require documented
rationale. Do not use number of rows as denominator. All NOT_RUN.

| Family | Cases / applicability |
|---|---|
| D01 paths/ownership | default/named/testing legacy/testing isolated/research; each override + conflicts, custom dbpath, missing volume, alias, concurrent startup, stale lock; all declared desktop targets |
| D02 schema/state | each P01–P18 present/absent/legacy/unknown, schema v0–6 and Python Peewee/sqlite, read-only peers v4–6; verify hashes, settings, privacy, recovery |
| D03 ACK | each §5 mutation × precommit/postcommit/lost-response/retry/duplicate/conflict/disk-full cases in applicable backends; include non-HTTP effects, filtered no-op and stopwatch |
| D04 encrypted | correct/wrong/missing key, unsupported feature, version upgrade, encrypted backup/restore/read-only peer, no plaintext fallback per supported engine arch |
| D05 feature | each supported collector/session/permission, notify/sync enabled/disabled, Qt/Tauri, research, Android if approved, custom module configuration |
| D06 cutover | each A4.1 state transition × crash/restart/rollback after new writes/deletes/settings; clean/upgrade/uninstall keep data, signed artifact hash per target |

Q0 ledger fields follow QUALITY-GATES.md: requirement_id, case_id,
gate_id, required|optional, platform, architecture, feature/profile,
fixture_hash, source_sha, artifact_hash, command, exit_code, timestamp,
environment, status, result_uri, owner, waiver_decision. Denominator
version and exact expanded count remain OPEN pending platform/feature
scope and fixture workload agreement; no PASS or waiver counted here.
Q3 benchmark matrix proposal, inherited from Q3:

| Workload | Fixture / dimension |
|---|---|
| idle/scripted/startup | each declared desktop arch, standard modules, UI closed, optional modes separately; Windows reference hardware |
| query/ingest/import/export | seed-controlled 100k/1M/10M events, cold/warm, same independent fixture copies, each engine target, plaintext/SQLCipher separately |
| UI | same sizes, Chromium/Firefox/WebKit and approved native WebView; 100 repeated navigations |
| soak | medium/large, 72h per supported desktop OS or approved scope adjustment; heartbeat/query bursts/sleep/resume, optional modes |

Pin seed, distribution, payload sizes, concurrency/rates, timestamps/DST,
hardware/OS/build/browser, enabled collectors, sample interval 1s,
artifact/fixture SHA-256, ≥3 alternating baseline/candidate repetitions;
record p50/p95/p99 when sufficient samples, CPU/RAM/I/O/error counts,
uncertainty. Thresholds from Q1/Q2/Q3 and G8 apply; exact workload values
not yet agreed. No benchmark, build, migration or live test executed.

## 9. ADR / cutover gates — OPEN

| ADR | Owner decision / missing evidence |
|---|---|
| ADR-002 (G1) | authoritative path precedence including module exceptions, physical ownership, legacy source selection, profile schema/manifest, secret migration, encrypted compatibility and OS scope |
| ADR-003 (G2) | versioned ACK semantics, accepted-vs-durable receipt protocol, retry/idempotency/conflict, limits, atomicity, queue and ambiguous outcome handling |
| ADR-007 (G8) | signed artifact/update channel, cutover journal, reverse migration compatibility and point of no return; RPO/RTO approval |

PREPARED → QUIESCED → STAGED → VERIFIED → ACTIVE → ACCEPTED per A4.1.
Before ACTIVE candidate never writes authoritative source; after ACTIVE
reverse migration needs all new writes/updates/deletes/settings/identity/
queues/sync reconciled, or explicitly approved fail-forward. Never restore
stale backup as current profile. Proposed RPO=0 for durable mutations,
RTO ≤30 min on agreed reference fixture for local recoverable failure;
physical loss separately depends on backup placement/frequency. No
approved targets or rollback rehearsal yet. G0/M0.7 static inventory
does not close G1/G2/G8, owner decisions, platform evidence or full
denominator. Collection remains gated until privacy/settings/identity and
queues verified, with explicit startup approval.
