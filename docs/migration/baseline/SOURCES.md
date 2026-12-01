# M0.1 — зафиксированный снимок исходников

Снимок снят 2026-11-29 до начала реализации M0. Основной checkout — `master`, `3b9553f5439e24741ba4264cf2ee7fb32b330fad`, поверх `5a71603`. `git status --short` и staged diff пусты на старте; `git submodule status --recursive` показывает 18 экземпляров без признаков расхождения с gitlink. Все перечисленные репозитории проверены также через `git -C <path> rev-parse HEAD`, `branch --show-current` и `status --short --untracked-files=no`. История документации входит в снимок, код модулей совпадает с `5a71603`.

Статус M0.1 — **PARTIAL**. Исторический список gitlinks проверяется по Git-объектам. Подтверждение лицензионных notices `aw-watcher-input` и утверждение способа импорта истории остаются открытыми.

## Уникальные репозитории

Все origin находятся у `MrVaylis` на GitHub. Имена репозиториев совпадают с именем каталога, кроме `aw-notify` → `aw-notify-rs`; вложенные `media` и `aw-webui` используют одноимённые форки. Ветвь `master`, кроме `awatcher` (`main`). Факт публикации зафиксированного SHA проверяется отдельно перед push.

| Канонический путь | Полный SHA | Root license | Источники зависимостей в корне |
|---|---|---|---|
| `.` | `3b9553f5439e24741ba4264cf2ee7fb32b330fad` | `LICENSE.txt` | `.tool-versions`, `pyproject.toml`, `poetry.lock` |
| `aw-client` | `7c11f03bb797cfc1faccf3cb277b880fa579c854` | `LICENSE.txt` | `pyproject.toml`, `poetry.lock` |
| `aw-core` | `d1dc5703167e312965bb6f20dee83cd10a6be454` | `LICENSE.txt` | `pyproject.toml`, `poetry.lock` |
| `aw-notify` | `e5031b12ceb2724bf067206314bc4fd30ae4117a` | `LICENSE` | `Cargo.toml`, `Cargo.lock` |
| `aw-qt` | `00f1db327d50dad32137958cba129481602fa69a` | `LICENSE.txt` | `pyproject.toml`, `poetry.lock` |
| `aw-qt/media` | `a45151442aa33ed13d4fff8163bbb9b9e7636cee` | `LICENSE` | media |
| `aw-server` | `511c173c0c4ab64d20317e414941d77bcd2a0596` | `LICENSE.txt` | `pyproject.toml`, `poetry.lock` |
| `aw-server/aw-webui` | `90e1dc6ce30a3188ff0296162f1ac66287e88a6b` | `LICENSE.txt` | `package.json`, `package-lock.json` |
| `aw-server-rust` | `8a9ae4d3b206d58fbead1808a9fa613c764b05a8` | `LICENSE` | `Cargo.toml`, `Cargo.lock` |
| `aw-tauri` | `c67e23f1817f0bf7880dad4f7dcf58694933c3e3` | `LICENSE.txt` | `package.json`, `package-lock.json`; вложенные Rust manifest проверяются в M1 |
| `aw-watcher-afk` | `e1adf55eeb33aedf423bfdbeeb4130972532dc4a` | `LICENSE.txt` | `pyproject.toml`, `poetry.lock` |
| `aw-watcher-input` | `bd3b0a693bb5841196897a23c4c2b525e38ba969` | `MPL-2.0` в Python и npm манифестах. Комплект notices открыт | `pyproject.toml`, `poetry.lock`, `visualization/package.json`, `visualization/package-lock.json` |
| `aw-watcher-window` | `b14928cc944a36414b94df9b06a59b19e3c0e0b4` | `LICENSE.txt` | `pyproject.toml`, `poetry.lock` |
| `awatcher` | `6e3aeee8fe0cfbc870cc41bca0c357339f63e864` | `LICENSE` | `Cargo.toml`, `Cargo.lock` |

Файлы лицензий в остальных 13 корнях имеют заголовок Mozilla Public License Version 2.0. При переносе необходимо сохранить файлы лицензий, notices исходников, attribution медиа и third-party notices. Таблица фиксирует исходные манифесты и lock-файлы. Полный dependency/license audit и транзитивный SBOM остаются открытыми.

## Повторные экземпляры

| Повторный путь | Канонический путь с тем же SHA |
|---|---|
| `aw-server/aw-webui/media` | `aw-qt/media` |
| `aw-server-rust/aw-webui` | `aw-server/aw-webui` |
| `aw-server-rust/aw-webui/media` | `aw-qt/media` |
| `aw-tauri/aw-webui` | `aw-server/aw-webui` |
| `aw-tauri/aw-webui/media` | `aw-qt/media` |

13 уникальных подрепозиториев и 5 повторных экземпляров дают 18 gitlinks. С корнем получается 14 уникальных репозиториев.

## Лицензионное свидетельство aw-watcher-input

- Закреплённая ревизия `bd3b0a693bb5841196897a23c4c2b525e38ba969` содержит две явные декларации `MPL-2.0`. Python-декларация появилась в первом коммите `a08e2e6e63cba72a4d6cc1a3dcbdde29b379696e`. npm-декларация добавлена вместе с визуализацией в `810c4b3b5057d484bd173403441168325a347b22`. [Python-манифест](https://github.com/MrVaylis/aw-watcher-input/blob/bd3b0a693bb5841196897a23c4c2b525e38ba969/pyproject.toml), [npm-манифест](https://github.com/MrVaylis/aw-watcher-input/blob/bd3b0a693bb5841196897a23c4c2b525e38ba969/visualization/package.json).
- Полный список путей `git ls-tree -r --name-only` для закреплённой ревизии и `git log` по её истории не выявили файлов `LICENSE`, `LICENCE`, `COPYING`, `NOTICE` или `COPYRIGHT`. Поиск MPL-2.0 в отслеживаемых текстовых файлах нашёл две декларации пакетов и копию npm-декларации в `visualization/package-lock.json`. Заголовки MPL в исходниках не найдены. Upstream `master` на `58c440321c228bb5c62b27cd8e87adb603df651d` является предком pin и тоже не содержит отдельного файла лицензии в корне. [Upstream-дерево](https://github.com/ActivityWatch/aw-watcher-input/tree/58c440321c228bb5c62b27cd8e87adb603df651d).
- Итог инвентаризации: **MPL-2.0 декларирована, notices не подтверждены**. До переноса или поставки нужно получить подтверждение применимости MPL-2.0 к перенесённым файлам, зафиксировать источник текста лицензии и подготовить notices для собственных и сторонних файлов. Утверждение комплекта остаётся за владельцем. Условия распространения исходников и сохранения notices описаны в разделах 3.1 и 3.4 MPL-2.0. [Текст MPL-2.0](https://www.mozilla.org/en-US/MPL/2.0/), [пояснения Mozilla](https://www.mozilla.org/en-US/MPL/2.0/FAQ/).

## Инструменты

| Инструмент | Фактически доступный | Legacy pin из `.tool-versions` |
|---|---|---|
| Git | 2.52.0.windows.1 | — |
| Python | 3.12.10 | 3.9.13 |
| Poetry | NOT_FOUND | 1.5.1 |
| Rust | 1.100.0-nightly (bff8e12ff 2026-08-26) | nightly |
| Cargo | 1.100.0-nightly (e8cb624d5 2026-08-22) | — |
| Bun | 1.4.2 | — |
| Node.js | 26.1.0 | 16.20.2 |

Legacy pins и реально доступные инструменты различаются; M0 не подтверждает воспроизводимую legacy сборку.

## Проверки и сохранение истории

Команды (exit 0 на исходном checkout): `git status --short`, `git diff --stat`, `git diff --cached --stat`, `git submodule status --recursive`, `git -C <path> rev-parse HEAD`, `git -C <path> branch --show-current`, `git -C <path> remote get-url origin`, `git -C <path> ls-files`, `git -C <path> status --short --untracked-files=no`.

Для повторной проверки из корня проекта в checkout с уже инициализированными рекурсивными submodules и локально доступными историческими коммитами:

```powershell
python -X utf8 -B scripts/migration/check_source_inventory.py
```

Скрипт берёт корневую ревизию из строки `.` таблицы, рекурсивно читает `git ls-tree` в каждом закреплённом коммите и сверяет все пути и SHA с обеими таблицами. Расхождение в пути или SHA, неинициализированный submodule и отсутствующий объект приводят к ненулевому коду выхода. Сеть и сборка для проверки не нужны. Проверка охватывает локальные исторические gitlinks и доступность их деревьев. Доступность форков из чистого клона, зависимости, лицензии и notices проверяются отдельно.

Действующий способ сохранить историю — держать исходные форки и их gitlinks с полными SHA. Для будущего переноса [ADR-001](../ADR-001.md#сохранение-истории-при-переносе) описывает кандидат на импорт с сохранением исходных коммитов и условия его утверждения.
