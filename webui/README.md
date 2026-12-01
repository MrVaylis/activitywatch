# ActivityWatch Web UI scaffold

Автономный SvelteKit frontend для M6.1–M6.3; частичный функциональный срез M6.2/M6.5 на синтетических данных.

## Локальная работа

```powershell
bun install
bun run check
bun test
bun run build
```

`bun install` создаёт `bun.lock`. Dev и preview по умолчанию слушают только `127.0.0.1`.

## Текущий транспорт

Интерфейс по умолчанию использует `FixtureTransport` и искусственные записи из `src/lib/api/fixtures.ts`. Он не обращается к ActivityWatch server, внешним AI или источникам личной истории. `HttpApiTransport` реализует типизированный same-origin HTTP transport для будущего подключения, но не подключён к runtime-конфигурации этого scaffold.

API client содержит abort/latest-response guard по независимым read lanes, ограниченный TTL/LRU cache и profile-scoped cache keys. Activity query использует отдельный scope на потребителя. Bucket reads изолированы по bucket ID. Записи сериализуются по setting key или bucket ID и не отменяются клиентом после dispatch. После любой попытки мутации соответствующий кэш инвалидируется, включая неоднозначный сетевой исход, когда сервер мог применить запись без доставки ответа. Смена профиля отменяет активные чтения и очищает кэш. `RequestState` предоставляет реактивное состояние загрузки для Svelte 5 Runes.

## Маршруты и статус переноса

Навигация сохраняет URL из legacy `route.ts`, включая activity deep links, bucket details, trends host, шесть settings groups и redirect `/settings/category-builder` → `/category-builder`. Неперенесённые экраны отображают явный scaffold state. Наличие маршрута не означает функциональный parity.

Static adapter генерирует SPA fallback `200.html` для refresh/deep links. Production server должен отдельно настроить fallback только для известных UI routes и исключить API, отсутствующие assets и неизвестные методы согласно `docs/migration/ARCHITECTURE.md`.

Визуальная приёмка, browser matrix, accessibility, legacy golden/E2E, API runtime compatibility и native WebView acceptance остаются отдельными gates.

## Срез M6: fixture activity и источники

- [x] Сопоставлены обязательные функции с `docs/migration/baseline/UI.md` (209 cases).
- [x] Изолированы события каждого bucket. Добавлены второе устройство, пустой источник, отдельные AFK и browser events. Fixture query `fixture:activity` вычисляет результат по интервалам, неизвестный DSL отклоняется.
- [x] `/activity/:host/.../view/...`: день, неделя (понедельник), месяц, год, всё время, пользовательский диапазон (даты включительно), переходы по соседним периодам и выбор одного/всех устройств. UTC и полуоткрытые интервалы; группы категорий/приложений/заголовков рассчитываются по отфильтрованным window events.
- [x] `/timeline`, `/search`: общий набор событий с provenance bucket/host/client, фильтры по диапазону, host, client, category, тексту/regex, минимальной длительности. Известные AFK интервалы вычитаются по совпадающему host. Просмотр исходного JSON события без мутации, порционная выдача по 50 строк.
- [x] `/buckets`, `/buckets/:id`: группировка по host, counts, метаданные, выборка событий, экспорт одного/всех бакетов в JSON и выборки в CSV. `/report` и `/work-report`: сводка категорий по тем же интервалам и локальный CSV/JSON экспорт.
- [x] RequestState очищает данные предыдущей выборки при начале нового запроса; retry/refresh очищают кэш, ошибка/empty/loading разделены. Unit tests покрывают модель, транспорт, диапазоны, изоляцию, фильтры и сериализацию.
- [ ] G6/legacy acceptance: E2E, golden, HTTP/native/browser/visual, accessibility и performance не подтверждены.

Затронутые требования (частичное покрытие реализации, не результаты E2E): R015–019, R021, R023–025, R028, R041–042, R050, R062, R066–071, R075–081, R090, R092–095, R117–120. Длительности — сумма интервалов, включая пересечения разных устройств; нет legacy deduplication, DST/logical day, synced/mobile/audible/stopwatch semantics. Поиск regex применяется к синтетическому JSON события. Report/work-report здесь базовые сводки, без расчёта break time, saved reports и точного legacy DSL. Bucket JSON следует wire map `buckets` без event IDs; импорт и round-trip через сервер не реализованы. Категории берутся из fixture event data, CRUD, настройки и остальные аналитические экраны остаются следующими срезами. Реальных профилей, серверных мутаций, внешних запросов и новых зависимостей нет.
