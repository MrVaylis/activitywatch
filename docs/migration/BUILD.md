# Ручная сборка и проверки на trust-test

Решение владельца от 02.12.2026: GitHub Actions workflows отсутствуют во всём дереве собственных репозиториев. Сборка выполняется вручную на SSH-хосте `trust-test`. Push исходников не запускает сборку, тесты, CodeQL, автоматическое слияние или публикацию релиза.

## Рабочее окружение

1. На рабочем ПК проверить ветку, чистоту checkout, SHA root и `git submodule status --recursive`. Проверки исходников, diff и офлайн unit tests без компиляции допустимы локально.
2. Подключиться к `trust-test` с проверенным host key: `ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=15 trust-test`. При недоступности зафиксировать BLOCKED; не переносить сборку на другой хост или локальный ПК.
3. На хосте выбрать отдельный сборочный каталог, получить точный root SHA и рекурсивно инициализировать pinned submodules. Проверить совпадение всех gitlinks, наличие toolchain и свободные ресурсы. Не использовать рабочие БД, настоящие профили, служебные volumes или deployment checkout.
4. Ограничить jobs/test threads и время исполнения, сохранять версии инструментов, журнал команд, exit codes, SHA-256 артефактов и `git submodule status --recursive`. Завершить процессы, созданные проверкой, и вернуться в локальный checkout. Не публиковать артефакты и не развёртывать сервис без отдельного разрешения.

## Root Rust workspace (G1)

Сборки Rust запускать через `bash scripts/migration/build-trust-test.sh` с нужным рабочим пространством. Wrapper создаёт проверяемый snapshot исходников, сверяет gitlinks и чистоту сабмодулей, запускает контейнерный `tbuild` с ограничениями CPU/RAM и блокировкой параллельных сборок. По умолчанию состояние `tbuild` изолировано в `/var/lib/tbuild/activitywatch`, а Cargo cache — в `/var/lib/tbuild/activitywatch/cache/exec-rust-builder/activitywatch`. Общий `/var/lib/tbuild` других проектов не используется для хранения запусков ActivityWatch. Образ из `scripts/migration/rust-builder/Dockerfile` закрепляет Rust 1.99.0 и заранее устанавливает rustfmt и clippy. Wrapper явно задаёт постоянные `CARGO_HOME` и `CARGO_TARGET_DIR` через штатный cache mount.

`cargo-cache.sh` сохраняет постоянный target-dir для каждой комбинации workspace, Rust toolchain и target triple. Общая блокировка runner сериализует записи в кэш. Общий `CARGO_HOME` повторно использует скачанные registry/git dependencies. Rust incremental compilation и debug symbols для dev/test/build scripts отключены. Cargo при этом повторно использует готовые артефакты и fingerprints, поэтому неизменившиеся зависимости не пересобираются. Для диагностики debug symbols можно включить через `AW_CARGO_DEBUG_INFO=1`. Release debug symbols также отключены.

Размеры Cargo cache и сохранённых tbuild runs показываются командой `bash scripts/migration/build-trust-test.sh status`. Она ничего не удаляет. После каждого запуска wrapper автоматически выполняет `tbuild prune` внутри выделенного `TBUILD_ROOT` ActivityWatch. Очистка удаляет source snapshots и home-каталоги завершённых запусков старше семи дней, сохраняя логи, результаты и Cargo cache. Ту же очистку можно запустить вручную через `bash scripts/migration/build-trust-test.sh prune`. Не используй глобальный `tbuild clean --cache` на общем хосте, поскольку он затрагивает кэши других проектов.

Wrapper не вызывает `cargo clean` и не удаляет Cargo target или registry cache автоматически. Уменьшение размера достигается отключением rustc incremental state и debug symbols, а повторные сборки используют общий fingerprint cache.

Остановиться на ошибке; результаты Windows/macOS требуют соответствующей платформы и сохраняются отдельно. Эти команды не являются автоматическим CI.

```bash
evidence="${AW_BUILD_EVIDENCE_ROOT:-$HOME/activitywatch-evidence/$(date -u +%Y%m%dT%H%M%SZ)}"
mkdir -p "$evidence"
python3 -X utf8 -B scripts/migration/check_dependency_sources.py --scope workspace
bash scripts/migration/build-trust-test.sh root -- cargo +1.99.0 fmt --all --check
bash scripts/migration/build-trust-test.sh root -- cargo +1.99.0 clippy --workspace --all-targets --locked --jobs 1 -- -D warnings
bash scripts/migration/build-trust-test.sh root -- cargo +1.99.0 test --workspace --locked --jobs 1 -- --test-threads=1
bash scripts/migration/build-trust-test.sh root -- cargo +1.99.0 run -p aw-contracts --locked --bin export-contracts -- --check crates/aw-contracts/schema.json
python3 -X utf8 -B scripts/migration/generate_contract_types.py --check
python3 -X utf8 -B scripts/migration/check_ui_case_inventory.py
python3 -X utf8 -B -m unittest discover -s scripts/tests/migration_sources -v
bash scripts/migration/build-trust-test.sh root -- cargo +1.99.0 metadata --locked --format-version 1 > "$evidence/migration-cargo-metadata.json"
```

Сохранить metadata вне Git. Отдельно выполнить dependency/license/security audit и применимые packaging/ABI checks; прежние workflow jobs не засчитываются как новая проверка. Полный G1 и платформа не считаются PASS по одному Linux build.

Проверка UI inventory также выполняется офлайн до сборки. С флагом `--list-cases` она выдаёт JSON со всеми обязательными 209 парами requirement/case, fixture, ожидаемым результатом и SHA-256 исходной матрицы. `inventory_status=PASS` подтверждает только целостность каталога. Скрипт всегда возвращает `execution_status=NOT_RUN`; результаты фактической браузерной приёмки записываются отдельно в evidence. Вывод служит исходным перечнем для трассировки G6; развёрнутая матрица платформ, режимов и subcases утверждается и проверяется отдельно по Q0.

## Windows x64 и допуск к подписи

Использовать отдельный checkout и тот же wrapper. Для запусков без очистки старых деревьев задать `AW_SKIP_PRUNE=1`. При использовании актуального tbuild сначала сверять возможности через `tbuild --help`. Wrapper передаёт обычный каталог со снимком Git, поэтому режим `--cargo-cache` для локального Git-репозитория к нему неприменим. Проверить реальные пути кэша в журнале. Переменная Cargo для отключения автоматической очистки действует внутри wrapper.

Источники заданы в [builder.lock.json](../../scripts/migration/rust-builder/native-windows/builder.lock.json). Версия ca-certificates берётся из закреплённого Rust-образа. Замена образа, Dockerfile, install.py, архива компонентов или snapshot требует повторной проверки хешей и подписей. Статус `locked-inputs-runtime-unattested` сохраняется до проверки среды исполнения. При переводе зависимости между dev и runtime проверить обе проекции Cargo metadata для Standard и Sync, оценить разницу рёбер и пересчитать соответствующие graph pins через `check_native_graph.py --calculate`. Обычная сборка требует точного совпадения.

Временные контейнеры запускаются командами `make native-windows AW_NATIVE_VERSION="$version"` и `make native-research-windows AW_NATIVE_VERSION="$version-research"` для согласованной версии X.Y.Z. Если на хосте нет make, выполнить соответствующие команды wrapper из Makefile с явной версией. Для двух чистых прогонов очистка общего кэша запрещена. Использовать разные пустые каталоги вывода компилятора с общим CARGO_HOME, сохранять отдельные копии native-windows и логи запусков вне checkout. Зафиксировать SHA, gitlinks, версии, параметры сборки, время, exit code и хеши. Проверка образца serde в двух логах не доказывает сохранность всего кэша.

Для сравнения без подписи, отдельно для каждой редакции, выполнить на проверенных независимых входах

```bash
python3 -X utf8 -B scripts/package/native-windows-release.py compare \
  --input "$first" --repeat-input "$second" --source-root "$PWD" \
  --expected-revision "$revision" --expected-snapshot "$snapshot"
```

При расхождении изучить различающиеся файлы и повторить обе сборки после исправления. При совпадении команда возвращает незаполненный JSON для независимого ревью. Сопоставить импортируемые DLL, runtime-зависимости, поставляемые файлы, лицензии и SBOM. Упаковщику дополнительно нужны `--repeat-input`, `--review`, `--review-files` и независимо утверждённый `--expected-review-sha256`. Внешние тексты лицензий и журналы именуются по SHA-256. Проверить G0–G7 и получить отдельное разрешение перед подписью. Сравнение не разрешает подпись или публикацию.

## Целевые Windows x64 испытания G4/G5

В отдельном checkout на `trust-test` собрать штатный `aw-engine` из корневого workspace и тестовый бинарник `aw-client-rust` с feature `agent` из standalone workspace. Использовать зафиксированные lock-файлы, pinned Windows toolchain и wrapper выше. Для Windows GNU standalone test build использовать release-профиль: 12.12.2026 он прошёл с неизменёнными manifest и lock, включая legacy dev-зависимость `aw-server` (cdylib), при прежней ошибке MinGW в debug-профиле. Диагностические сборки с изменённым графом не заменяют штатную проверку.

```bash
export AW_SKIP_PRUNE=1 AW_TBUILD_CPU=2 AW_TBUILD_RAM=8g AW_TBUILD_JOBS=1
export AW_TBUILD_TARGET=x86_64-pc-windows-gnu
export AW_TBUILD_IMAGE="$PWD/scripts/migration/rust-builder/native-windows"
bash scripts/migration/build-trust-test.sh aw-server-rust -- env \
  CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER=x86_64-w64-mingw32-gcc \
  cargo test --offline --locked --release -p aw-client-rust --features agent \
  --no-run --target x86_64-pc-windows-gnu --jobs 1
```

Перенести точный test executable из Cargo target-dir по имени в build log и сверить SHA-256. Сборка `--no-run` сама по себе не подтверждает исполнение всех тестовых бинарников. Отдельно выполнить library suite и оба ignored-теста с синтетическими fixtures; сохранять exit codes, hashes и список запущенных тестов.

После сверки SHA-256 поместить тестовый бинарник и соответствующий `aw-engine.exe` в отдельную папку Windows, вне действующей установки. Тест `agent_queue::tests::byte_quota_is_exact_and_rejects_overflow_without_losing_batches` использует два временных SQLite-хранилища и проверяет лимит 16 МиБ, включая граничные значения ±1 байт. Запускать с `--test-threads=1`.

Отдельный ignored-тест `agent_runtime::windows::managed::tests::managed_engine_process_lifecycle_and_profile_isolation` запускается только с явным синтетическим fixture. Удалить из окружения процесса все `AW_*`, затем установить `AW_MANAGED_TEST_ROOT` в новый каталог, `AW_HOME` в его ещё не существующий дочерний `home`, `AW_PATHS_FILE` в его `paths.toml` с единственной секцией `[paths]`. Перед запуском тест проверяет, что все каталоги обоих профилей находятся внутри fixture. Передать `--ignored --exact` с указанным именем, `--test-threads=1 --nocapture`. Сохранить exit code, stdout/stderr и SHA-256 бинарников. Ограничить время исполнения и проверить отсутствие созданных тестом процессов после выхода. Проверяются занятый порт, отмена запуска, завершение через private stdin, повторная доставка с тем же receipt, переключение профилей и ограничение автоматических рестартов. Не включать реальные сборщики или автозапуск. Успех этих проверок не закрывает интерактивную приёмку tray и платформенные сценарии G4/G5.

Для Standard release-кандидата с embedded WebUI использовать отдельный CLI smoke. На Windows указать реальные пути к артефактам, точную ревизию их сборки и новый каталог evidence:

```powershell
python -X utf8 -B 'scripts/tests/migration_api/native_agent_cli_smoke.py' `
  --agent "$native/aw-agent.exe" --engine "$native/aw-engine.exe" `
  --build-evidence "$native/native-build-evidence.json" `
  --source-sha $revision --output "$evidence/cli-smoke" --confirm-synthetic
```

Smoke проверяет schema 4, SHA-256 обоих бинарников, embedded WebUI build ID, help, capabilities, положительные и отрицательные проверки конфигурации, чтение identity двух независимых Engine и их штатное завершение через private stdin. До запуска Engine проверяются все разрешённые пути внутри нового fixture. Для результата PASS нужны 21 успешный CLI case, пустые buckets, разные identity и подтверждённое завершение обоих процессов. Этот сценарий не запускает Agent в интерактивном режиме, сборщики и автозапуск. Не засчитывать его в качестве проверки двухпроцессного Agent/Engine runtime, tray, OS lock/sleep/resume или Q1/Q3.

## WebUI SvelteKit 3 (M6)

В отдельном checkout на `trust-test` с Bun 1.4+ и Node.js 22.17+ выполнить из каталога `webui/`:

```bash
bun install --frozen-lockfile
bun run check
bun test
bun run build
bun run build:static
bun run test:production
```

Сохранить версии инструментов, журнал и SHA-256 файлов обоих артефактов. `build-bun/` — standalone WebUI с официальным Bun adapter, `build/` — статический frontend для native runtime. Production smoke использует временный loopback-порт, проверяет HTTP-контракты маршрутов и наличие файлов embedded-сборки, после чего завершает сервер. Для browser/E2E-проверок применять синтетические данные и изолированные браузерные профили. Полная legacy parity, интеграция экранов активности с native API и платформенная приёмка остаются отдельными проверками G6.

## Встроенный WebUI и Query Explorer (M3/M6)

Из корня того же изолированного checkout на `trust-test` после `bun run build:static`:

```bash
bash scripts/migration/build-trust-test.sh root -- cargo +1.99.0 test -p aw-engine --locked --jobs 1 -- --test-threads=1
bash scripts/migration/build-trust-test.sh root -- cargo +1.99.0 test -p aw-engine --features embedded-webui --locked --jobs 1 -- --test-threads=1
bash scripts/migration/build-trust-test.sh root -- cargo +1.99.0 build -p aw-engine --features embedded-webui --locked --jobs 1
```

Для браузерного smoke укажите абсолютный путь к Chromium на `trust-test` в
`AW_CHROMIUM` и к `playwright-core/index.mjs` в `AW_PLAYWRIGHT`.
Установите инструменты в отдельный каталог проверок. Использованные версии
запишите в evidence. Пример для `playwright-core` 1.61.1 и стандартного Cargo target-dir:

```bash
npm install --prefix "$tools" --no-audit --no-fund playwright-core@1.61.1
export AW_PLAYWRIGHT="$tools/node_modules/playwright-core/index.mjs"
tools_target="${AW_TBUILD_ROOT:-/var/lib/tbuild/activitywatch}/cache/exec-rust-builder/activitywatch/targets/rust-1.99.0/x86_64-unknown-linux-gnu"
timeout -k 10s 90s node scripts/tests/migration_webui/native_smoke.mjs \
  "$tools_target/debug/aw-engine" "$evidence/query-explorer.png"
sha256sum "$tools_target/debug/aw-engine" > "$evidence/native-artifacts.sha256"
```

Smoke запускает бинарник из пустого временного каталога с изолированным HOME/XDG,
собственным loopback-портом и синтетическим in-memory datastore. Скрипт проверяет
HTTP-маршруты, кэширование и ограничения хоста, затем выполняет Query DSL из
интерфейса Chromium и сверяет данные и состояние ошибки. Он завершает Chromium
и engine. Запись screenshot опциональна. Для API-only сборки статический artifact
не нужен. Для сборки с `embedded-webui` используйте чистый `webui/build/` от
той же ревизии. Отсутствие обязательных файлов останавливает Cargo.

## Исторический API baseline (G0)

На `trust-test` в отдельном окружении с Docker и Python 3.12+ использовать `scripts/tests/migration_api/container_baseline.py` и его `Containerfile`. Команда `prepare` формирует новый каталог с историческими Git-архивами и pinned lock inputs. Сборка образа требует проверки ресурсов и сетевого доступа только для зависимостей. Использовать immutable digest образов, сохранить base image digests и source-pins; runtime запускается только через `run`, который принудительно применяет изоляцию и ограничения.

```bash
python3 -B scripts/tests/migration_api/container_baseline.py prepare "$context"
docker pull python:3.12-bookworm
docker pull rust:1.99.0-bookworm
python_image=$(docker image inspect --format '{{index .RepoDigests 0}}' python:3.12-bookworm)
rust_image=$(docker image inspect --format '{{index .RepoDigests 0}}' rust:1.99.0-bookworm)
docker build --build-arg "PYTHON_IMAGE=$python_image" --build-arg "RUST_IMAGE=$rust_image" \
  --file "$context/scripts/tests/migration_api/Containerfile" --tag "$image" "$context"
python3 -B "$context/scripts/tests/migration_api/container_baseline.py" run "$image" "$evidence"
printf '%s\n%s\n' "$python_image" "$rust_image" > "$evidence/base-images.txt"
(cd "$evidence" && sha256sum base-images.txt > base-images.sha256)
```

`context`, `image` и `evidence` задаются заранее уникальными для текущего запуска. Контейнеры не получают host mounts, host network, пользовательские профили или опубликованные порты. Подробные ограничения, сравнение и исторические результаты описаны в [API.md](baseline/API.md). Новые сборки не заменяют зафиксированные исторические свидетельства.

## Legacy packaging и release

- Сборочные точки входа: `Makefile`, `scripts/package/package-all.sh`, `scripts/package/getversion.sh`, `scripts/check_tauri_server.py`, `scripts/package/host-abi-gate.sh`, `scripts/package/assert-windows-pe-arch.py` и существующие component Makefiles.
- Для Tauri root `make build TAURI_BUILD=true` экспортирует исходную `AW_VERSION` (включая `-research`), если не задано явное значение. В отдельном checkout до компиляции сверить pin через `scripts/check_tauri_server.py`, настроить версию/updater через `scripts/package/configure_tauri_release.py` согласно [UPDATER.md](../../scripts/package/UPDATER.md).
- Research Edition: сначала проверить `python3 scripts/patch_research_edition_profile.py <qt|tauri> --check`. В одноразовой копии выполнить `preset=$(python3 scripts/package/prepare_research_sources.py <qt|tauri>)` и только при exit 0 экспортировать `AW_PRESET_CATEGORY_SETS="$preset"` и `AW_RESEARCH_EDITION=true`. Подготовка применяет обязательные privacy patchers до первой компиляции. Для публикуемого Tauri Research build обязательно передать `--research --require-signing-key` и отдельные research keys через безопасно подготовленное окружение; secretless smoke не имеет update trust. Не выводить ключи. После исходного build/test, проверяющего обычные profile defaults, применить `python3 scripts/patch_research_edition_profile.py <qt|tauri>` и пересобрать затронутые Rust binaries (`make -C aw-server-rust aw-server SKIP_WEBUI=true` для Qt или `make -C aw-tauri build` для Tauri) с тем же окружением перед упаковкой. При любой ошибке прекратить сборку; частично подготовленный checkout не использовать для выпуска.
- Подготовка пакетов и release metadata проводится отдельно от сборки. Проверить фактический состав, архитектуру, ABI, подписи, хеши и профильную изоляцию. Релиз, подпись, публикация или обновление не запускаются автоматически. Полноценная platform/release acceptance остаётся отдельной задачей.

Проверка отсутствия workflows в индексе и рабочем дереве корня и рекурсивных сабмодулей: `python -X utf8 -B -m unittest discover -s scripts/tests/migration_sources -p test_no_github_actions.py -v`. Все сабмодули должны быть инициализированы. Решения P01–P09, agreed denominator, G0–G9 и RELEASE_NO_GO не меняются из-за отказа от Actions.
## Постоянный Cargo cache на trust-test

Для всех Rust-сборок используй `bash scripts/migration/build-trust-test.sh` из отдельного checkout с инициализированными рекурсивными сабмодулями. Скрипт проверяет закреплённые SHA сабмодулей, создаёт source snapshot без Git metadata и старых build outputs, синхронизирует его в постоянный `tbuild` workspace и запускает ограниченный `tbuild exec`. Стабильный путь snapshot позволяет `tbuild` повторно использовать тот же source workspace между запусками, поэтому каждый run не хранит отдельную копию исходников.

```bash
bash scripts/migration/build-trust-test.sh status
bash scripts/migration/build-trust-test.sh prune
bash scripts/migration/build-trust-test.sh root -- cargo fmt --all --check
bash scripts/migration/build-trust-test.sh root -- cargo check --workspace --locked
bash scripts/migration/build-trust-test.sh root -- cargo test --workspace --locked
bash scripts/migration/build-trust-test.sh aw-server-rust -- cargo check --workspace --locked
bash scripts/migration/build-trust-test.sh awatcher -- cargo check --locked
bash scripts/migration/build-trust-test.sh aw-notify -- cargo check --locked
bash scripts/migration/build-trust-test.sh aw-tauri -- cargo check --locked
```

Контейнер использует постоянный том `tbuild` по пути `/cache/activitywatch`. `CARGO_HOME` общий для проекта и расположен в `/cache/activitywatch/cargo-home`. Корневой workspace сохраняет прежний `CARGO_TARGET_DIR`. Остальные получают постоянные подкаталоги `workspaces/<workspace_key>` под тем же корнем версии Rust и target triple. Переменные `AW_CARGO_*_TARGET_DIR` указывают на соответствующие каталоги. Разделение исключает повторное использование локального aw-models, собранного с несовместимым serde_json из другого Cargo.lock. При первом переходе со старого смешанного кэша перепроверить сборку aw-models из исходников до запуска тестов.

По умолчанию используются Rust `1.99.0`, лимиты контейнера 2 CPU и 8 GiB RAM, `CARGO_BUILD_JOBS=1`, `CARGO_INCREMENTAL=0`, `RUST_TEST_THREADS=1`, `CARGO_PROFILE_DEV_DEBUG=0`, `CARGO_PROFILE_TEST_DEBUG=0` и `CARGO_PROFILE_*_BUILD_OVERRIDE_DEBUG=0`. `CARGO_INCREMENTAL=0` отключает дополнительные rustc incremental state-файлы, а отсутствие debug symbols уменьшает размер объектных файлов. Cargo повторно использует готовые артефакты и fingerprints из постоянного target-каталога.

Изменить образ, лимиты или версию toolchain можно через `AW_TBUILD_IMAGE`, `AW_TBUILD_CPU`, `AW_TBUILD_RAM` и `AW_RUST_TOOLCHAIN`. Не задавай временные `CARGO_HOME` или `CARGO_TARGET_DIR` для обычных сборок. Не запускай `cargo clean` между итерациями. Команда `status` показывает занимаемое место по Cargo home, дереву target-dir, сохранённым run results и постоянному source workspace.

Для проверки native smoke используй `AW_CARGO_ROOT_TARGET_DIR` внутри команды, запущенной через wrapper, например `"$AW_CARGO_ROOT_TARGET_DIR/debug/aw-engine"`. Артефакты и evidence сохраняй отдельно от checkout, как указано выше.

Если нужен временный build из изменённого checkout для локальной диагностики, допускается `AW_BUILD_ALLOW_DIRTY=1`. Такой запуск записывает hash source snapshot и не заменяет требование выполнять acceptance build из чистого checkout.

## Query parity build cache

Сборку сервера для query parity запускай через тот же wrapper, чтобы она использовала постоянный target `aw-server-rust`:

```bash
bash scripts/migration/build-trust-test.sh aw-server-rust -- cargo build --locked --release --bin aw-server
```

Сам query-parity harness сохраняет свой явно заданный `CARGO_TARGET_DIR` для изолированных тестовых запусков. При обычном запуске он использует `AW_CARGO_SERVER_RUST_TARGET_DIR`, переданный cache runner.
