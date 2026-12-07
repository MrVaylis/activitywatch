# ActivityWatch Web UI scaffold

Автономный SvelteKit 3 frontend для M6.1–M6.3; частичный функциональный срез M6.2/M6.5 на синтетических данных.

## Сборка и проверки

Сборку и проверки, требующие сборки, выполнять в изолированном checkout на `trust-test` по [BUILD.md](../docs/migration/BUILD.md). Требуются Bun 1.4+ и Node.js 22.17+.

```powershell
bun install --frozen-lockfile
bun run check
bun test
bun run build
bun run build:static
bun run test:production
```

`bun run build` создаёт standalone-артефакт официального `@sveltejs/adapter-bun` в `build-bun/`. `bun run start` запускает его на `127.0.0.1` (порт по умолчанию 3000); порт можно задать переменной `PORT`. Dev и preview также по умолчанию слушают только loopback. `bun run build:static` создаёт независимый артефакт `build/` для встраивания в native runtime. Оба таргета используют одну кодовую базу и `bun.lock`.

## Текущий транспорт

Основные экраны по умолчанию используют `FixtureTransport` и искусственные записи из `src/lib/api/fixtures.ts`. `/query` содержит первый read-only native-срез: по явному запуску `NativeQueryClient` проверяет `/api/v1/info`, принимает только `v1` и `synthetic`, затем отправляет DSL в `/api/v1/query` через same-origin `HttpApiTransport` и проверяет envelope результата. Без native backend запрос завершится явной ошибкой. Этот preflight предназначен для разработки на синтетических данных, а не для авторизации доступа к профилю. Рабочие профили в этом срезе не используются. Редактор, сохранение запросов, таблицы/графики, полный DSL и native static serving требуют дальнейшей реализации и приёмки.

API client содержит abort/latest-response guard по независимым read lanes, ограниченный TTL/LRU cache и profile-scoped cache keys. Activity query использует отдельный scope на потребителя. Bucket reads изолированы по bucket ID. Записи сериализуются по setting key или bucket ID и не отменяются клиентом после dispatch. После любой попытки мутации соответствующий кэш инвалидируется, включая неоднозначный сетевой исход, когда сервер мог применить запись без доставки ответа. Смена профиля отменяет активные чтения и очищает кэш. `RequestState` предоставляет реактивное состояние загрузки для Svelte 5 Runes.

## Маршруты и статус переноса

Навигация сохраняет URL из legacy `route.ts`, включая activity deep links, bucket details, trends host, шесть settings groups и redirect `/settings/category-builder` → `/category-builder`. Неперенесённые экраны отображают явный scaffold state. Наличие маршрута не означает функциональный parity.

Standalone Bun server обслуживает известные UI routes и возвращает 404 для неизвестных API, assets и маршрутов. Static adapter генерирует SPA fallback `200.html` для refresh/deep links. При встраивании Axum должен отдельно ограничивать fallback известными UI routes, исключая API, отсутствующие assets и неизвестные методы согласно `docs/migration/ARCHITECTURE.md`. `bun run test:production` проверяет standalone HTTP-контракт на временном loopback-порту и обязательные файлы статического артефакта.

Визуальная приёмка, browser matrix, accessibility, legacy golden/E2E, API runtime compatibility и native WebView acceptance остаются отдельными gates.

### Browser performance fixture

На `trust-test` соберите отдельный тестовый bundle командой `bun build tests/performance-browser.ts --target=browser --outfile <evidence>/performance-browser.js`, затем поместите рядом `tests/performance-browser.html`. Обслуживайте эти файлы локальным loopback HTTP-сервером вне production-артефакта. В Chromium откройте HTML, нажмите Run benchmark и сохраните JSON. Набор фиксирован: 60 000 событий для clipping и трендов, 5 000 для AFK и 1 200 форматирований дат. Каждая операция имеет один прогрев и пять синхронных измерений, независимых от rAF. Отдельная кнопка Run frame diagnostic измеряет до пяти интервалов между соседними rAF в покое с таймаутом 2 с (браузер может задержать сам таймер), возвращает статус и видимость вкладки. Эти интервалы не измеряют compositor FPS. Для сравнения ревизий используйте одинаковый тестовый исходник, браузер и аппаратное окружение, проверяйте checksum и отдельно снимайте renderer/heap/GPU evidence. Тестовые файлы не входят в production build. Этот ограниченный сценарий не заменяет Q3 или G6.

## Срез M6: fixture activity и источники

- [x] Сопоставлены обязательные функции с `docs/migration/baseline/UI.md` (209 cases).
- [x] Изолированы события каждого bucket. Добавлены второе устройство, пустой источник, отдельные AFK и browser events. Fixture query `fixture:activity` вычисляет результат по интервалам, неизвестный DSL отклоняется.
- [x] `/activity/:host/.../view/...`: день, неделя (понедельник), месяц, год, всё время, пользовательский диапазон (даты включительно), переходы по соседним периодам и выбор одного/всех устройств. UTC и полуоткрытые интервалы; группы категорий/приложений/заголовков рассчитываются по отфильтрованным window events.
- [x] `/timeline`, `/search`: общий набор событий с provenance bucket/host/client, фильтры по диапазону, host, client, category, тексту/regex, минимальной длительности. Известные AFK интервалы вычитаются по совпадающему host. Просмотр исходного JSON события без мутации, порционная выдача по 50 строк.
- [x] `/buckets`, `/buckets/:id`: группировка по host, counts, метаданные, выборка событий, экспорт одного/всех бакетов в JSON и выборки в CSV. `/report` и `/work-report`: сводка категорий по тем же интервалам и локальный CSV/JSON экспорт.
- [x] `/trends`, `/trends/:host`: сравнение с предыдущим интервалом той же длины за 7, 30 или 90 дней, выбор конечной даты, устройства и категории. Дневная и недельная разбивка UTC, известные AFK-интервалы вычитаются. Итоги двух окон и строки таблицы используют одну отфильтрованную выборку для каждого периода. Смена устройства обновляет URL.
- [x] RequestState очищает данные предыдущей выборки при начале нового запроса; retry/refresh очищают кэш, ошибка/empty/loading разделены. Unit tests покрывают модель, транспорт, диапазоны, изоляцию, фильтры и сериализацию.
- [x] WebUI имеет собственную локальную SVG-иконку. `/settings/appearance` позволяет переключаться между системной, светлой и тёмной темами; выбор хранится в браузере, независим от профиля ActivityWatch и применяется при загрузке страницы.
- [ ] G6/legacy acceptance: выполнен smoke в одном встроенном Chromium. Матрица браузеров и WebView, полный legacy E2E, golden, HTTP, accessibility, performance и визуальная приёмка владельцем остаются открытыми.

Затронутые требования (частичное покрытие реализации): R015–019, R021, R023–025, R028, R041–042, R050, R062, R066–071, R075–081, R086–090, R092–095, R117–120. Длительности суммируются, включая пересечения интервалов. Legacy deduplication, DST/logical day и synced/mobile/audible/stopwatch semantics остаются открытыми. Поиск regex применяется к синтетическому JSON события. Report/work-report здесь базовые сводки. Расчёт break time, saved reports и точный legacy DSL открыты. Bucket JSON следует wire map `buckets` без event IDs. Импорт и round-trip через сервер ещё открыты. Категории берутся из fixture event data. CRUD, настройки и остальные аналитические экраны остаются следующими срезами.
