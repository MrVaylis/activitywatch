<script lang="ts">
  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import { onDestroy } from 'svelte';
  import { activityApi as api, activityDate, nativeMode } from '#lib/api/index.ts';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import type { EventRange } from '#lib/api/types.ts';
  import { loadDataset, type Dataset } from '#lib/activity/dataset.ts';
  import { downloadFixture } from '#lib/activity/download.ts';
  import {
    aggregateRows,
    bucketExport,
    categoryName,
    csv,
    customRange,
    eventCsv,
    eventRows,
    formatDuration,
    formatTimestamp,
    periodRange,
    selectRows,
    shiftPeriod,
  } from '#lib/activity/model.ts';
  import Button from '#lib/components/ui/button.svelte';
  import Card from '#lib/components/ui/card.svelte';
  import Badge from '#lib/components/ui/badge.svelte';
  import EventTable from '#lib/components/event-table.svelte';
  import GroupSummary from '#lib/components/group-summary.svelte';

  type Kind = 'activity' | 'timeline' | 'search' | 'report' | 'work-report' | 'bucket';
  let {
    kind,
    title,
    params = {},
  }: { kind: Kind; title: string; params?: Record<string, string> } = $props();
  const request = new RequestState<Dataset>();
  let refresh = $state(0);
  let localHost = $state('@all');
  let client = $state('');
  let category = $state('');
  let search = $state('');
  let regex = $state(false);
  let minDuration = $state(0);
  let excludeAfk = $state(false);
  let fromDraft = $state(activityDate);
  let toDraft = $state(activityDate);
  let controlError = $state('');
  let exportError = $state('');
  let exporting = $state(false);
  let exportController: AbortController | null = null;

  const periodOptions = [
    ['day', 'День'],
    ['week', 'Неделя'],
    ['month', 'Месяц'],
    ['year', 'Год'],
    ['alltime', 'Всё время'],
    ['custom', 'Свой диапазон'],
  ];
  let period = $derived(
    page.url.searchParams.has('from') || page.url.searchParams.has('to')
      ? 'custom'
      : kind === 'activity'
        ? (params.periodLength ?? 'day')
        : (page.url.searchParams.get('period') ?? (kind === 'bucket' ? 'alltime' : 'day')),
  );
  let date = $derived(
    kind === 'activity'
      ? (params.date ?? activityDate)
      : (page.url.searchParams.get('date') ?? activityDate),
  );
  let host = $derived(kind === 'activity' ? (params.host ?? '@all') : localHost);
  let windowOnly = $derived(kind === 'activity' || kind === 'report' || kind === 'work-report');
  let rangeState = $derived.by((): { range?: EventRange; error?: string } => {
    try {
      return {
        range:
          period === 'custom'
            ? customRange(
                page.url.searchParams.get('from') ?? '',
                page.url.searchParams.get('to') ?? '',
              )
            : periodRange(period, date),
      };
    } catch (error) {
      return { error: error instanceof Error ? error.message : 'Некорректный диапазон' };
    }
  });

  $effect(() => {
    fromDraft = page.url.searchParams.get('from') ?? date;
    toDraft = page.url.searchParams.get('to') ?? date;
    controlError = '';
  });

  $effect(() => {
    const range = rangeState.range;
    const bucketId = kind === 'bucket' ? params.id : undefined;
    void refresh;
    if (!range) {
      request.reset();
      return;
    }
    void request.load((signal) => loadDataset(api, range, signal, bucketId));
    return () => request.cancel();
  });

  onDestroy(() => exportController?.abort());

  let buckets = $derived(Object.values(request.data?.buckets ?? {}));
  let hosts = $derived([...new Set(buckets.map((bucket) => bucket.hostname))].sort());
  let clients = $derived([...new Set(buckets.map((bucket) => bucket.client))].sort());
  let rawRows = $derived(
    request.status === 'success' && request.data && rangeState.range
      ? eventRows(request.data.buckets, request.data.events, rangeState.range)
      : [],
  );
  let categories = $derived(
    [
      ...new Set(
        rawRows
          .filter(
            (row) =>
              (!windowOnly || row.bucket.type === 'currentwindow') &&
              (host === '@all' || row.bucket.hostname === host),
          )
          .map(categoryName),
      ),
    ].sort(),
  );
  let selection = $derived.by(() => {
    try {
      return {
        rows: selectRows(rawRows, {
          host: host === '@all' ? undefined : host,
          client: client || undefined,
          category: category || undefined,
          search,
          regex,
          minDuration,
          excludeAfk,
          windowsOnly: windowOnly,
        }),
        error: '',
      };
    } catch (error) {
      return {
        rows: [],
        error: error instanceof Error ? error.message : 'Некорректное регулярное выражение',
      };
    }
  });
  let rows = $derived(selection.rows);
  let total = $derived(rows.reduce((sum, row) => sum + row.duration, 0));
  let categoryGroups = $derived(aggregateRows(rows, categoryName));
  let appGroups = $derived(
    aggregateRows(rows, (row) =>
      String(row.event.data.app ?? row.event.data.url ?? row.event.data.status ?? row.bucket.type),
    ),
  );
  let titleGroups = $derived(
    aggregateRows(rows, (row) => String(row.event.data.title ?? 'Без заголовка')),
  );
  let unknownHost = $derived(
    request.status === 'success' && host !== '@all' && !hosts.includes(host),
  );
  let selectedBucket = $derived(kind === 'bucket' ? buckets[0] : undefined);
  let usable = $derived(
    request.status === 'success' && !rangeState.error && !selection.error && !unknownHost,
  );
  let report = $derived(kind === 'report' || kind === 'work-report');

  function navigate(
    nextPeriod: string,
    nextDate = date,
    nextHost = host,
    custom?: [string, string],
  ): void {
    const path =
      kind === 'activity'
        ? `/activity/${encodeURIComponent(nextHost)}/${encodeURIComponent(nextPeriod === 'custom' ? 'day' : nextPeriod)}/${encodeURIComponent(nextDate)}/view/${encodeURIComponent(params.viewId ?? 'summary')}`
        : page.url.pathname;
    const url = new URL(path, page.url.origin);
    if (custom) {
      url.searchParams.set('from', custom[0]);
      url.searchParams.set('to', custom[1]);
    } else if (kind !== 'activity') {
      url.searchParams.set('period', nextPeriod);
      url.searchParams.set('date', nextDate);
    }
    void goto(url.pathname + url.search);
  }

  function applyCustom(): void {
    try {
      customRange(fromDraft, toDraft);
      controlError = '';
      navigate('custom', fromDraft, host, [fromDraft, toDraft]);
    } catch (error) {
      controlError = error instanceof Error ? error.message : 'Некорректный диапазон';
    }
  }

  function changePeriod(value: string): void {
    if (value === 'custom') navigate('custom', date, host, [date, date]);
    else navigate(value);
  }

  function changeHost(value: string): void {
    if (kind !== 'activity') localHost = value;
    else
      navigate(
        period,
        date,
        value,
        period === 'custom'
          ? [page.url.searchParams.get('from') ?? date, page.url.searchParams.get('to') ?? date]
          : undefined,
      );
  }

  function reload(): void {
    api.invalidateData();
    refresh++;
  }

  function exportRows(format: 'csv' | 'json'): void {
    if (!usable) return;
    if (report) {
      const content =
        format === 'csv'
          ? csv([
              ['category', 'duration_seconds', 'interval_count'],
              ...categoryGroups.map((group) => [group.name, group.duration, group.count]),
            ])
          : JSON.stringify(
              {
                fixture: !nativeMode,
                range: rangeState.range,
                duration: total,
                categories: categoryGroups,
              },
              null,
              2,
            );
      downloadFixture(
        `${nativeMode ? 'activitywatch' : 'fixture'}-report.${format}`,
        content,
        format === 'csv' ? 'text/csv;charset=utf-8' : 'application/json',
      );
    } else {
      const content =
        format === 'csv'
          ? eventCsv(rows)
          : JSON.stringify(
              {
                fixture: !nativeMode,
                intervals: rows.map((row) => ({
                  bucket_id: row.bucket.id,
                  event_id: row.event.id,
                  timestamp: new Date(row.start).toISOString(),
                  duration: row.duration,
                  data: row.event.data,
                })),
              },
              null,
              2,
            );
      downloadFixture(
        `${nativeMode ? 'activitywatch' : 'fixture'}-events.${format}`,
        content,
        format === 'csv' ? 'text/csv;charset=utf-8' : 'application/json',
      );
    }
  }

  async function exportBucket(): Promise<void> {
    if (exporting || !selectedBucket) return;
    const id = selectedBucket.id;
    const controller = new AbortController();
    exportController = controller;
    exporting = true;
    exportError = '';
    try {
      const metadata = selectedBucket;
      const events = await api.getEvents(id, {}, controller.signal, 'bucket-export');
      if (!controller.signal.aborted && params.id === id)
        downloadFixture(
          `${nativeMode ? 'activitywatch' : 'fixture'}-bucket.json`,
          JSON.stringify(bucketExport({ [id]: metadata }, { [id]: events }), null, 2),
          'application/json',
        );
    } catch (error) {
      if (!controller.signal.aborted)
        exportError = error instanceof Error ? error.message : 'Ошибка экспорта';
    } finally {
      exporting = false;
      if (exportController === controller) exportController = null;
    }
  }
</script>

<div class="activity-explorer min-w-0 space-y-4 sm:space-y-6">
  <div class="flex flex-wrap items-center justify-between gap-2 sm:items-end sm:gap-3">
    <div class="min-w-0 flex-1 basis-40">
      <Badge variant="success">{nativeMode ? 'Native API v1' : 'Синтетические данные'}</Badge>
      <h1 class="mt-1.5 break-words text-2xl font-semibold tracking-tight sm:mt-3 sm:text-3xl">{title}</h1>
      <p class="mt-1 text-xs text-muted-foreground sm:mt-2 sm:text-sm">
        Диапазоны UTC · {nativeMode ? 'данные выбранного локального профиля' : 'демонстрационные данные'}
      </p>
    </div>
    <Button variant="outline" class="min-h-10 px-3 sm:px-4" onclick={reload} disabled={exporting}>Обновить</Button>
  </div>

  {#if kind === 'activity' && params.viewId && !['default', 'summary'].includes(params.viewId)}
    <Card class="p-4 text-sm" role="status"
      >Представление «{params.viewId}» пока не поддерживается. Показана сводка.
      <a
        class="text-primary underline"
        href={`/activity/${encodeURIComponent(host)}/day/${activityDate}/view/summary`}
        >Открыть стандартное представление</a
      >.</Card
    >
  {/if}

  <Card class="space-y-3 p-3 sm:space-y-4 sm:p-4">
    <div class="grid grid-cols-2 items-end gap-2 sm:gap-3 xl:grid-cols-4">
      <label class="filter-field filter-date-field"
        >Период<select
          value={period}
          onchange={(e) => changePeriod(e.currentTarget.value)}
          class="filter-control"
          >{#each periodOptions as option}<option value={option[0]}>{option[1]}</option
            >{/each}</select
        ></label
      >
      {#if period !== 'custom' && period !== 'alltime'}
        <label class="filter-field filter-date-field"
          >Дата<input
            type="date"
            value={date}
            onchange={(e) => {
              if (e.currentTarget.value) navigate(period, e.currentTarget.value);
            }}
            class="filter-control"
          /></label
        >
        <div class="col-span-2 grid grid-cols-2 gap-2 xl:col-span-1" role="group" aria-label="Навигация по периоду">
          <Button
            variant="outline"
            class="min-h-10 min-w-0 px-2"
            disabled={!!rangeState.error}
            onclick={() => navigate(period, shiftPeriod(period, date, -1))}>← Назад</Button
          ><Button
            variant="outline"
            class="min-h-10 min-w-0 px-2"
            disabled={!!rangeState.error}
            onclick={() => navigate(period, shiftPeriod(period, date, 1))}>Вперёд →</Button
          >
        </div>
      {/if}
      {#if kind !== 'bucket'}
        <label class={`filter-field ${period === 'custom' || period === 'alltime' ? 'filter-date-field' : 'col-span-2 sm:col-span-1'}`}
          >Устройство<select
            value={host}
            onchange={(e) => changeHost(e.currentTarget.value)}
            class="filter-control"
            ><option value="@all">Все устройства</option
            >{#if host !== '@all' && !hosts.includes(host)}<option value={host}>{host}</option
              >{/if}{#each hosts as item}<option value={item}>{item}</option>{/each}</select
          ></label
        >
      {/if}
    </div>
    {#if period === 'custom'}
      <form
        class="grid grid-cols-2 items-end gap-2 sm:grid-cols-3 sm:gap-3"
        onsubmit={(e) => {
          e.preventDefault();
          applyCustom();
        }}
      >
        <label class="filter-field filter-date-field"
          >С<input
            type="date"
            required
            bind:value={fromDraft}
            class="filter-control"
          /></label
        >
        <label class="filter-field filter-date-field"
          >По включительно<input
            type="date"
            required
            bind:value={toDraft}
            class="filter-control"
          /></label
        >
        <Button type="submit" class="col-span-2 min-h-10 sm:col-span-1">Применить</Button>
      </form>
    {/if}
    {#if rangeState.range?.start && rangeState.range.end}<p class="break-words text-xs text-muted-foreground">
        {formatTimestamp(rangeState.range.start)} — {formatTimestamp(rangeState.range.end)} (правая граница
        исключена)
      </p>{/if}
    {#if controlError || rangeState.error}<p role="alert" class="text-sm text-red-600 dark:text-red-400">
        {controlError || rangeState.error}
      </p>{/if}
    <div class="grid grid-cols-2 items-end gap-2 border-t border-border pt-3 sm:gap-3 xl:grid-cols-4">
      <label class="filter-field col-span-2 sm:col-span-1"
        >Поиск по данным<input
          type="search"
          bind:value={search}
          maxlength="200"
          placeholder="Приложение, заголовок…"
          class="filter-control"
        /></label
      >
      <label class="filter-field"
        >Категория<select
          bind:value={category}
          class="filter-control"
          ><option value="">Все категории</option
          >{#if category && !categories.includes(category)}<option value={category}
              >{category}</option
            >{/if}{#each categories as item}<option value={item}>{item}</option>{/each}</select
        ></label
      >
      {#if !windowOnly && kind !== 'bucket'}<label class="filter-field"
          >Клиент<select
            bind:value={client}
            class="filter-control"
            ><option value="">Все клиенты</option>{#each clients as item}<option value={item}
                >{item}</option
              >{/each}</select
          ></label
        >{/if}
      <label class="filter-field"
        >Мин. длительность, с<input
          type="number"
          min="0"
          bind:value={minDuration}
          class="filter-control"
        /></label
      >
    </div>
    <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
      <label class="flex min-h-10 min-w-0 items-center gap-2"
        ><input class="size-4 shrink-0" type="checkbox" bind:checked={regex} /> Регулярное выражение</label
      >
      {#if kind !== 'bucket'}<label class="flex min-h-10 min-w-0 items-center gap-2"
          ><input class="size-4 shrink-0" type="checkbox" bind:checked={excludeAfk} /> Исключить известные AFK-интервалы</label
        >{/if}
      <Button
        variant="ghost"
        size="sm"
        class="min-h-10 px-2 sm:ml-auto"
        onclick={() => {
          search = '';
          category = '';
          client = '';
          minDuration = 0;
          regex = false;
          excludeAfk = false;
        }}>Сбросить фильтры</Button
      >
    </div>
    {#if selection.error}<p role="alert" class="text-sm text-red-600 dark:text-red-400">
        Ошибка фильтра: {selection.error}
      </p>{/if}
  </Card>

  {#if rangeState.error}
    <Card class="p-5 text-sm"
      >Исправьте период или <a
        class="text-primary underline"
        href={kind === 'activity'
          ? `/activity/${encodeURIComponent(host)}/day/${activityDate}/view/summary`
          : page.url.pathname}>сбросьте диапазон</a
      >.</Card
    >
  {:else if request.status === 'loading' || request.status === 'idle'}
    <Card class="p-6 text-sm" role="status">Загрузка событий…</Card>
  {:else if request.status === 'error'}
    <Card class="space-y-3 p-5"
      ><p role="alert" class="text-sm text-red-600 dark:text-red-400">{request.error}</p>
      <div class="flex flex-wrap gap-3">
        <Button variant="outline" onclick={reload}>Повторить</Button><a
          class="self-center text-sm text-primary underline"
          href="/buckets">К источникам</a
        >
      </div></Card
    >
  {:else if unknownHost}
    <Card class="p-5 text-sm" role="alert"
      >Устройство {host} не найдено. Выберите существующее устройство или все устройства.</Card
    >
  {:else if !selection.error}
    {#if selectedBucket}
      <Card class="space-y-3 p-5"
        ><h2 class="font-semibold">{selectedBucket.name}</h2>
        <dl class="grid gap-3 text-sm sm:grid-cols-2">
          <div>
            <dt class="text-muted-foreground">ID / тип</dt>
            <dd class="break-all">{selectedBucket.id} / {selectedBucket.type}</dd>
          </div>
          <div>
            <dt class="text-muted-foreground">Устройство / клиент</dt>
            <dd>{selectedBucket.hostname} / {selectedBucket.client}</dd>
          </div>
          <div>
            <dt class="text-muted-foreground">Создан</dt>
            <dd>{selectedBucket.created ? formatTimestamp(selectedBucket.created) : '—'}</dd>
          </div>
          <div>
            <dt class="text-muted-foreground">Обновлён / всего событий</dt>
            <dd>
              {selectedBucket.last_updated
                ? formatTimestamp(selectedBucket.last_updated)
                : 'Нет обновлений'} / {selectedBucket.data.event_count ?? '—'}
            </dd>
          </div>
        </dl>
        <details>
          <summary class="cursor-pointer text-sm">Метаданные JSON</summary>
          <pre class="mt-2 overflow-auto rounded-lg bg-muted p-3 text-xs whitespace-pre-wrap [overflow-wrap:anywhere]">{JSON.stringify(
              selectedBucket.data,
              null,
              2,
            )}</pre>
        </details>
        <Button variant="outline" disabled={exporting} onclick={exportBucket}
          >{exporting ? 'Экспорт…' : 'JSON всего источника'}</Button
        >{#if exportError}<p role="alert" class="text-sm text-red-600 dark:text-red-400">{exportError}</p>{/if}</Card
      >
    {/if}
    {#if windowOnly && !buckets.some((bucket) => bucket.type === 'currentwindow' && (host === '@all' || bucket.hostname === host))}
      <Card class="p-4 text-sm" role="status"
        >Для этого устройства нет window watcher. <a href="/buckets" class="text-primary underline"
          >Проверить источники</a
        >.</Card
      >
    {/if}
    {#if excludeAfk && !buckets.some((bucket) => bucket.type === 'afkstatus' && (host === '@all' || bucket.hostname === host))}<Card
        class="p-4 text-sm"
        role="status">AFK watcher отсутствует: длительности не скорректированы.</Card
      >{/if}
    <Card class="p-3 sm:p-5">
      <dl class="grid grid-cols-2 gap-x-3 gap-y-2 sm:grid-cols-3 sm:gap-4">
        <div class="col-span-2 min-w-0 border-b border-border pb-2 sm:col-span-1 sm:border-b-0 sm:pb-0">
          <dt class="text-xs text-muted-foreground">Сумма интервалов</dt>
          <dd class="mt-1 break-words text-xl font-semibold tabular-nums sm:text-2xl">{formatDuration(total)}</dd>
        </div>
        <div class="min-w-0">
          <dt class="text-xs text-muted-foreground">Интервалы после фильтра</dt>
          <dd class="mt-1 text-xl font-semibold tabular-nums sm:text-2xl">{rows.length}</dd>
        </div>
        <div class="min-w-0">
          <dt class="text-xs text-muted-foreground">Категории в выборке</dt>
          <dd class="mt-1 text-xl font-semibold tabular-nums sm:text-2xl">{categoryGroups.length}</dd>
        </div>
      </dl>
    </Card>
    <p class="text-xs text-muted-foreground">
      {windowOnly ? 'Сводка использует window events.' : 'Лента включает выбранные источники.'} Пересечения
      источников суммируются; объединение параллельных интервалов разных устройств пока не поддерживается.
    </p>
    {#if windowOnly}<div class="activity-groups grid min-w-0 gap-3 lg:grid-cols-3 lg:gap-4">
        <GroupSummary
          title="Категории"
          groups={categoryGroups}
          onSelect={(name) => (category = name)}
        /><GroupSummary title="Приложения" groups={appGroups} /><GroupSummary
          title="Заголовки"
          groups={titleGroups}
        />
      </div>{/if}
    <div class="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
      <Button variant="outline" class="min-h-10 min-w-0 px-2 sm:px-4" onclick={() => exportRows('csv')} disabled={exporting}
        >CSV выборки</Button
      ><Button variant="outline" class="min-h-10 min-w-0 px-2 sm:px-4" onclick={() => exportRows('json')} disabled={exporting}
        >JSON выборки</Button
      >
    </div>
    <div class="activity-feed min-w-0">
      <EventTable {rows} />
    </div>
  {/if}
</div>

<style>
  .activity-explorer {
    container-type: inline-size;
  }

  .filter-field {
    display: grid;
    min-width: 0;
    gap: 0.25rem;
    font-size: 0.75rem;
    line-height: 1.25;
    font-weight: 500;
  }

  .filter-date-field {
    grid-column: span 2 / span 2;
  }

  @container (min-width: 20rem) {
    .filter-date-field {
      grid-column: span 1 / span 1;
    }
  }

  .filter-control {
    min-width: 0;
    width: 100%;
    min-height: 2.5rem;
    border: 1px solid var(--input);
    border-radius: var(--radius);
    background: var(--background);
    padding: 0.375rem 0.5rem;
    font-size: 0.875rem;
    line-height: 1.25rem;
  }

  .filter-control:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 2px;
  }

  @media (max-width: 639px) {
    .activity-groups :global(section) {
      padding: 0.75rem;
    }

    .activity-feed :global(th),
    .activity-feed :global(td) {
      padding: 0.5rem;
    }

    .activity-feed :global(section + section) {
      margin-top: 0.75rem;
    }
  }
</style>
