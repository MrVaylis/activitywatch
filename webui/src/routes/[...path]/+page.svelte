<script lang="ts">
  import { onDestroy } from 'svelte';
  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import {
    Activity,
    ArrowRight,
    CalendarDays,
    Clock3,
    Database,
    FileSearch,
    RefreshCw,
    Sparkles,
    Timer,
  } from '@lucide/svelte';
  import Badge from '$lib/components/ui/badge.svelte';
  import Button from '$lib/components/ui/button.svelte';
  import Card from '$lib/components/ui/card.svelte';
  import { api } from '$lib/api';
  import { RequestState } from '$lib/api/request-state.svelte';
  import type {
    ActivityEvent,
    BucketMetadata,
    QueryRequest,
    QueryResult,
    ServerInfo,
  } from '$lib/api/types';
  import { settingsGroups } from '$lib/navigation';
  import { resolveLegacyRoute } from '$lib/navigation/legacy-routes';

  const infoState = new RequestState<ServerInfo>();
  const bucketsState = new RequestState<Record<string, BucketMetadata>>();
  const eventsState = new RequestState<ActivityEvent[]>();
  const queryState = new RequestState<QueryResult[]>();

  let route = $derived(resolveLegacyRoute(page.url.pathname));
  let selectedPeriod = $state('today');
  let searchTerm = $state('');
  let bucketList = $derived(Object.values(bucketsState.data ?? {}));
  let filteredEvents = $derived(
    (eventsState.data ?? []).filter((event) => {
      const haystack = `${event.data.app ?? ''} ${event.data.title ?? ''} ${event.data.category ?? ''}`;
      const search = searchTerm.trim().toLowerCase();
      return search.length === 0 || String(haystack).toLowerCase().includes(search);
    }),
  );
  let totalSeconds = $derived(filteredEvents.reduce((total, event) => total + event.duration, 0));
  let selectedBucket = $derived(
    route.kind === 'bucket'
      ? bucketList.find((bucket) => bucket.id === route.params?.id)
      : undefined,
  );

  $effect(() => {
    const currentRoute = route;
    if (currentRoute.redirectTo) {
      void goto(currentRoute.redirectTo, { replaceState: true });
      return;
    }

    if (currentRoute.kind === 'home') {
      void infoState.load((signal) => api.getInfo(signal));
      void bucketsState.load((signal) => api.getBuckets(signal));
      void eventsState.load((signal) => api.getEvents('fixture-window', {}, signal));
      queryState.cancel();
      return;
    }

    if (['activity', 'buckets', 'bucket', 'timeline'].includes(currentRoute.kind)) {
      infoState.cancel();
      void bucketsState.load((signal) => api.getBuckets(signal));
      const bucketId =
        currentRoute.kind === 'bucket'
          ? (currentRoute.params?.id ?? 'fixture-window')
          : 'fixture-window';
      void eventsState.load((signal) => api.getEvents(bucketId, {}, signal));
      if (currentRoute.kind === 'activity') {
        void queryState.load((signal) => api.query(defaultQueryRequest(), 'activity', signal));
      } else {
        queryState.cancel();
      }
      return;
    }

    infoState.cancel();
    bucketsState.cancel();
    eventsState.cancel();
    queryState.cancel();
  });

  function defaultQueryRequest(): QueryRequest {
    return {
      timeperiods: [selectedPeriod],
      query: 'fixture:activity',
      options: { cache: true },
    };
  }

  function refreshActivity(): void {
    const request: QueryRequest = {
      timeperiods: [selectedPeriod],
      query: 'fixture:activity',
      options: { cache: true, search: searchTerm },
    };
    void queryState.load((signal) => api.query(request, 'activity', signal));
    void eventsState.load((signal) => api.getEvents('fixture-window', {}, signal));
  }

  function formatDuration(seconds: number): string {
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    if (hours === 0) return `${minutes} мин`;
    return `${hours} ч ${minutes} мин`;
  }

  function formatTimestamp(timestamp: string): string {
    return new Intl.DateTimeFormat('ru-RU', {
      dateStyle: 'medium',
      timeStyle: 'short',
      timeZone: 'UTC',
    }).format(new Date(timestamp));
  }

  function eventValue(event: ActivityEvent, key: string): string {
    const value = event.data[key];
    return typeof value === 'string' ? value : String(value ?? '—');
  }

  onDestroy(() => {
    infoState.cancel();
    bucketsState.cancel();
    eventsState.cancel();
    queryState.cancel();
  });
</script>

{#if route.kind === 'home'}
  <div class="space-y-7">
    <section
      class="relative overflow-hidden rounded-3xl border border-border bg-card px-6 py-7 shadow-sm sm:px-8 sm:py-9"
    >
      <div
        class="pointer-events-none absolute -right-12 -top-24 size-72 rounded-full bg-primary/10 blur-3xl"
      ></div>
      <div class="relative flex flex-col justify-between gap-6 md:flex-row md:items-end">
        <div class="max-w-2xl">
          <div class="flex flex-wrap items-center gap-2">
            <Badge variant="success">Синтетический профиль</Badge>
            <span class="text-[11px] text-muted-foreground">04 ноября 2024 · UTC</span>
          </div>
          <h1 class="mt-5 text-3xl font-semibold tracking-tight sm:text-[38px]">
            Ваша активность, в фокусе
          </h1>
          <p class="mt-3 max-w-xl text-sm leading-6 text-muted-foreground">
            Автономная оболочка ActivityWatch. Сейчас отображается детерминированный
            демонстрационный набор.
          </p>
        </div>
        <a
          href="/activity/fixture-host/day/2024-11-04/view/summary"
          class="inline-flex h-10 items-center justify-center gap-2 rounded-lg bg-primary px-4 text-sm font-semibold text-primary-foreground shadow-sm transition hover:brightness-105"
        >
          Открыть активность <ArrowRight size={16} />
        </a>
      </div>
    </section>

    {#if infoState.status === 'error'}
      <Card class="border-red-500/30 p-4 text-sm text-red-600"
        >Ошибка загрузки синтетического профиля. {infoState.error}</Card
      >
    {/if}

    <div class="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <Card class="p-5">
        <div class="flex items-center justify-between text-muted-foreground">
          <span class="text-xs font-medium">Источники данных</span><Database size={17} />
        </div>
        <p class="mt-4 text-3xl font-semibold tracking-tight">{bucketList.length}</p>
        <p class="mt-1 text-[11px] text-muted-foreground">Synthetic buckets</p>
      </Card>
      <Card class="p-5">
        <div class="flex items-center justify-between text-muted-foreground">
          <span class="text-xs font-medium">Зафиксировано</span><Clock3 size={17} />
        </div>
        <p class="mt-4 text-3xl font-semibold tracking-tight">{formatDuration(totalSeconds)}</p>
        <p class="mt-1 text-[11px] text-muted-foreground">Сумма длительностей fixture events</p>
      </Card>
      <Card class="p-5">
        <div class="flex items-center justify-between text-muted-foreground">
          <span class="text-xs font-medium">События</span><Activity size={17} />
        </div>
        <p class="mt-4 text-3xl font-semibold tracking-tight">{eventsState.data?.length ?? '—'}</p>
        <p class="mt-1 text-[11px] text-muted-foreground">В демонстрационном интервале</p>
      </Card>
      <Card class="p-5">
        <div class="flex items-center justify-between text-muted-foreground">
          <span class="text-xs font-medium">Профиль</span><Sparkles size={17} />
        </div>
        <p class="mt-4 text-xl font-semibold tracking-tight">
          {infoState.data?.version ?? 'fixture'}
        </p>
        <p class="mt-1 text-[11px] text-muted-foreground">Изолированный transport</p>
      </Card>
    </div>

    <div class="grid gap-5 xl:grid-cols-[1.4fr_1fr]">
      <Card class="p-5 sm:p-6">
        <div class="flex items-center justify-between gap-3">
          <div>
            <h2 class="text-base font-semibold">Последние события</h2>
            <p class="mt-1 text-xs text-muted-foreground">
              Синтетическая последовательность по UTC
            </p>
          </div>
          <a href="/timeline" class="text-xs font-semibold text-primary hover:underline"
            >Вся лента</a
          >
        </div>
        <div class="mt-5 space-y-4">
          {#each (eventsState.data ?? []).slice(0, 4) as event (event.id)}
            <div class="flex items-start gap-3">
              <span class="mt-1.5 size-2 rounded-full bg-primary/70"></span>
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                  <p class="truncate text-sm font-medium">{eventValue(event, 'app')}</p>
                  <span class="text-[11px] tabular-nums text-muted-foreground"
                    >{formatDuration(event.duration)}</span
                  >
                </div>
                <p class="mt-0.5 truncate text-xs text-muted-foreground">
                  {eventValue(event, 'title')}
                </p>
              </div>
            </div>
          {/each}
          {#if eventsState.status === 'loading' && !eventsState.data}
            <p class="text-sm text-muted-foreground">Загрузка fixture…</p>
          {/if}
        </div>
      </Card>

      <Card class="p-5 sm:p-6">
        <div class="flex items-center justify-between">
          <div>
            <h2 class="text-base font-semibold">Быстрый переход</h2>
            <p class="mt-1 text-xs text-muted-foreground">Маршруты legacy UI</p>
          </div>
          <CalendarDays size={18} class="text-muted-foreground" />
        </div>
        <div class="mt-5 grid gap-2">
          <a
            href="/buckets"
            class="flex items-center justify-between rounded-xl border border-border px-3 py-3 text-sm transition hover:bg-accent"
            ><span>Источники данных</span><ArrowRight size={15} class="text-muted-foreground" /></a
          >
          <a
            href="/trends"
            class="flex items-center justify-between rounded-xl border border-border px-3 py-3 text-sm transition hover:bg-accent"
            ><span>Тренды</span><ArrowRight size={15} class="text-muted-foreground" /></a
          >
          <a
            href="/settings/appearance"
            class="flex items-center justify-between rounded-xl border border-border px-3 py-3 text-sm transition hover:bg-accent"
            ><span>Внешний вид</span><ArrowRight size={15} class="text-muted-foreground" /></a
          >
        </div>
      </Card>
    </div>
  </div>
{:else if route.kind === 'activity'}
  <div class="space-y-6">
    <section class="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
      <div>
        <div class="flex items-center gap-2">
          <Badge variant="success">SYNTHETIC</Badge><span class="text-xs text-muted-foreground"
            >Host · {route.params?.host}</span
          >
        </div>
        <h1 class="mt-3 text-3xl font-semibold tracking-tight">Активность</h1>
        <p class="mt-2 text-sm text-muted-foreground">
          Представление {route.params?.viewId ?? 'default'} · {route.params?.periodLength ?? 'day'} ·
          {route.params?.date ?? 'fixture'}
        </p>
      </div>
      <Button variant="outline" size="sm" onclick={refreshActivity}>
        <RefreshCw size={14} /> Обновить данные
      </Button>
    </section>

    <Card class="flex flex-col gap-3 p-4 sm:flex-row sm:items-center">
      <label
        class="flex min-w-0 flex-1 items-center gap-2 rounded-lg border border-input bg-background px-3 py-2"
      >
        <FileSearch size={16} class="shrink-0 text-muted-foreground" />
        <input
          bind:value={searchTerm}
          class="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
          placeholder="Фильтр по приложению или заголовку"
        />
      </label>
      <label
        class="flex items-center gap-2 rounded-lg border border-input bg-background px-3 py-2 text-xs text-muted-foreground"
      >
        <CalendarDays size={15} />
        <select
          bind:value={selectedPeriod}
          class="bg-transparent text-sm text-foreground outline-none"
        >
          <option value="today">Сегодня</option>
          <option value="week">Неделя</option>
          <option value="month">Месяц</option>
          <option value="alltime">Всё время</option>
        </select>
      </label>
    </Card>

    <div class="grid gap-4 sm:grid-cols-3">
      <Card class="p-5"
        ><p class="text-xs text-muted-foreground">Длительность событий</p>
        <p class="mt-2 text-2xl font-semibold">{formatDuration(totalSeconds)}</p></Card
      >
      <Card class="p-5"
        ><p class="text-xs text-muted-foreground">События в выборке</p>
        <p class="mt-2 text-2xl font-semibold">{filteredEvents.length}</p></Card
      >
      <Card class="p-5"
        ><p class="text-xs text-muted-foreground">Состояние запроса</p>
        <p class="mt-2 text-sm font-semibold">
          {queryState.status === 'loading'
            ? 'Загрузка'
            : queryState.status === 'error'
              ? 'Ошибка'
              : 'Готово'}
        </p></Card
      >
    </div>

    {#if queryState.error}
      <Card class="border-red-500/30 p-4 text-sm text-red-600"
        >Query request failed. {queryState.error}</Card
      >
    {/if}
    <Card class="overflow-hidden">
      <div class="flex items-center justify-between border-b border-border px-5 py-4">
        <div>
          <h2 class="text-sm font-semibold">События</h2>
          <p class="mt-1 text-xs text-muted-foreground">Время показано в UTC</p>
        </div>
        <Badge variant="muted">{filteredEvents.length} rows</Badge>
      </div>
      <div class="divide-y divide-border">
        {#each filteredEvents as event (event.id)}
          <div class="grid gap-2 px-5 py-4 sm:grid-cols-[150px_1fr_130px] sm:items-center">
            <span class="text-xs tabular-nums text-muted-foreground"
              >{formatTimestamp(event.timestamp)}</span
            >
            <div class="min-w-0">
              <p class="truncate text-sm font-medium">{eventValue(event, 'app')}</p>
              <p class="mt-0.5 truncate text-xs text-muted-foreground">
                {eventValue(event, 'title')}
              </p>
            </div>
            <span class="text-xs font-medium tabular-nums text-muted-foreground sm:text-right"
              >{formatDuration(event.duration)}</span
            >
          </div>
        {/each}
        {#if filteredEvents.length === 0}
          <div class="px-5 py-12 text-center">
            <p class="text-sm font-medium">Нет событий для выбранного фильтра</p>
            <p class="mt-1 text-xs text-muted-foreground">
              Измените строку поиска или сбросьте фильтр
            </p>
          </div>
        {/if}
      </div>
    </Card>
  </div>
{:else if route.kind === 'buckets' || route.kind === 'bucket'}
  <div class="space-y-6">
    <div class="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
      <div>
        <Badge variant="success">SYNTHETIC DATA</Badge>
        <h1 class="mt-3 text-3xl font-semibold tracking-tight">{route.title}</h1>
        <p class="mt-2 text-sm text-muted-foreground">{route.description}</p>
      </div>
      <Button
        variant="outline"
        size="sm"
        onclick={() => void bucketsState.load((signal) => api.getBuckets(signal))}
        ><RefreshCw size={14} /> Обновить</Button
      >
    </div>
    {#if route.kind === 'bucket'}
      {#if selectedBucket}
        <Card class="p-5 sm:p-6">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <h2 class="text-lg font-semibold">{selectedBucket.name}</h2>
            <Badge variant="outline">{selectedBucket.type}</Badge>
          </div>
          <dl class="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt class="text-xs text-muted-foreground">Bucket ID</dt>
              <dd class="mt-1 break-all text-sm font-medium">{selectedBucket.id}</dd>
            </div>
            <div>
              <dt class="text-xs text-muted-foreground">Client</dt>
              <dd class="mt-1 text-sm font-medium">{selectedBucket.client}</dd>
            </div>
            <div>
              <dt class="text-xs text-muted-foreground">Hostname</dt>
              <dd class="mt-1 text-sm font-medium">{selectedBucket.hostname}</dd>
            </div>
            <div>
              <dt class="text-xs text-muted-foreground">Created</dt>
              <dd class="mt-1 text-sm font-medium">{formatTimestamp(selectedBucket.created)}</dd>
            </div>
          </dl>
        </Card>
      {:else}
        <Card class="p-6 text-sm text-muted-foreground"
          >Bucket отсутствует в синтетическом наборе.</Card
        >
      {/if}
    {/if}
    <Card class="overflow-hidden">
      <div class="border-b border-border px-5 py-4">
        <h2 class="text-sm font-semibold">Источники</h2>
        <p class="mt-1 text-xs text-muted-foreground">{bucketList.length} fixture buckets</p>
      </div>
      <div class="divide-y divide-border">
        {#each bucketList as bucket (bucket.id)}
          <a
            href={`/buckets/${encodeURIComponent(bucket.id)}`}
            class="flex flex-col gap-2 px-5 py-4 transition hover:bg-accent/60 sm:flex-row sm:items-center sm:justify-between"
          >
            <div class="min-w-0">
              <p class="truncate text-sm font-medium">{bucket.name}</p>
              <p class="mt-1 truncate text-xs text-muted-foreground">
                {bucket.id} · {bucket.client}
              </p>
            </div>
            <div class="flex items-center gap-3">
              <Badge variant="outline">{bucket.type}</Badge><ArrowRight
                size={15}
                class="text-muted-foreground"
              />
            </div>
          </a>
        {/each}
      </div>
    </Card>
  </div>
{:else if route.kind === 'timeline'}
  <div class="space-y-6">
    <div>
      <Badge variant="success">SYNTHETIC DATA</Badge>
      <h1 class="mt-3 text-3xl font-semibold tracking-tight">Лента событий</h1>
      <p class="mt-2 text-sm text-muted-foreground">Последовательность событий fixture-профиля</p>
    </div>
    <Card class="divide-y divide-border overflow-hidden">
      {#each eventsState.data ?? [] as event (event.id)}
        <div class="flex gap-4 px-5 py-5">
          <div class="flex w-16 shrink-0 flex-col items-center">
            <span class="text-xs font-semibold tabular-nums"
              >{new Date(event.timestamp).toISOString().slice(11, 16)}</span
            ><span class="mt-2 h-full w-px bg-border"></span>
          </div>
          <div class="min-w-0 flex-1 pb-2">
            <p class="text-sm font-semibold">{eventValue(event, 'app')}</p>
            <p class="mt-1 text-xs text-muted-foreground">{eventValue(event, 'title')}</p>
            <div class="mt-3 flex items-center gap-2">
              <Badge variant="muted">{eventValue(event, 'category')}</Badge><span
                class="text-[11px] text-muted-foreground">{formatDuration(event.duration)}</span
              >
            </div>
          </div>
        </div>
      {/each}
    </Card>
  </div>
{:else if route.kind === 'settings'}
  <div class="space-y-6">
    <div>
      <Badge variant="muted">ROUTE SCAFFOLD</Badge>
      <h1 class="mt-3 text-3xl font-semibold tracking-tight">Настройки</h1>
      <p class="mt-2 text-sm text-muted-foreground">
        Сохранены legacy deep links для всех шести групп настроек.
      </p>
    </div>
    <div class="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {#each settingsGroups as group}
        <a
          href={`/settings/${group.id}`}
          class="rounded-2xl border border-border bg-card p-5 transition hover:border-primary/40 hover:bg-accent/50"
          ><p class="text-sm font-semibold">{group.label}</p>
          <p class="mt-1 text-xs text-muted-foreground">/settings/{group.id}</p></a
        >
      {/each}
    </div>
    <Card class="p-5"
      ><p class="text-sm font-medium">
        Раздел «{settingsGroups.find((group) => group.id === route.params?.group)?.label ??
          'Общие'}»
      </p>
      <p class="mt-2 text-sm leading-6 text-muted-foreground">
        Маршрут и оболочка готовы. Перенос чтения/записи настроек и legacy-поведения относится к
        следующим вертикальным срезам.
      </p></Card
    >
  </div>
{:else if route.kind === 'category-builder'}
  <div class="space-y-5">
    <Badge variant="muted">ROUTE SCAFFOLD</Badge>
    <h1 class="text-3xl font-semibold tracking-tight">Редактор категорий</h1>
    <Card class="p-6"
      ><p class="text-sm leading-6 text-muted-foreground">
        Legacy URL сохранён. Редактирование наборов, правил, регулярных выражений и импорт категорий
        ещё не перенесены.
      </p></Card
    >
  </div>
{:else if route.kind === 'not-found'}
  <div class="mx-auto max-w-xl py-16 text-center">
    <div class="mx-auto flex size-14 items-center justify-center rounded-2xl bg-muted">
      <FileSearch size={23} class="text-muted-foreground" />
    </div>
    <h1 class="mt-5 text-2xl font-semibold">{route.title}</h1>
    <p class="mt-2 text-sm text-muted-foreground">{route.description}</p>
    <a href="/home" class="mt-6 inline-flex text-sm font-semibold text-primary hover:underline"
      >Вернуться к обзору</a
    >
  </div>
{:else}
  <div class="space-y-6">
    <div class="flex flex-wrap items-center gap-2">
      <Badge variant="muted">ROUTE SCAFFOLD</Badge><Badge variant="outline">M6.1</Badge>
    </div>
    <div>
      <h1 class="text-3xl font-semibold tracking-tight">{route.title}</h1>
      <p class="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">{route.description}</p>
    </div>
    <Card class="max-w-3xl p-6 sm:p-8">
      <div class="flex size-11 items-center justify-center rounded-xl bg-primary/10 text-primary">
        <Timer size={20} />
      </div>
      <h2 class="mt-5 text-lg font-semibold">Маршрут доступен</h2>
      <p class="mt-2 text-sm leading-6 text-muted-foreground">
        URL и навигация сохранены. Функциональный перенос этого экрана, его запросов и визуализаций
        ещё не выполнен. Полный parity с legacy UI не заявляется.
      </p>
      <a
        href="/home"
        class="mt-5 inline-flex items-center gap-2 text-sm font-semibold text-primary hover:underline"
        >К обзору <ArrowRight size={15} /></a
      >
    </Card>
  </div>
{/if}
