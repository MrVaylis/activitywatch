<script lang="ts">
  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import { onDestroy } from 'svelte';
  import { api } from '$lib/api';
  import { RequestState } from '$lib/api/request-state.svelte';
  import type { EventRange } from '$lib/api/types';
  import { loadDataset, type Dataset } from '$lib/activity/dataset';
  import { downloadFixture } from '$lib/activity/download';
  import {
    aggregateRows,
    bucketExport,
    categoryName,
    csv,
    customRange,
    eventCsv,
    eventRows,
    fixtureDate,
    formatDuration,
    formatTimestamp,
    periodRange,
    selectRows,
    shiftPeriod,
  } from '$lib/activity/model';
  import Button from '$lib/components/ui/button.svelte';
  import Card from '$lib/components/ui/card.svelte';
  import Badge from '$lib/components/ui/badge.svelte';
  import EventTable from '$lib/components/event-table.svelte';
  import GroupSummary from '$lib/components/group-summary.svelte';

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
  let fromDraft = $state(fixtureDate);
  let toDraft = $state(fixtureDate);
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
      ? (params.date ?? fixtureDate)
      : (page.url.searchParams.get('date') ?? fixtureDate),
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
      request.cancel();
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
                fixture: true,
                range: rangeState.range,
                duration: total,
                categories: categoryGroups,
              },
              null,
              2,
            );
      downloadFixture(
        `fixture-report.${format}`,
        content,
        format === 'csv' ? 'text/csv;charset=utf-8' : 'application/json',
      );
    } else {
      const content =
        format === 'csv'
          ? eventCsv(rows)
          : JSON.stringify(
              {
                fixture: true,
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
        `fixture-events.${format}`,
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
      const events = await api.getEvents(id, {}, controller.signal, 'fixture-export');
      if (!controller.signal.aborted && params.id === id)
        downloadFixture(
          'fixture-bucket.json',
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

<div class="space-y-6">
  <div class="flex flex-wrap items-end justify-between gap-3">
    <div>
      <Badge variant="success">Синтетические данные</Badge>
      <h1 class="mt-3 text-3xl font-semibold tracking-tight">{title}</h1>
      <p class="mt-2 text-sm text-muted-foreground">
        Диапазоны UTC · только события из локального fixture transport
      </p>
    </div>
    <Button variant="outline" onclick={reload} disabled={exporting}>Обновить</Button>
  </div>

  {#if kind === 'activity' && params.viewId && !['default', 'summary'].includes(params.viewId)}
    <Card class="p-4 text-sm" role="status"
      >Представление «{params.viewId}» не существует в fixture. Показана сводка.
      <a
        class="text-primary underline"
        href={`/activity/${encodeURIComponent(host)}/day/${fixtureDate}/view/summary`}
        >Открыть стандартное представление</a
      >.</Card
    >
  {/if}

  <Card class="space-y-4 p-4">
    <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <label class="grid gap-1 text-xs font-medium"
        >Период<select
          value={period}
          onchange={(e) => changePeriod(e.currentTarget.value)}
          class="rounded-lg border border-input bg-background p-2 text-sm"
          >{#each periodOptions as option}<option value={option[0]}>{option[1]}</option
            >{/each}</select
        ></label
      >
      {#if period !== 'custom' && period !== 'alltime'}
        <label class="grid gap-1 text-xs font-medium"
          >Дата<input
            type="date"
            value={date}
            onchange={(e) => {
              if (e.currentTarget.value) navigate(period, e.currentTarget.value);
            }}
            class="rounded-lg border border-input bg-background p-2 text-sm"
          /></label
        >
        <div class="flex flex-wrap items-end gap-2">
          <Button
            variant="outline"
            disabled={!!rangeState.error}
            onclick={() => navigate(period, shiftPeriod(period, date, -1))}>← Назад</Button
          ><Button
            variant="outline"
            disabled={!!rangeState.error}
            onclick={() => navigate(period, shiftPeriod(period, date, 1))}>Вперёд →</Button
          >
        </div>
      {/if}
      {#if kind !== 'bucket'}
        <label class="grid gap-1 text-xs font-medium"
          >Устройство<select
            value={host}
            onchange={(e) => changeHost(e.currentTarget.value)}
            class="rounded-lg border border-input bg-background p-2 text-sm"
            ><option value="@all">Все устройства</option
            >{#if host !== '@all' && !hosts.includes(host)}<option value={host}>{host}</option
              >{/if}{#each hosts as item}<option value={item}>{item}</option>{/each}</select
          ></label
        >
      {/if}
    </div>
    {#if period === 'custom'}
      <form
        class="flex flex-wrap items-end gap-3"
        onsubmit={(e) => {
          e.preventDefault();
          applyCustom();
        }}
      >
        <label class="grid gap-1 text-xs font-medium"
          >С<input
            type="date"
            required
            bind:value={fromDraft}
            class="rounded-lg border border-input bg-background p-2 text-sm"
          /></label
        >
        <label class="grid gap-1 text-xs font-medium"
          >По включительно<input
            type="date"
            required
            bind:value={toDraft}
            class="rounded-lg border border-input bg-background p-2 text-sm"
          /></label
        >
        <Button type="submit">Применить</Button>
      </form>
    {/if}
    {#if rangeState.range?.start && rangeState.range.end}<p class="text-xs text-muted-foreground">
        {formatTimestamp(rangeState.range.start)} — {formatTimestamp(rangeState.range.end)} (правая граница
        исключена)
      </p>{/if}
    {#if controlError || rangeState.error}<p role="alert" class="text-sm text-red-600 dark:text-red-400">
        {controlError || rangeState.error}
      </p>{/if}
    <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <label class="grid gap-1 text-xs font-medium"
        >Поиск по данным<input
          type="search"
          bind:value={search}
          maxlength="200"
          placeholder="Приложение, заголовок…"
          class="rounded-lg border border-input bg-background p-2 text-sm"
        /></label
      >
      <label class="grid gap-1 text-xs font-medium"
        >Категория<select
          bind:value={category}
          class="rounded-lg border border-input bg-background p-2 text-sm"
          ><option value="">Все категории</option
          >{#if category && !categories.includes(category)}<option value={category}
              >{category}</option
            >{/if}{#each categories as item}<option value={item}>{item}</option>{/each}</select
        ></label
      >
      {#if !windowOnly && kind !== 'bucket'}<label class="grid gap-1 text-xs font-medium"
          >Клиент<select
            bind:value={client}
            class="rounded-lg border border-input bg-background p-2 text-sm"
            ><option value="">Все клиенты</option>{#each clients as item}<option value={item}
                >{item}</option
              >{/each}</select
          ></label
        >{/if}
      <label class="grid gap-1 text-xs font-medium"
        >Мин. длительность, с<input
          type="number"
          min="0"
          bind:value={minDuration}
          class="rounded-lg border border-input bg-background p-2 text-sm"
        /></label
      >
    </div>
    <div class="flex flex-wrap items-center gap-4 text-sm">
      <label class="flex items-center gap-2"
        ><input type="checkbox" bind:checked={regex} /> Регулярное выражение</label
      >
      {#if kind !== 'bucket'}<label class="flex items-center gap-2"
          ><input type="checkbox" bind:checked={excludeAfk} /> Исключить известные AFK-интервалы</label
        >{/if}
      <Button
        variant="ghost"
        size="sm"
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
          ? `/activity/${encodeURIComponent(host)}/day/${fixtureDate}/view/summary`
          : page.url.pathname}>сбросьте диапазон</a
      >.</Card
    >
  {:else if request.status === 'loading' || request.status === 'idle'}
    <Card class="p-6 text-sm" role="status">Загрузка синтетических событий…</Card>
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
            <dd>{formatTimestamp(selectedBucket.created)}</dd>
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
    <div class="grid gap-3 sm:grid-cols-3">
      <Card class="p-5"
        ><p class="text-xs text-muted-foreground">Сумма интервалов</p>
        <p class="mt-2 text-2xl font-semibold">{formatDuration(total)}</p></Card
      >
      <Card class="p-5"
        ><p class="text-xs text-muted-foreground">Интервалы после фильтра</p>
        <p class="mt-2 text-2xl font-semibold">{rows.length}</p></Card
      >
      <Card class="p-5"
        ><p class="text-xs text-muted-foreground">Категории в выборке</p>
        <p class="mt-2 text-2xl font-semibold">{categoryGroups.length}</p></Card
      >
    </div>
    <p class="text-xs text-muted-foreground">
      {windowOnly ? 'Сводка использует window events.' : 'Лента включает выбранные источники.'} Пересечения
      источников суммируются; это fixture-метрика без legacy multidevice deduplication.
    </p>
    {#if windowOnly}<div class="grid gap-4 lg:grid-cols-3">
        <GroupSummary
          title="Категории"
          groups={categoryGroups}
          onSelect={(name) => (category = name)}
        /><GroupSummary title="Приложения" groups={appGroups} /><GroupSummary
          title="Заголовки"
          groups={titleGroups}
        />
      </div>{/if}
    <div class="flex flex-wrap gap-2">
      <Button variant="outline" onclick={() => exportRows('csv')} disabled={exporting}
        >CSV выборки</Button
      ><Button variant="outline" onclick={() => exportRows('json')} disabled={exporting}
        >JSON выборки</Button
      >
    </div>
    <EventTable {rows} />
  {/if}
</div>
