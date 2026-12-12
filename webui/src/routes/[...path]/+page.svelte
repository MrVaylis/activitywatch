<script lang="ts">
  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import {
    Activity,
    ArrowRight,
    CalendarDays,
    Clock3,
    Database,
    FileSearch,
    Sparkles,
    Timer,
  } from '@lucide/svelte';
  import Badge from '#lib/components/ui/badge.svelte';
  import Button from '#lib/components/ui/button.svelte';
  import Card from '#lib/components/ui/card.svelte';
  import ActivityExplorer from '#lib/components/activity-explorer.svelte';
  import BucketsPanel from '#lib/components/buckets-panel.svelte';
  import TrendsPanel from '#lib/components/trends-panel.svelte';
  import AppearanceSettings from '#lib/components/appearance-settings.svelte';
  import NotificationSettings from '#lib/components/notification-settings.svelte';
  import QueryExplorer from '#lib/components/query-explorer.svelte';
  import M6DatasetPanel from '#lib/components/m6-dataset-panel.svelte';
  import M6ResourceEditor from '#lib/components/m6-resource-editor.svelte';
  import M6Stopwatch from '#lib/components/m6-stopwatch.svelte';
  import M6DevPanel from '#lib/components/m6-dev-panel.svelte';
  import { isGoals, type AlertGoal } from '#lib/activity/m6-model.ts';
  import { activityApi as api, activityDate, activityPath, nativeMode } from '#lib/api/index.ts';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import type { ActivityEvent, BucketMetadata, ServerInfo } from '#lib/api/types.ts';
  import { eventRows, formatDuration, periodRange } from '#lib/activity/model.ts';
  import { loadDataset } from '#lib/activity/dataset.ts';
  import { settingsGroups } from '#lib/navigation.ts';
  import { resolveLegacyRoute } from '#lib/navigation/legacy-routes.ts';

  const infoState = new RequestState<ServerInfo>();
  const bucketsState = new RequestState<Record<string, BucketMetadata>>();
  const eventsState = new RequestState<ActivityEvent[]>();

  let route = $derived(resolveLegacyRoute(page.url.pathname));
  let alertGoals = $state.raw<AlertGoal[]>([]);
  let alertGoalsProfile = $state<string | undefined>(undefined);
  let bucketList = $derived(Object.values(bucketsState.data ?? {}));
  let totalSeconds = $derived(
    (eventsState.data ?? []).reduce((total, event) => total + event.duration, 0),
  );
  let homePending = $derived(
    [infoState.status, bucketsState.status, eventsState.status].some(
      (status) => status === 'idle' || status === 'loading',
    ),
  );
  let homeFailed = $derived(
    [infoState.status, bucketsState.status, eventsState.status].some((status) => status === 'error'),
  );

  function loadHome(retryFailedOnly = false): void {
    if (!retryFailedOnly || infoState.status === 'error') {
      void infoState.load((signal) => api.getInfo(signal));
    }
    if (!retryFailedOnly || bucketsState.status === 'error') {
      void bucketsState.load((signal) => api.getBuckets(signal));
    }
    if (!retryFailedOnly || eventsState.status === 'error') {
      void eventsState.load(async (signal) => {
        if (!nativeMode) return api.getEvents('fixture-window', {}, signal);
        const range = periodRange('day', activityDate);
        const dataset = await loadDataset(api, range, signal);
        return eventRows(dataset.buckets, dataset.events, range)
          .sort((a, b) => b.start - a.start)
          .map(({ event, duration, start }) => ({ ...event, timestamp: new Date(start).toISOString(), duration }));
      });
    }
  }

  $effect(() => {
    if (route.redirectTo) {
      void goto(route.redirectTo + page.url.search, { replaceState: true });
      return;
    }
    if (route.kind !== 'home') return;
    loadHome();
    return () => {
      infoState.reset();
      bucketsState.reset();
      eventsState.reset();
    };
  });

  function eventValue(event: ActivityEvent, key: string): string {
    return String(event.data[key] ?? '—');
  }
</script>

{#if route.kind === 'home'}
  <div class="space-y-5 sm:space-y-7">
    <section
      class="relative overflow-hidden rounded-2xl border border-border bg-card px-4 py-5 shadow-sm sm:rounded-3xl sm:px-8 sm:py-9"
    >
      <div
        class="pointer-events-none absolute -right-12 -top-24 size-72 rounded-full bg-primary/10 blur-3xl"
      ></div>
      <div class="relative flex flex-col justify-between gap-4 md:flex-row md:items-end">
        <div class="max-w-2xl">
          <div class="flex flex-wrap items-center gap-2">
            <Badge variant="success">{nativeMode && !infoState.data?.testing ? 'Локальный профиль' : 'Синтетический профиль'}</Badge>
            <span class="text-[11px] text-muted-foreground">{activityDate} · UTC</span>
          </div>
          <h1 class="mt-4 text-2xl font-semibold leading-tight tracking-tight sm:text-[38px]">
            Ваша активность, в фокусе
          </h1>
          <p class="mt-2 max-w-xl text-sm leading-6 text-muted-foreground">
            Локальный обзор событий и времени в приложениях {nativeMode ? 'за выбранный день' : 'на демонстрационных данных'}.
          </p>
        </div>
        <a
          href={activityPath}
          class="inline-flex h-10 items-center justify-center gap-2 rounded-lg bg-primary px-4 text-sm font-semibold text-primary-foreground shadow-sm motion-safe:transition-colors motion-safe:duration-100 hover:bg-primary/90"
        >
          Открыть активность <ArrowRight size={16} />
        </a>
      </div>
    </section>

    {#if homePending}
      <Card class="p-4 text-sm text-muted-foreground" role="status">Загрузка данных…</Card>
    {/if}
    {#if homeFailed}
      <Card class="space-y-3 border-red-500/30 p-4 text-sm">
        <div class="space-y-1 text-red-600 dark:text-red-400" role="alert">
          {#if infoState.status === 'error'}
            <p>Ошибка загрузки профиля. {infoState.error}</p>
          {/if}
          {#if bucketsState.status === 'error'}<p>Не удалось загрузить источники данных.</p>{/if}
          {#if eventsState.status === 'error'}<p>Не удалось загрузить события.</p>{/if}
        </div>
        <Button variant="outline" onclick={() => loadHome(true)}>Повторить загрузку</Button>
      </Card>
    {/if}

    <div class="grid grid-cols-2 gap-3 xl:grid-cols-4 xl:gap-4">
      <Card class="p-3 sm:p-5">
        <div class="flex items-center justify-between text-muted-foreground">
          <span class="text-xs font-medium">Источники данных</span><Database size={17} class="shrink-0" />
        </div>
        <p class="mt-3 text-2xl font-semibold tracking-tight sm:text-3xl">
          {bucketsState.status === 'success' ? bucketList.length : '—'}
        </p>
        <p class="mt-1 text-[11px] text-muted-foreground">{nativeMode ? 'В выбранном профиле' : 'Тестовые источники'}</p>
      </Card>
      <Card class="p-3 sm:p-5">
        <div class="flex items-center justify-between text-muted-foreground">
          <span class="text-xs font-medium">Время</span><Clock3 size={17} class="shrink-0" />
        </div>
        <p class="mt-3 text-xl font-semibold tracking-tight sm:text-3xl">
          {eventsState.status === 'success' ? formatDuration(totalSeconds) : '—'}
        </p>
        <p class="mt-1 text-[11px] text-muted-foreground">Сумма интервалов</p>
      </Card>
      <Card class="p-3 sm:p-5">
        <div class="flex items-center justify-between text-muted-foreground">
          <span class="text-xs font-medium">События</span><Activity size={17} class="shrink-0" />
        </div>
        <p class="mt-3 text-2xl font-semibold tracking-tight sm:text-3xl">
          {eventsState.status === 'success' ? (eventsState.data?.length ?? 0) : '—'}
        </p>
        <p class="mt-1 text-[11px] text-muted-foreground">В выборке</p>
      </Card>
      <Card class="p-3 sm:p-5">
        <div class="flex items-center justify-between text-muted-foreground">
          <span class="text-xs font-medium">Профиль</span><Sparkles size={17} class="shrink-0" />
        </div>
        <p class="mt-3 text-base font-semibold tracking-tight sm:text-xl">
          {infoState.status === 'success' ? (infoState.data?.version ?? 'fixture') : '—'}
        </p>
        <p class="mt-1 text-[11px] text-muted-foreground">Изолированный режим</p>
      </Card>
    </div>

    <div class="grid gap-5 xl:grid-cols-[1.4fr_1fr]">
      <Card class="p-5 sm:p-6">
        <div class="flex items-center justify-between gap-3">
          <div>
            <h2 class="text-base font-semibold">Последние события</h2>
            <p class="mt-1 text-xs text-muted-foreground">
              События по UTC
            </p>
          </div>
          <a href="/timeline" class="text-xs font-semibold text-primary hover:underline"
            >Вся лента</a
          >
        </div>
        <div class="mt-5 space-y-4">
          {#if eventsState.status === 'success'}
            {#each (eventsState.data ?? []).slice(0, 4) as event (event.id)}
              <div class="flex items-start gap-3">
                <span class="mt-1.5 size-2 shrink-0 rounded-full bg-primary/70"></span>
                <div class="min-w-0 flex-1">
                  <div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                    <p class="min-w-0 text-sm font-medium">{eventValue(event, 'app')}</p>
                    <span class="shrink-0 text-[11px] tabular-nums text-muted-foreground"
                      >{formatDuration(event.duration)}</span
                    >
                  </div>
                  <p class="mt-0.5 text-xs text-muted-foreground">
                    {eventValue(event, 'title')}
                  </p>
                </div>
              </div>
            {:else}
              <p class="text-sm text-muted-foreground" role="status">В выборке нет событий.</p>
            {/each}
          {:else if eventsState.status === 'error'}
            <p class="text-sm text-muted-foreground">Не удалось загрузить события.</p>
          {:else}
            <p class="text-sm text-muted-foreground">Загрузка событий…</p>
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
            class="flex items-center justify-between rounded-xl border border-border px-3 py-3 text-sm motion-safe:transition-colors motion-safe:duration-100 hover:bg-accent"
            ><span>Источники данных</span><ArrowRight size={15} class="text-muted-foreground" /></a
          >
          <a
            href="/trends"
            class="flex items-center justify-between rounded-xl border border-border px-3 py-3 text-sm motion-safe:transition-colors motion-safe:duration-100 hover:bg-accent"
            ><span>Тренды</span><ArrowRight size={15} class="text-muted-foreground" /></a
          >
          <a
            href="/settings/appearance"
            class="flex items-center justify-between rounded-xl border border-border px-3 py-3 text-sm motion-safe:transition-colors motion-safe:duration-100 hover:bg-accent"
            ><span>Внешний вид</span><ArrowRight size={15} class="text-muted-foreground" /></a
          >
        </div>
      </Card>
    </div>
  </div>
{:else if route.kind === 'activity' || route.kind === 'timeline' || route.kind === 'bucket' || route.kind === 'search' || route.kind === 'report' || route.kind === 'work-report'}
  {#key route.kind === 'bucket' ? (route.params?.id ?? route.kind) : route.kind}
    <ActivityExplorer kind={route.kind} title={route.title} params={route.params} />
  {/key}
{:else if route.kind === 'trends'}
  <TrendsPanel requestedHost={route.params?.host} />
{:else if route.kind === 'buckets'}
  <BucketsPanel />
{:else if route.kind === 'query'}
  <QueryExplorer />
{:else if route.kind === 'alerts'}
  <div class="space-y-5">
    <M6ResourceEditor resource="alerts" onDraft={(value, profileId) => { alertGoals = isGoals(value) ? value : []; alertGoalsProfile = profileId; }} />
    <M6DatasetPanel kind="alerts" title={route.title} goals={alertGoals} goalsProfile={alertGoalsProfile} />
  </div>
{:else if route.kind === 'timespiral' || route.kind === 'billing' || route.kind === 'analysis' || route.kind === 'graph'}
  {#key route.kind}<M6DatasetPanel kind={route.kind} title={route.title} />{/key}
{:else if route.kind === 'stopwatch'}
  <M6Stopwatch />
{:else if route.kind === 'dev'}
  <M6DevPanel />
{:else if route.kind === 'settings'}
  <div class="space-y-6">
    <div>
      <h1 class="mt-3 text-3xl font-semibold tracking-tight">Настройки</h1>
      <p class="mt-2 text-sm text-muted-foreground">
        Параметры локального интерфейса. Остальные настройки профиля переносятся поэтапно.
      </p>
    </div>
    <div class="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {#each settingsGroups as group}
        <a
          href={`/settings/${group.id}`}
          aria-current={route.params?.group === group.id ? 'page' : undefined}
          class="rounded-xl border border-border bg-card p-4 motion-safe:transition-colors motion-safe:duration-100 hover:border-primary/40 hover:bg-accent/50 aria-[current=page]:border-primary aria-[current=page]:bg-primary/5"
          ><p class="text-sm font-semibold">{group.label}</p>
          <p class="mt-1 text-xs text-muted-foreground">{group.id === 'appearance' ? 'Цветовая тема' : group.id === 'notifications' ? 'Разрешение локальных уведомлений' : 'Локальные параметры и доступность API'}</p></a
        >
      {/each}
    </div>
    {#if route.params?.group === 'appearance'}
      <AppearanceSettings />
    {:else if route.params?.group === 'notifications'}
      <NotificationSettings />
    {:else if route.params?.group === 'categorization'}
      <M6ResourceEditor resource="categories" />
    {:else if route.params?.group === 'privacy'}
      <M6ResourceEditor resource="privacy" />
    {:else if route.params?.group === 'developer'}
      <M6DevPanel />
    {:else}
      <M6DevPanel />
      <M6ResourceEditor resource="preferences" />
      <M6ResourceEditor resource="views" />
    {/if}
  </div>
{:else if route.kind === 'category-builder'}
  <div class="space-y-5">
    <h1 class="text-3xl font-semibold tracking-tight">Редактор категорий</h1>
    <M6ResourceEditor resource="categories" />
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
