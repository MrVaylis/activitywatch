# ActivityWatch Web UI scaffold

Автономный SvelteKit frontend для этапов M6.1 и базовой инфраструктуры M6.3.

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
