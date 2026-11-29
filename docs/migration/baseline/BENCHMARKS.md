# M0.5/M0.6 — reference environment и протокол baseline

## Reference Windows

Снято 2026-11-29 на исходниках из [SOURCES.md](SOURCES.md). Windows 10 Pro 10.0.19045, Intel Core i5-13400F (10 физических ядер, 16 логических CPU), `34137686016` байт RAM по CIM, power plan Balanced. В системе присутствуют SATA SSD и NVMe SSD; точный физический том тестового профиля и состояние OS cache фиксируются для каждого будущего run. Версии Python/Rust/Node/Bun приведены в SOURCES.md. Антивирус, сторонняя нагрузка, browser/version и storage mapping пока не зафиксированы для сравнительного запуска.

Исторические 5-секундные наблюдения из QUALITY-GATES Q0 не входят в PASS evidence. Сравнительные замеры приложения, cold/warm startup и 72h soak пока NOT_RUN. Пользовательские профили и запущенная установка для harness не используются.

## Windows process sampler

`scripts/tests/migration_baseline/sample_windows.py` собирает сырые метрики по явно заданным PID изолированного синтетического запуска и их потомкам, без считывания командных строк, истории или заголовков окон. Windows Private Bytes (`memory_info().private`) и Working Set (`rss`) в байтах, CPU time user+system, число процессов, фактическое elapsed. CPU% одного логического CPU = сумма дельт CPU time / Δwall × 100; CPU% машины дополнительно делится на число логических CPU. При смене состава дерева CPU интервала отсутствует; PID проверяется с creation time, исчезновение обязательного root или ошибка доступа приводят к INCOMPLETE. Дочерние процессы, которые полностью появились и завершились между сэмплами, могут быть не видны polling; для churn/burst нужна отдельная ETW/OS-trace сверка. Рабочий набор может повторно учитывать shared pages. Длительности сравнивать с фактическими elapsed; измерять overhead наблюдателя отдельно.

Установка зависимости в одноразовый venv (версия из корневого `poetry.lock`):

```powershell
python -m venv <isolated-venv>
<isolated-venv>/Scripts/python.exe -m pip install psutil==6.0.0
```

После запуска **отдельной** тестовой сборки на синтетическом профиле и получения SHA fixture:

```powershell
<isolated-venv>/Scripts/python.exe scripts/tests/migration_baseline/sample_windows.py `
  --pid <engine-pid> --pid <agent-pid> --source-sha <40-hex> `
  --fixture-sha256 <64-hex> --scenario idle --confirm-synthetic `
  --samples 1801 --interval 1 --warmup 300 --output <new-run-directory>
```

Передавать только фактически существующие PID тестовых процессов; для legacy перечислить все независимые фоновые root PID. Перед измерением проверить изоляцию конфигурации, listener и физического пути БД. CSV содержит первый sample без CPU interval; 1801 samples дают 1800 интервалов, при фактически выдержанном периоде. В schema v2 каждая строка CSV включает состав дерева в виде пар PID/creation time, `metadata.json` — root identities, статус, размеры выборки, версии, SHA, сценарий, часы и count нестабильных интервалов. Если уже обнаруженный процесс исчезает во время enumeration или сбора, run прерывается с INCOMPLETE. Скрипт не останавливает чужие процессы; orchestration harness обязан завершить именно собственный test tree после run. Результаты сохранять вне Git. `COMPLETE` означает только сбор всех запрошенных samples; не gate PASS. Никакие результаты smoke не выдаются за статистически надёжный baseline.

Проверки 2026-11-29:

- `python -m pytest -q --tb=no -p no:cacheprovider scripts/tests/migration_baseline/test_sample_windows.py` входит в combined targeted suite ниже (5 unit cases и 1 Windows smoke, PASS). Дополнительный unit case проверяет исчезновение root во время enumeration; smoke закреплён в `test_windows_sampler_smoke`.
- Изолированный Windows smoke: отдельный Python sleep process, sampler `--samples 4 --interval 0.3 --warmup 0.1 --scenario sampler-smoke`, полный process tree из двух процессов (venv launcher + runtime). 4/4 samples, 3 стабильных CPU интервала, ненулевой Private Bytes, дерево остановлено в `finally`. Exit 0. Это проверка измерителя, не workload ActivityWatch.

## Рабочая benchmark matrix для согласования

Детализирует Q3; ожидаемая частота/число запросов здесь — проектные параметры, а не измеренный throughput. Точные fixture SHA, route corpus и платформенные case IDs привязываются после интеграции M0.2–M0.4/M0.7. Не снижать denominator без согласования владельца.

| Workload | Сценарий и повторения | Обязательные варианты |
|---|---|---|
| Idle | 5 мин warmup + 30 мин; 1 Hz, 3 runs | UI closed, base modules; отдельно optional enabled |
| Activity | 30 мин scripted synthetic events, 1 heartbeat/s на window bucket и 1 heartbeat/5s AFK; 3 runs | idle→activity→idle, 1 Hz resources |
| AFK/window transitions | 30 мин, смена синтетического окна каждые 10 с, AFK↔active каждые 60 с; 3 runs | отдельно permission denied/suspend/resume на поддерживаемых целях |
| Burst ingest | 1, 10, 100 requests/s по 60 с с фиксированным seed; concurrency 1, 4, 16 | small/medium/large; reject/ack/durability отдельно, 0 silent drop |
| Query + ingest | 1/10 requests/s ingest, query concurrency 1/4, ≥300 warm queries и ≥100 cold runs | 7/365 дней, small/medium/large, одинаковый corpus и cache policy |
| Import/export | один поток; 100k/1m/10m events, фиксированный payload; 3 runs | fresh profile/copy, SQLCipher отдельно; integrity and semantic hash |
| Startup | ≥100 cold и ≥100 warm runs, probe готовности API | engine и agent отдельно, 0 unintended writer conflicts |
| UI | 100 навигаций, ≥300 warm queries, browser trace | Chromium/Firefox/WebKit, optional WebView; renderer отдельно |
| Soak | 72 ч, deterministic activity 1 heartbeat/s, AFK 1/5s, query burst 4 concurrent каждые 5 мин | medium/large, enabled/disabled optional, 0 unexpected errors/restarts/loss |

Для всех workload baseline/candidate — отдельные копии одинаковых синтетических наборов. Mandatory scenarios/platforms перечислены Q3/Q4 и профильной матрицей; unsupported/absent hardware отмечается BLOCKED или NOT_RUN. Error budget — ноль неожиданных ошибок и подтверждённых потерь; явно ожидаемые fault/overload errors считаются отдельно. Не запускать весь workload одновременно; не более двух build workers и одного benchmark run. Перед G0 требуется утверждённый reference storage mapping, параметры workloads и denominator. Сравнительные KPI пока не утверждены.

## Ограниченный synthetic benchmark

`scripts/tests/migration_baseline/benchmark.py` запускает исходный Python server на отдельной копии синтетической Peewee-БД. Harness использует новый профиль, собственный loopback listener, фиксированные resource/time/disk budgets, sampling всего принадлежащего ему process tree и проверку SQLite integrity после остановки. `--import-export` дополнительно проверяет отказ cross-origin import, отсутствие побочного эффекта, корректный импорт и semantic readback. Для запуска требуются `psutil` и `requests` в отдельном Python environment с runtime-зависимостями ActivityWatch. Отчёт и все временные данные создаются вне checkout.

```powershell
$run = Join-Path $env:TEMP 'aw-baseline-smoke-unique'
<isolated-venv>/Scripts/python.exe -X utf8 -B scripts/tests/migration_baseline/benchmark.py `
  --output $run --size smoke --runs 1 --seconds 6 --warmup 2 --queries 6 `
  --burst-seconds 1 --max-seconds 180 --max-private-mib 512 --max-disk-mib 512 `
  --import-export --confirm-synthetic
```

`COMPLETE` подтверждает только этот ограниченный synthetic smoke. Он не закрывает workload matrix, comparative baseline или G0. Semantic event key переводит timestamp в UTC и приводит его к миллисекундной точности в соответствии с `aw_core.models._timestamp_parse`. Fixture может содержать микросекунды, но Python `Event` намеренно отбрасывает точность ниже миллисекунды.

### Фактические локальные прогоны 29.11.2026

Текущий harness `f3fc77e9ddcda762f8d2eb62869b806d468e75bcf2423600da1ca9bb05b3c9b0` прошёл два ограниченных прогона на Windows 10, Python 3.12.10, 16 logical CPUs и 32 GiB RAM. Оба отчёта находятся вне checkout в `%TEMP%`.

| Fixture / режим | Результат | Проверки |
|---|---|---|
| `smoke`, seed 42, 24 события, 1 запуск, import/export включён | `COMPLETE`, 21.875 s, 150 workload requests и 5 import/export requests | 0 unexpected statuses, semantic readback, SQLite integrity `ok`, cross-origin import без побочного эффекта, import/export semantic signature совпадает, cleanup `true`, 35/35 artifact hashes перепроверены |
| `small`, seed 42, 100 000 событий, 3 запуска, import/export включён | `COMPLETE`, 93.297 s, 159 requests на запуск и 5 import/export requests | Во всех запусках 0 unexpected statuses, semantic readback, SQLite integrity `ok`, cleanup `true`; import/export semantic signature совпадает, 48/48 artifact hashes перепроверены |
| `large`, seed 42, 10 000 000 событий, 1 запуск | `COMPLETE`, 495.61 s, 142 requests | 0 unexpected statuses, semantic readback, SQLite integrity `ok`, cleanup `true`, 15/15 artifact hashes перепроверены |

Для smoke измерено время startup 0.406 s, максимальный Private Bytes 44 249 088 B и Working Set 59 715 584 B. Это небольшая выборка одного запуска, значения не являются Q1–Q4 KPI. В 10m capture import/export не запускался. Все три отчёта сохраняют `classification=exploratory` и все gate statuses `NOT_RUN`. SHA-256 harness в каждом отчёте совпадает с указанным выше. Сравнение alternating baseline/candidate, контролируемый OS cache и comparative native candidate пока не выполнены.

Harness принимает `smoke`, `small` (100k), `medium` (1m) и `large` (10m) fixtures, сценарии `mixed`, `dst`, `overlap`, `arbitrary` и `privacy`, фиксированный seed и 1–3 независимых запуска. Для протокола доступны warmup до 300 с, idle/activity до 1800 с на каждый запуск, до 300 warm queries, до 100 cache-bypass queries, burst 1/10/100 RPS до 60 с с concurrency 1/4/16, query concurrency 1/4, concurrent ingest 1/10 RPS и до 100 повторных запусков API readiness. `--import-export` выполняет один полный import/export case. `--request-timeout-seconds` ограничивает HTTP read timeout в диапазоне 10–300 с. Для `medium`/`large` следует выбирать более длинный timeout, а также увеличить `--max-disk-mib` и общий `--max-seconds`.

Сырые результаты находятся в output directory. `report.json` фиксирует source/submodule SHA, fixture manifest hash, версии runtime-пакетов, конфигурацию окружения, resource summaries и статусы компонентных проверок. `artifacts.json` содержит SHA-256 и размер каждого созданного файла, включая CSV/JSON samples, request records, process identity records и server log. В каждом запуске `samples.csv` собирает Private Bytes, Working Set, CPU, process count и threads с частотой 1 Hz. `requests.json` содержит HTTP status, elapsed time, response bytes и list row count. После остановки server проверяются SQLite integrity, event count, page/cache/journal/WAL statistics и semantic hash исходных fixture buckets. Для import/export проверяется также отказ запроса с чужим Origin без мутации состояния.

Пример расширенного baseline capture для reference workload. Он остаётся длительным локальным тестом и должен запускаться отдельно от сборок и других benchmark runs.

```powershell
$run = Join-Path $env:TEMP ('aw-baseline-reference-' + [guid]::NewGuid().ToString('N'))
<isolated-venv>/Scripts/python.exe -X utf8 -B scripts/tests/migration_baseline/benchmark.py `
  --output $run --size small --runs 3 --seconds 1800 --warmup 300 `
  --queries 300 --uncached-queries 100 --burst-seconds 60 --burst-concurrency 16 `
  --query-concurrency 4 --concurrent-ingest-rps 10 --concurrent-ingest-seconds 60 `
  --startup-runs 100 --max-seconds 86400 --max-private-mib 512 `
  --max-working-set-mib 1024 --max-disk-mib 4096 --max-response-mib 32 `
  --request-timeout-seconds 60 --confirm-synthetic
```

`classification=exploratory` сохраняется даже при `status=COMPLETE`. `COMPLETE` означает, что завершились только явно выбранные options. Все `gate_statuses` G0–G9 остаются `NOT_RUN`, пока не утверждены denominator и reference matrix, не выполнено сравнение с candidate и не собраны недостающие evidence. Повторные startup runs не очищают OS cache и не разделяют cold/warm startup. Cache-bypass queries не эквивалентны cold OS-cache queries. Один `--import-export` не заменяет три повторения для каждого размера. Harness не реализует 72h soak, UI/browser traces, wakeup/timer counters, queue depth/wait/overflow, OS disk I/O counters, crash/recovery durability matrix, multi-platform runs, package/install/upgrade и G9 owner acceptance. Эти проверки остаются `NOT_RUN`.

## M0.6 — existing packaging checks

Первая попытка (системный Python 3.12.10, pytest 8.4.2):

```powershell
python -m pytest -q -p no:cacheprovider scripts/tests/test_assert_windows_pe_arch.py scripts/tests/test_generate_latest_json.py scripts/tests/test_windows_version_info.py scripts/tests/test_tauri_bundle_version.py scripts/tests/test_check_tauri_server.py
```

Exit 1, 53 passed, 4 failed: missing `pefile`/PyInstaller dependency для реального PE, Bash не был в PATH для трёх Tauri workflow cases. Это ошибки окружения; первый прогон не является PASS. Для исключения утечки окружения из traceback дальнейшие проверки используют `--tb=no`; подробные логи содержат только контролируемые данные.

Повтор в отдельном временном venv с `--system-site-packages`, установленными `pefile==2023.2.7`, `pyinstaller==6.11.0`, `psutil==6.0.0` (pins из `poetry.lock`), Git for Windows `bin` добавлен в PATH только данного процесса:

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
<isolated-venv>/Scripts/python.exe -m pytest -q --tb=no -p no:cacheprovider scripts/tests/test_assert_windows_pe_arch.py scripts/tests/test_generate_latest_json.py scripts/tests/test_windows_version_info.py scripts/tests/test_tauri_bundle_version.py scripts/tests/test_check_tauri_server.py scripts/tests/migration_baseline/test_sample_windows.py
```

Повтор до независимого review: exit 0, **63 passed in 6.26s** (57 existing packaging cases, 5 новых unit cases и 1 Windows smoke). После устранения race и добавления identity schema v2 sampler покрыт 6 unit cases и 1 Windows smoke; общий прогон M0 приведён в [STATUS.md](STATUS.md). Не было изменений global packages, живой установки, legacy code или build artifacts. Остальные packaging tests, настоящий install/upgrade, macOS/Linux/ARM gates и полноценный release build — NOT_RUN. `scripts/tests/integration_tests.py` содержит legacy fixture, которая вызывает `which aw-server`, запускает `aw-server --testing` и использует фиксированную задержку 5 секунд; до запуска нужна явная проверка выбранного бинарника, порта и изоляции storage. Её статус — NOT_RUN. Query parity evidence фиксируется отдельно в API workstream.
