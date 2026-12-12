<script lang="ts">
  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import { activityApi as api, activityDate, nativeMode } from '#lib/api/index.ts';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import { loadM6Dataset, type M6Dataset } from '#lib/activity/m6-dataset.ts';
  import { categoryName, formatDuration, selectRows } from '#lib/activity/model.ts';
  import {
    groupTrendRows,
    trendDevices,
    trendPeriods,
    trendRanges,
    trendRows,
    type TrendGrouping,
    type TrendPeriod,
  } from '#lib/activity/trends.ts';
  import Badge from '#lib/components/ui/badge.svelte';
  import Button from '#lib/components/ui/button.svelte';
  import Card from '#lib/components/ui/card.svelte';

  let { requestedHost }: { requestedHost?: string } = $props();
  const request = new RequestState<M6Dataset>();
  const dateFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeZone: 'UTC' });
  const fieldClass = 'rounded-lg border border-input bg-background p-2 text-sm';
  let period = $state<TrendPeriod>(7);
  let date = $state(activityDate);
  let grouping = $state<TrendGrouping>('day');
  let category = $state('');
  let refresh = $state(0);

  let ranges = $derived(trendRanges(period, date));
  let devices = $derived(trendDevices(request.data?.buckets ?? {}, requestedHost));
  let current = $derived(
    request.data?.settingsComplete && devices.host ? trendRows(request.data, ranges.current, devices.host) : [],
  );
  let previous = $derived(
    request.data?.settingsComplete && devices.host ? trendRows(request.data, ranges.previous, devices.host) : [],
  );
  let categories = $derived([...new Set([...current, ...previous].map(categoryName))].sort());
  let currentRows = $derived(selectRows(current, { category }));
  let previousRows = $derived(selectRows(previous, { category }));
  let totalCurrent = $derived(currentRows.reduce((total, row) => total + row.duration, 0));
  let totalPrevious = $derived(previousRows.reduce((total, row) => total + row.duration, 0));
  let difference = $derived(totalCurrent - totalPrevious);
  let groups = $derived(groupTrendRows(currentRows, ranges.current, grouping));
  let longest = $derived(Math.max(...groups.map((group) => group.duration)));

  $effect(() => {
    const range = { start: ranges.previous.start, end: ranges.current.end };
    void refresh;
    void request.load((signal) => loadM6Dataset(
      api, range, signal, nativeMode, true, undefined,
      (bucket) => ['currentwindow', 'afkstatus'].includes(bucket.type),
    ));
    return () => request.cancel();
  });

  function reload(): void {
    api.invalidateData();
    refresh++;
  }

  function changeHost(host: string): void {
    const url = new URL(page.url.href);
    url.pathname = `/trends/${encodeURIComponent(host)}`;
    void goto(url, { replace: true, reset: false });
  }

  function changeDate(input: HTMLInputElement): void {
    if (input.validity.valid) date = input.value;
    else input.value = date;
  }

  function formatRange(start: number, end: number): string {
    return dateFormat.formatRange(start, end - 1);
  }
</script>

<div class="space-y-6">
  <div>
    <Badge variant="success">{nativeMode ? 'Native API v1' : 'Синтетические данные'}</Badge>
    <h1 class="mt-3 text-3xl font-semibold tracking-tight">Тренды</h1>
    <p class="mt-2 text-sm text-muted-foreground">
      Сравнение активности устройства с предыдущим периодом такой же длины · UTC
    </p>
  </div>

  <Card class="grid grid-cols-1 gap-3 p-4 sm:grid-cols-2 xl:grid-cols-5">
    <label class="grid gap-1 text-xs font-medium">
      Период
      <select bind:value={period} class={fieldClass}>
        {#each trendPeriods as days (days)}
          <option value={days}>{days} дней</option>
        {/each}
      </select>
    </label>
    <label class="grid gap-1 text-xs font-medium">
      Последний день периода
      <input
        type="date"
        required
        min="0001-01-01"
        max="9999-12-31"
        value={date}
        onchange={(event) => changeDate(event.currentTarget)}
        class={fieldClass}
      />
    </label>
    <label class="grid min-w-0 gap-1 text-xs font-medium">
      Устройство
      <select
        value={devices.host ?? ''}
        onchange={(event) => changeHost(event.currentTarget.value)}
        disabled={!devices.host}
        class={fieldClass}
      >
        {#if !devices.host}<option value="">Нет устройств</option>{/if}
        <option value="@all">Все устройства без двойного учёта</option>
        {#each devices.hosts as host (host)}
          <option value={host}>{host}</option>
        {/each}
      </select>
    </label>
    <label class="grid min-w-0 gap-1 text-xs font-medium">
      Категория
      <select bind:value={category} class={fieldClass}>
        <option value="">Все категории</option>
        {#if category && !categories.includes(category)}
          <option value={category}>{category}</option>
        {/if}
        {#each categories as name (name)}
          <option value={name}>{name}</option>
        {/each}
      </select>
    </label>
    <label class="grid gap-1 text-xs font-medium">
      Группировка
      <select bind:value={grouping} class={fieldClass}>
        <option value="day">По дням</option>
        <option value="week">По неделям</option>
      </select>
    </label>
  </Card>

  {#if request.status === 'loading' || request.status === 'idle'}
    <Card class="p-5 text-sm" role="status">Загрузка событий…</Card>
  {:else if request.status === 'error'}
    <Card class="space-y-3 p-5">
      <p class="text-sm text-red-600 dark:text-red-400" role="alert">{request.error}</p>
      <Button variant="outline" onclick={reload}>Повторить</Button>
    </Card>
  {:else if !request.data?.settingsComplete}
    <Card class="space-y-3 p-5 text-sm" role="alert">
      {#each request.data?.warnings ?? [] as warning}<p>{warning}</p>{/each}
      <Button variant="outline" onclick={reload}>Повторить</Button>
    </Card>
  {:else if !devices.host}
    <Card class="p-5 text-sm" role="status">Нет устройств с событиями активности окон.</Card>
  {:else}
    {#if devices.unknownHost}
      <Card class="break-words p-4 text-sm" role="status">
        Устройство «{requestedHost}» не найдено. Показаны данные для «{devices.host}».
      </Card>
    {/if}

    <div class="grid gap-3 sm:grid-cols-3">
      <Card class="p-5">
        <h2 class="text-xs text-muted-foreground">Выбранный период</h2>
        <p class="mt-2 text-2xl font-semibold">{formatDuration(totalCurrent)}</p>
        <p class="mt-1 text-xs text-muted-foreground">
          {formatRange(Date.parse(ranges.current.start), Date.parse(ranges.current.end))}
        </p>
      </Card>
      <Card class="p-5">
        <h2 class="text-xs text-muted-foreground">Предыдущий период</h2>
        <p class="mt-2 text-2xl font-semibold">{formatDuration(totalPrevious)}</p>
        <p class="mt-1 text-xs text-muted-foreground">
          {formatRange(Date.parse(ranges.previous.start), Date.parse(ranges.previous.end))}
        </p>
      </Card>
      <Card class="p-5">
        <h2 class="text-xs text-muted-foreground">Изменение длительности</h2>
        <p class="mt-2 text-2xl font-semibold">
          {difference > 0 ? '+' : difference < 0 ? '−' : ''}{formatDuration(Math.abs(difference))}
        </p>
      </Card>
    </div>
    <p class="text-xs text-muted-foreground">
      Из активности окон каждого устройства вычтены известные AFK-интервалы.
      Пересечения учитываются один раз с учётом приоритета устройств в профиле.
    </p>

    <Card class="overflow-hidden">
      {#if totalCurrent > 0}
        <table class="w-full text-sm">
          <caption class="p-4 text-left text-base font-semibold">
            {grouping === 'day' ? 'Активность по дням' : 'Активность по неделям с понедельника'}
          </caption>
          <thead class="border-y border-border bg-muted/50 text-xs text-muted-foreground">
            <tr>
              <th scope="col" class="px-4 py-2 text-left">Период (UTC)</th>
              <th scope="col" class="px-4 py-2 text-right">Длительность</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-border">
            {#each groups as group (group.start)}
              <tr>
                <th scope="row" class="px-4 py-2 text-left font-medium">
                  {formatRange(group.start, group.end)}
                </th>
                <td class="px-4 py-2">
                  <div class="flex items-center justify-end gap-3">
                    <div
                      class="hidden h-2 flex-1 overflow-hidden rounded-full bg-muted sm:block"
                      aria-hidden="true"
                    >
                      <div
                        class="h-full rounded-full bg-primary"
                        style:width={`${(group.duration / longest) * 100}%`}
                      ></div>
                    </div>
                    <span class="min-w-16 text-right tabular-nums"
                      >{formatDuration(group.duration)}</span
                    >
                  </div>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      {:else}
        <p class="p-5 text-sm text-muted-foreground" role="status">
          За выбранный период нет активности по этому устройству и категории.
        </p>
      {/if}
    </Card>
  {/if}
</div>
