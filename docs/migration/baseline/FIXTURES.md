# M0.4 — синтетические migration fixtures

Генератор `scripts/tests/migration_fixtures/generate.py` использует только стандартную библиотеку Python и создаёт новые файлы исключительно из синтетических констант и seed. Форматы сверены с `aw-core/aw_datastore/storages/sqlite.py`, `peewee.py` и `aw-server/aw_server/api.py` (`stream_export`).

## Воспроизведение

Из корня репозитория, PowerShell, Python 3.12. Каждый вызов требует новый каталог вне репозитория с существующим родительским каталогом.

```powershell
$root = Join-Path ([System.IO.Path]::GetTempPath()) ('aw-fixtures-' + [guid]::NewGuid())
New-Item -ItemType Directory $root | Out-Null
python -B scripts/tests/migration_fixtures/generate.py --output "$root/smoke" --size smoke --seed 42 --max-bytes 16777216 --max-seconds 30
python -B scripts/tests/migration_fixtures/generate.py --output "$root/small" --size small --seed 42 --max-bytes 536870912 --max-seconds 90
```

Для отдельного нагрузочного прогона доступны `--size medium` (1 000 000) и `--size large` (10 000 000). Запускать по одному при достаточном дисковом резерве, например с `--max-bytes 34359738368 --max-seconds 1800`. По умолчанию используются обе схемы; `--schema python-sqlite` или `--schema peewee` сокращают число артефактов. `--events N` задаёт точное число вместо preset.

| Сценарий (`--scenario`) | Назначение |
|---|---|
| mixed | Базовая нагрузка: window, AFK, web, custom, пустой бакет, пересечения, DST, нулевые длительности, вложенные данные |
| empty / empty-bucket | Ноль событий, соответственно ноль или один бакет (`--events 0`) |
| dst | Переходы Europe/Berlin 31 марта и 27 октября 2024 года, включая повторяющийся локальный час; timestamps в UTC |
| overlap | Интервалы по 120 секунд со стартами через 5 секунд |
| arbitrary | Неизвестные ключи, Unicode, вложенные объекты, массивы, null, числа и boolean |
| privacy | Искусственный маркер для будущих проверок утечек |
| damaged | 1–1000 событий; повреждённый заголовок SQLite, невалидный JSON в SQLite, обрезанный JSON export, невалидные поля события |

## Формат и ограничения

- `python-sqlite.sqlite` — legacy buckets/events, целочисленные микросекунды UTC и штатные индексы; `peewee.sqlite` — bucketmodel/eventmodel, timestamp/created в UTC с разделителем пробел (формат datetime binding Peewee), duration в секундах и составной индекс. JSON сохраняет ISO-формат с `T`.
- `export.json` — объект `{"buckets": {...}}`, события без ID, детерминированный порядок генерации (порядок выдачи сервером может отличаться).
- `manifest.json` — seed, сценарий, версии Python/SQLite, число бакетов и событий, распределение по бакетам, размеры payload, диапазоны времени, классы длительностей, SHA-256 каждого файла и семантический SHA-256. Последний вычисляется из последовательности компактных UTF-8 JSON объектов метаданных и событий, с сортировкой ключей и LF после каждого объекта. Физические хеши SQLite сравнивать при совпадающей версии SQLite и параметрах генерации.
- Генерация по одному событию, JSON пишется потоково, транзакции завершаются каждые 1000 событий и в конце бакета. SQLite cache 8 MiB на соединение, временные SQLite данные на диске, хеширование блоками 1 MiB. Нет чтения профиля пользователя, сетевых запросов и зависимости от текущего времени в payload.
- Проверка бюджета до записи и на границах batch, резерв свободного места 64 MiB, SQLite max_page_count. Лимиты кооперативные: отдельная операция и незавершённая транзакция могут временно превысить лимит времени или общего размера. При ошибке возможен частичный каталог без итогового manifest; повторять в новом каталоге. Существующий каталог не перезаписывается. Manifest публикуется последним.

## Проверка

```powershell
python -B -m unittest discover -s scripts/tests/migration_fixtures -v
$env:AW_FIXTURES_100K='1'
python -B -c "import subprocess,sys; sys.exit(subprocess.run([sys.executable,'-B','-m','unittest','discover','-s','scripts/tests/migration_fixtures','-v'],timeout=120).returncode)"
```

29.11.2026, Windows, Python 3.12.10: первоначально 4 теста за 4.645 с, exit 0. После review исправлен формат Peewee datetime и добавлена регрессия диапазонного запроса; повтор вместе с sampler: 12 PASS за 7.21 с, включая все 5 fixture tests, exit 0. Проверены воспроизводимость, ограничения, edge cases, integrity/foreign keys и потоковое сопоставление каждого события 100k между обеими БД и JSON. Временные наборы создаются через TemporaryDirectory.

100k, seed 42, mixed: 5 бакетов, распределение 25000/25000/25000/25000/0. Semantic SHA-256: `a6b90579ae1e34a8fe84eaff2b1c31db1c5c4a3c5c9bb687d0acb45c1f914f33`.

| Файл | Байты | SHA-256 |
|---|---:|---|
| python-sqlite.sqlite | 14442496 | `75f6871a48622da9d1e0c2e6e8dd7a4b92e210e8d5eecc419b93cf1bdd5a0e23` |
| peewee.sqlite | 15962112 | `838346ad78e66f71853c416ee014fa2032715c6a4659d25206b7056e7510c845` |
| export.json | 13151270 | `2d21f282aef22f2b1dccca35465e0773152b429d2ebda42be37bd7620c57c854` |

Повторный прогон 29.11.2026 после review P1 (Peewee datetime range): `--size small`, `--size medium` и `--size large`, seed 42, mixed, последовательно во временных каталогах, с лимитами 512 MiB/4 GiB/32 GiB и 120/180/900 с (внешний timeout). Exit 0. В каждой из обеих SQLite БД отдельно проверены `SELECT count(*)` и `PRAGMA quick_check` (PASS); для Peewee диапазон `2024-10-27 00:00:00+00:00`–`02:00:00+00:00` вернул ненулевое число событий. Нормализация Peewee не изменила semantic hashes, JSON и legacy sqlite. Регрессия `test_peewee_datetime_range` сопоставляет точное множество результатов с JSON на DST fixture.

| Preset | События | Бакеты | Время генерации | Semantic SHA-256 |
|---|---:|---:|---:|---|
| small | 100000 | 5 | 2.73 с | `a6b90579ae1e34a8fe84eaff2b1c31db1c5c4a3c5c9bb687d0acb45c1f914f33` |
| medium | 1000000 | 5 | 55.53 с | `16ed388de5bf22637c707e7b85cf508ad2b302a93d6449ec9a5ea8d769702fe0` |
| large | 10000000 | 5 | 454.12 с | `1acf4b12a35a70e0c729714caa36ca04cb85f33e1592eb3840d109d2f15471a2` |

| Preset | Файл | Байты | SHA-256 |
|---|---|---:|---|
| medium | python-sqlite.sqlite | 145440768 | `c029a2c1d87a649d27c81020efc68246e462c62e2cbba184482bd72df65f1902` |
| medium | peewee.sqlite | 159686656 | `1874391882616a6cca4c0c45ab398f427acf2b6189ca5b2f7e5fbb660af410e7` |
| medium | export.json | 131489863 | `fefb4762c68cd58ffcac30abd1b69efe141ce2eea5c5bb04458748a018da766f` |
| large | python-sqlite.sqlite | 1470377984 | `75f062de82834e6e1567206454bb84cec81fdebc3b0659e2bc417b03ae7d65ac` |
| large | peewee.sqlite | 1607045120 | `a6a73f3d85f78d5449a8e27741e504712027935c973fef3e36829aa158fed901` |
| large | export.json | 1314610342 | `9fa94520dcf0b72ef92f8233cc5976579631eb8169eb32ebd81caf9e5aa95348` |

Время генерации не является latency benchmark приложения. Полный независимый readback JSON medium/large не выполнялся; хеши вычислены генератором после записи. Временные наборы удалены после проверки.

NOT_RUN: фактическое потребление RAM и peak disk, импорт через запущенные Python/Rust engines, SQLCipher, crash/WAL recovery, benchmark Q3 и кроссплатформенная воспроизводимость. Эти проверки относятся к дальнейшей приёмке; наличие генератора не закрывает G0 целиком.
