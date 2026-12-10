# Ручная сборка и проверки на trust-test

Решение владельца от 02.12.2026: GitHub Actions workflows отсутствуют во всём дереве собственных репозиториев. Сборка выполняется вручную на SSH-хосте `trust-test`. Push исходников не запускает сборку, тесты, CodeQL, автоматическое слияние или публикацию релиза.

## Рабочее окружение

1. На рабочем ПК проверить ветку, чистоту checkout, SHA root и `git submodule status --recursive`. Проверки исходников, diff и офлайн unit tests без компиляции допустимы локально.
2. Подключиться к `trust-test` с проверенным host key: `ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=15 trust-test`. При недоступности зафиксировать BLOCKED; не переносить сборку на другой хост или локальный ПК.
3. На хосте выбрать отдельный сборочный каталог, получить точный root SHA и рекурсивно инициализировать pinned submodules. Проверить совпадение всех gitlinks, наличие toolchain и свободные ресурсы. Не использовать рабочие БД, настоящие профили, служебные volumes или deployment checkout.
4. Ограничить jobs/test threads и время исполнения, сохранять версии инструментов, журнал команд, exit codes, SHA-256 артефактов и `git submodule status --recursive`. Завершить процессы, созданные проверкой, и вернуться в локальный checkout. Не публиковать артефакты и не развёртывать сервис без отдельного разрешения.

## Root Rust workspace (G1)

В отдельном Linux checkout при наличии Python 3.12+ и Rust 1.99.0 с `rustfmt` и `clippy` выполнить вручную следующие команды. Остановиться на ошибке; результаты Windows/macOS требуют соответствующей платформы и сохраняются отдельно. Эти команды не являются автоматическим CI.

```bash
export CARGO_BUILD_JOBS=1 CARGO_INCREMENTAL=0 RUST_TEST_THREADS=1
python3 -X utf8 -B scripts/migration/check_dependency_sources.py --scope workspace
cargo +1.99.0 fmt --all --check
cargo +1.99.0 clippy --workspace --all-targets --locked --jobs 1 -- -D warnings
cargo +1.99.0 test --workspace --locked --jobs 1 -- --test-threads=1
cargo +1.99.0 run -p aw-contracts --locked --bin export-contracts -- --check crates/aw-contracts/schema.json
python3 -X utf8 -B scripts/migration/generate_contract_types.py --check
python3 -X utf8 -B scripts/migration/check_ui_case_inventory.py
python3 -X utf8 -B -m unittest discover -s scripts/tests/migration_sources -v
cargo +1.99.0 metadata --locked --format-version 1 > migration-cargo-metadata.json
```

Сохранить metadata вне Git. Отдельно выполнить dependency/license/security audit и применимые packaging/ABI checks; прежние workflow jobs не засчитываются как новая проверка. Полный G1 и платформа не считаются PASS по одному Linux build.

Проверка UI inventory также выполняется офлайн до сборки. С флагом `--list-cases` она выдаёт JSON со всеми обязательными 209 парами requirement/case, fixture, ожидаемым результатом и SHA-256 исходной матрицы. `inventory_status=PASS` подтверждает только целостность каталога. Скрипт всегда возвращает `execution_status=NOT_RUN`; результаты фактической браузерной приёмки записываются отдельно в evidence. Вывод служит исходным перечнем для трассировки G6; развёрнутая матрица платформ, режимов и subcases утверждается и проверяется отдельно по Q0.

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
export CARGO_BUILD_JOBS=1 CARGO_INCREMENTAL=0 RUST_TEST_THREADS=1
cargo test -p aw-engine --locked --jobs 1 -- --test-threads=1
cargo test -p aw-engine --features embedded-webui --locked --jobs 1 -- --test-threads=1
cargo build -p aw-engine --features embedded-webui --locked --jobs 1
```

Для браузерного smoke укажите абсолютный путь к Chromium на `trust-test` в
`AW_CHROMIUM` и к `playwright-core/index.mjs` в `AW_PLAYWRIGHT`.
Установите инструменты в отдельный каталог проверок. Использованные версии
запишите в evidence. Пример для `playwright-core` 1.61.1 и стандартного каталога `target/`:

```bash
npm install --prefix "$tools" --no-audit --no-fund playwright-core@1.61.1
export AW_PLAYWRIGHT="$tools/node_modules/playwright-core/index.mjs"
timeout -k 10s 90s node scripts/tests/migration_webui/native_smoke.mjs \
  target/debug/aw-engine "$evidence/query-explorer.png"
sha256sum target/debug/aw-engine > "$evidence/native-artifacts.sha256"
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
