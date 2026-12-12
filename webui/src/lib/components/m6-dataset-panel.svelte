<script lang="ts">
  import { activityApi, activityDate, nativeMode } from '#lib/api/index.ts';
  import { untrack } from 'svelte';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import { safeM6Error } from '#lib/api/native-m6.ts';
  import { loadM6Dataset, type M6Dataset } from '#lib/activity/m6-dataset.ts';
  import {
    aggregateRows,
    customRange,
    csv,
    eventRows,
    formatDuration,
    formatTimestamp,
    selectRows,
  } from '#lib/activity/model.ts';
  import {
    afkHours,
    categoryGraph,
    categoryPath,
    categoryTransitions,
    resolveOverlap,
    type AlertGoal,
  } from '#lib/activity/m6-model.ts';
  import { downloadFixture } from '#lib/activity/download.ts';
  import { researchEdition } from '#lib/activity/research.ts';
  import type { EventRange } from '#lib/api/types.ts';
  import Card from './ui/card.svelte';
  import Button from './ui/button.svelte';
  import Badge from './ui/badge.svelte';
  import GroupSummary from './group-summary.svelte';

  type Kind = 'billing' | 'timespiral' | 'analysis' | 'graph' | 'alerts';
  let { kind, title, goals = [], goalsProfile }: { kind: Kind; title: string; goals?: AlertGoal[]; goalsProfile?: string } = $props();
  const request = new RequestState<M6Dataset>();
  const firstDay = new Date(
    Date.parse(`${activityDate}T00:00:00Z`) -
      (untrack(() => kind) === 'timespiral' ? 6 : 0) * 86_400_000,
  )
    .toISOString()
    .slice(0, 10);
  let from = $state(firstDay);
  let to = $state(activityDate);
  let range = $state.raw<EventRange>(customRange(firstDay, activityDate));
  let rangeError = $state('');
  let revision = $state(0);
  let allHosts = $state(true);
  let selected = $state<string[]>([]);
  let priority = $state<string[]>([]);
  let excludeAfk = $state(true);
  let excludeUncategorized = $state(false);
  let maxDepth = $state(3);
  let defaultRate = $state<number | undefined>(0);
  let currency = $state('EUR');
  let overrides = $state<{ category: string; rate: number }[]>([]);
  let showAggregate = $state(false);
  let autoRefresh = $state(false);
  let copyMessage = $state('');
  let hosts = $derived(
    [
      ...new Set(Object.values(request.data?.buckets ?? {}).map((bucket) => bucket.hostname)),
    ].sort(),
  );
  let orderedHosts = $derived(
    [...new Set([...priority, ...(request.data?.hostOrder ?? []), ...hosts])].filter((host) =>
      hosts.includes(host),
    ),
  );
  let activeHosts = $derived(orderedHosts.filter((host) => allHosts || selected.includes(host)));
  let raw = $derived(
    request.status === 'success' && request.data?.settingsComplete
      ? eventRows(request.data.buckets, request.data.events, range, request.data.categories)
      : [],
  );
  let candidates = $derived(
    kind === 'timespiral'
      ? raw.filter(
          (row) =>
            row.bucket.type === 'afkstatus' &&
            activeHosts.includes(row.bucket.hostname) &&
            ['afk', 'not-afk'].includes(String(row.event.data.status)),
        )
      : selectRows(raw, { windowsOnly: true, excludeAfk }).filter((row) =>
          activeHosts.includes(row.bucket.hostname),
        ),
  );
  let rows = $derived(resolveOverlap(candidates, activeHosts));
  let sum = $derived(candidates.reduce((total, row) => total + row.duration, 0));
  let total = $derived(rows.reduce((value, row) => value + row.duration, 0));
  let groups = $derived(aggregateRows(rows, categoryPath));
  let visibleGroups = $derived(
    groups.filter((group) => !excludeUncategorized || group.name !== 'Без категории'),
  );
  let appGroups = $derived(
    aggregateRows(
      rows.filter((row) => !excludeUncategorized || categoryPath(row) !== 'Без категории'),
      (row) => String(row.event.data.app ?? 'Без приложения'),
    ),
  );
  let graphDepth = $derived(
    Number.isInteger(maxDepth) && maxDepth >= 1 && maxDepth <= 10 ? maxDepth : 3,
  );
  let nodes = $derived(categoryGraph(rows, graphDepth, excludeUncategorized));
  let edges = $derived(categoryTransitions(rows, graphDepth, excludeUncategorized));
  let graphPoints = $derived(
    nodes.slice(0, 20).map((node, index, visible) => {
      const angle = (2 * Math.PI * index) / visible.length - Math.PI / 2;
      return {
        ...node,
        number: index + 1,
        x: 180 + Math.cos(angle) * 142,
        y: 180 + Math.sin(angle) * 142,
      };
    }),
  );
  let graphEdges = $derived(
    edges.flatMap((edge) => {
      const from = graphPoints.find((node) => node.name === edge.from);
      const to = graphPoints.find((node) => node.name === edge.to);
      return from && to ? [{ ...edge, from, to }] : [];
    }),
  );
  let hours = $derived(
    kind === 'timespiral' && range.start && range.end
      ? afkHours(
          rows,
          Date.parse(range.start),
          Math.min(168, (Date.parse(range.end) - Date.parse(range.start)) / 3_600_000),
        )
      : [],
  );
  let missingAfk = $derived(
    activeHosts.filter(
      (host) =>
        !Object.values(request.data?.buckets ?? {}).some(
          (bucket) => bucket.hostname === host && bucket.type === 'afkstatus',
        ),
    ),
  );
  let rateValid = $derived(
    defaultRate !== undefined &&
      Number.isFinite(defaultRate) &&
      defaultRate >= 0 &&
      defaultRate <= 1_000_000,
  );
  let billing = $derived(
    groups.map((group) => {
      const rate = overrides.find((item) => item.category === group.name)?.rate ?? defaultRate ?? 0;
      return { ...group, rate, amount: (group.duration / 3600) * rate };
    }),
  );
  let aggregate = $derived(
    JSON.stringify(
      {
        range,
        devices: activeHosts.length,
        duration_seconds: visibleGroups.reduce((value, group) => value + group.duration, 0),
        categories: visibleGroups,
        applications: appGroups,
      },
      null,
      2,
    ),
  );

  $effect(() => {
    const currentRange = range;
    void revision;
    void request.load(async (signal) => {
      try {
        return await loadM6Dataset(
          activityApi,
          currentRange,
          signal,
          nativeMode,
          kind !== 'timespiral',
          undefined,
          (bucket) =>
            kind === 'timespiral'
              ? bucket.type === 'afkstatus'
              : ['currentwindow', 'afkstatus'].includes(bucket.type),
        );
      } catch (error) {
        if (signal.aborted) throw error;
        throw safeM6Error(error);
      }
    });
    return () => request.cancel();
  });

  $effect(() => {
    if (kind !== 'alerts' || !autoRefresh) return;
    const timer = setInterval(() => {
      if (request.status !== 'loading') revision++;
    }, 60_000);
    return () => clearInterval(timer);
  });

  function applyRange() {
    try {
      const next = customRange(from, to);
      if (kind === 'timespiral' && Date.parse(next.end!) - Date.parse(next.start!) > 7 * 86_400_000)
        throw new Error('Для спирали выберите максимум 7 дней.');
      range = next;
      rangeError = '';
    } catch {
      rangeError = 'Некорректный диапазон. Для спирали максимум 7 дней.';
    }
  }

  function move(host: string, delta: number) {
    const order = [...orderedHosts];
    const index = order.indexOf(host);
    const other = index + delta;
    if (other < 0 || other >= order.length) return;
    [order[index], order[other]] = [order[other], order[index]];
    priority = order;
  }

  function toggleHost(host: string, checked: boolean) {
    if (allHosts) {
      selected = [...hosts];
      allHosts = false;
    }
    selected = checked
      ? [...new Set([...selected, host])]
      : selected.filter((item) => item !== host);
  }

  function updateRate(category: string, rawValue: string) {
    const value = Number(rawValue);
    if (rawValue && (!Number.isFinite(value) || value < 0 || value > 1_000_000)) return;
    overrides = overrides.filter((item) => item.category !== category);
    if (rawValue) overrides = [...overrides, { category, rate: value }];
  }

  function exportBilling() {
    if (!rateValid || request.status !== 'success' || !request.data?.settingsComplete) return;
    downloadFixture(
      'billing.csv',
      csv([
        ['category', 'seconds', 'hourly_rate', 'currency', 'amount'],
        ...billing.map((row) => [
          row.name,
          row.duration,
          row.rate,
          currency,
          row.amount.toFixed(2),
        ]),
      ]),
      'text/csv;charset=utf-8',
    );
  }

  async function copyAggregate() {
    if (request.status !== 'success' || !request.data?.settingsComplete) return;
    try {
      await navigator.clipboard.writeText(aggregate);
      copyMessage = 'Скопировано в буфер обмена.';
    } catch {
      copyMessage = 'Не удалось скопировать. Выделите текст вручную.';
    }
  }

  function spiralPoint(index: number, fraction: number): string {
    const position = index + fraction;
    const angle = (position / 24) * Math.PI * 2 - Math.PI / 2;
    const radius = 15 + (position / 24) * 14;
    return `${120 + Math.cos(angle) * radius} ${120 + Math.sin(angle) * radius}`;
  }
  function spiralPath(index: number): string {
    return `M ${spiralPoint(index, 0)} L ${[0.25, 0.5, 0.75, 1].map((part) => spiralPoint(index, part)).join(' L ')}`;
  }
</script>

<div class="min-w-0 space-y-5">
  <div class="flex flex-wrap items-end justify-between gap-3">
    <div>
      <Badge variant="outline">{nativeMode ? 'Native API v1' : 'Синтетические данные'}</Badge>
      <h1 class="mt-3 text-3xl font-semibold tracking-tight">{title}</h1>
    </div>
    <Button
      variant="outline"
      onclick={() => {
        activityApi.invalidateData();
        revision++;
      }}>Обновить</Button
    >
  </div>
  <Card class="space-y-4 p-4">
    <form
      class="flex flex-wrap items-end gap-3"
      onsubmit={(event) => {
        event.preventDefault();
        applyRange();
      }}
    >
      <label class="grid gap-1 text-sm"
        >С (UTC)<input
          type="date"
          required
          bind:value={from}
          class="rounded-lg border border-border bg-background p-2"
        /></label
      >
      <label class="grid gap-1 text-sm"
        >По включительно (UTC)<input
          type="date"
          required
          bind:value={to}
          class="rounded-lg border border-border bg-background p-2"
        /></label
      >
      <Button type="submit">Применить</Button>
    </form>
    {#if rangeError}<p role="alert" class="text-sm text-red-600">{rangeError}</p>{/if}
    {#if hosts.length}
      <fieldset class="space-y-2">
        <legend class="text-sm font-semibold">Устройства и приоритет</legend>
        <label class="flex items-center gap-2 text-sm"
          ><input
            type="checkbox"
            checked={allHosts}
            onchange={(event) => {
              allHosts = event.currentTarget.checked;
              if (!allHosts) selected = [...hosts];
            }}
          /> Все устройства</label
        >
        {#each orderedHosts as host, index (host)}
          <div class="flex flex-wrap items-center gap-2 text-sm">
            <label class="flex min-w-0 flex-1 items-center gap-2 break-all"
              ><input
                type="checkbox"
                checked={allHosts || selected.includes(host)}
                onchange={(event) => toggleHost(host, event.currentTarget.checked)}
              />{host}</label
            >
            <Button
              size="sm"
              variant="outline"
              disabled={index === 0}
              onclick={() => move(host, -1)}
              aria-label={`Повысить приоритет ${host}`}>↑</Button
            >
            <Button
              size="sm"
              variant="outline"
              disabled={index === orderedHosts.length - 1}
              onclick={() => move(host, 1)}
              aria-label={`Понизить приоритет ${host}`}>↓</Button
            >
          </div>
        {/each}
      </fieldset>
    {/if}
    {#if kind !== 'timespiral'}<label class="flex items-center gap-2 text-sm"
        ><input type="checkbox" bind:checked={excludeAfk} /> Исключать известные AFK-интервалы</label
      >{/if}
    {#if kind === 'graph' || kind === 'analysis'}<label class="flex items-center gap-2 text-sm"
        ><input type="checkbox" bind:checked={excludeUncategorized} /> Исключить события без категории</label
      >{/if}
    {#if kind === 'alerts'}<label class="flex items-center gap-2 text-sm"
        ><input type="checkbox" bind:checked={autoRefresh} /> Повторная проверка целей каждую минуту,
        пока открыт экран</label
      >{/if}
  </Card>
  {#if request.status === 'loading' || request.status === 'idle'}<Card
      class="p-5 text-sm"
      role="status">Загрузка событий…</Card
    >
  {:else if request.status === 'error'}<Card class="space-y-2 p-5"
      ><p role="alert" class="text-sm text-red-600">{request.error}</p>
      <Button variant="outline" onclick={() => revision++}>Повторить</Button></Card
    >
  {:else if !request.data?.settingsComplete}
    <Card class="space-y-3 p-5 text-sm" role="alert">
      <p>Настройки профиля загружены не полностью. Расчёты и экспорт недоступны.</p>
      {#each request.data?.warnings ?? [] as warning}<p>{warning}</p>{/each}
      <Button variant="outline" onclick={() => revision++}>Повторить</Button>
    </Card>
  {:else if !activeHosts.length}<Card class="p-5 text-sm" role="status"
      >Нет подходящих устройств или ни одно не выбрано.</Card
    >
  {:else}
    {#each request.data?.warnings ?? [] as warning}<Card class="p-3 text-sm" role="status"
        >{warning}</Card
      >{/each}
    {#if kind !== 'timespiral'}
      <Card class="grid gap-3 p-4 sm:grid-cols-3">
        <div>
          <p class="text-xs text-muted-foreground">Уникальное время</p>
          <p class="text-xl font-semibold">{formatDuration(total)}</p>
        </div>
        <div>
          <p class="text-xs text-muted-foreground">Сумма до объединения</p>
          <p class="text-xl font-semibold">{formatDuration(sum)}</p>
        </div>
        <div>
          <p class="text-xs text-muted-foreground">Устранено пересечений</p>
          <p class="text-xl font-semibold">{formatDuration(Math.max(0, sum - total))}</p>
        </div>
      </Card>
      {#if excludeAfk && missingAfk.length}<p class="text-sm text-muted-foreground" role="status">
          Для {missingAfk.join(', ')} нет AFK watcher; время этих устройств не скорректировано.
        </p>{/if}
      <p class="text-xs text-muted-foreground">
        Источники currentwindow. Пересечения относятся к устройству с более высоким приоритетом,
        одновременно учитывается один интервал.
      </p>
    {/if}
    {#if kind === 'billing'}
      <Card class="space-y-4 p-4">
        <div class="flex flex-wrap items-end gap-3">
          <label class="grid gap-1 text-sm"
            >Ставка за час<input
              type="number"
              min="0"
              max="1000000"
              step="0.01"
              bind:value={defaultRate}
              class="rounded-lg border border-border bg-background p-2"
            /></label
          >
          <label class="grid gap-1 text-sm"
            >Валюта<select
              bind:value={currency}
              class="rounded-lg border border-border bg-background p-2"
              ><option>EUR</option><option>USD</option><option>RUB</option></select
            ></label
          >
          <Button onclick={exportBilling} disabled={!rateValid || researchEdition}>CSV расчёта</Button>
        </div>
        {#if !rateValid}<p role="alert" class="text-sm text-red-600">
            Введите допустимую неотрицательную ставку.
          </p>{/if}
        <div class="overflow-x-auto">
          <table class="w-full text-left text-sm">
            <thead
              ><tr class="border-b border-border"
                ><th class="p-2" scope="col">Категория</th><th class="p-2" scope="col">Время</th><th
                  class="p-2"
                  scope="col">Индивидуальная ставка</th
                ><th class="p-2" scope="col">Сумма, {currency}</th></tr
              ></thead
            ><tbody>
              {#each billing as item (item.name)}<tr class="border-b border-border"
                  ><td class="p-2 break-words">{item.name}</td><td class="p-2 whitespace-nowrap"
                    >{formatDuration(item.duration)}</td
                  ><td class="p-2"
                    ><input
                      aria-label={`Ставка ${item.name}`}
                      type="number"
                      min="0"
                      max="1000000"
                      step="0.01"
                      class="w-28 rounded-lg border border-border bg-background p-1"
                      value={overrides.find((override) => override.category === item.name)?.rate ??
                        ''}
                      placeholder={String(defaultRate ?? '')}
                      onchange={(event) => updateRate(item.name, event.currentTarget.value)}
                    /></td
                  ><td class="p-2 tabular-nums">{rateValid ? item.amount.toFixed(2) : '—'}</td></tr
                >{:else}<tr><td class="p-4" colspan="4">Нет событий для расчёта.</td></tr>{/each}
            </tbody>
          </table>
        </div>
        <p class="text-lg font-semibold">
          Всего: {rateValid
            ? billing.reduce((value, item) => value + item.amount, 0).toFixed(2)
            : '—'}
          {currency}
        </p>
      </Card>
    {:else if kind === 'timespiral'}
      <Card class="space-y-3 p-4"
        ><h2 class="font-semibold">AFK · {activeHosts.length} устройств</h2>
        {#if !rows.length}<p class="text-sm text-muted-foreground">
            Нет AFK-событий в диапазоне.
          </p>{:else}
          <svg
            viewBox="0 0 240 240"
            class="mx-auto w-full max-w-[420px]"
            role="img"
            aria-label="Спираль из часовых интервалов UTC, активность и AFK"
          >
            {#each hours as hour, index (hour.start)}<path
                d={spiralPath(index)}
                fill="none"
                stroke={hour.active + hour.afk === 0
                  ? 'var(--muted)'
                  : hour.active >= hour.afk
                    ? '#16a34a'
                    : '#f59e0b'}
                stroke-width="6"
                stroke-linecap="butt"
                ><title
                  >{formatTimestamp(hour.start)}: активность {formatDuration(hour.active)}, AFK {formatDuration(
                    hour.afk,
                  )}</title
                ></path
              >{/each}
          </svg>
          <p class="text-xs text-muted-foreground">
            Один оборот = сутки UTC. Цвет показывает преобладающий известный статус за час. Пробелы
            в данных не считаются AFK. При пересечении используется статус устройства с наивысшим
            приоритетом.
          </p>
          <p class="text-sm">
            Активность {formatDuration(hours.reduce((total, hour) => total + hour.active, 0))} · AFK {formatDuration(
              hours.reduce((total, hour) => total + hour.afk, 0),
            )}
          </p>
          <details>
            <summary class="cursor-pointer text-sm font-medium">Точные значения по часам</summary>
            <div class="mt-2 max-h-80 overflow-auto">
              <table class="w-full text-sm">
                <thead
                  ><tr
                    ><th scope="col">UTC</th><th scope="col">Активность</th><th scope="col">AFK</th
                    ></tr
                  ></thead
                ><tbody
                  >{#each hours as hour (hour.start)}<tr
                      ><td>{formatTimestamp(hour.start)}</td><td>{formatDuration(hour.active)}</td
                      ><td>{formatDuration(hour.afk)}</td></tr
                    >{/each}</tbody
                >
              </table>
            </div>
          </details>
        {/if}
      </Card>
    {:else if kind === 'graph'}
      <Card class="space-y-3 p-4"
        ><label class="grid max-w-48 gap-1 text-sm"
          >Глубина категорий<input
            type="number"
            min="1"
            max="10"
            bind:value={maxDepth}
            class="rounded-lg border border-border bg-background p-2"
          /></label
        >
        <h2 class="font-semibold">Переходы между категориями</h2>
        <p class="text-xs text-muted-foreground">
          Последовательные интервалы после разрешения пересечений. Вес ребра — число переходов.
        </p>
        {#if graphPoints.length > 0}
          <svg
            viewBox="0 0 360 360"
            class="mx-auto w-full max-w-[500px]"
            role="img"
            aria-label="Граф переходов между наиболее длительными категориями"
          >
            <defs
              ><marker
                id="m6-transition-arrow"
                viewBox="0 0 10 10"
                refX="8"
                refY="5"
                markerWidth="5"
                markerHeight="5"
                orient="auto-start-reverse"
                ><path d="M 0 0 L 10 5 L 0 10 z" fill="currentColor" /></marker
              ></defs
            >
            {#each graphEdges as edge (JSON.stringify([edge.from.name, edge.to.name]))}
              {@const length = Math.hypot(edge.to.x - edge.from.x, edge.to.y - edge.from.y)}
              {@const dx = (edge.to.x - edge.from.x) / length}
              {@const dy = (edge.to.y - edge.from.y) / length}
              <line
                x1={edge.from.x + dx * 14}
                y1={edge.from.y + dy * 14}
                x2={edge.to.x - dx * 16}
                y2={edge.to.y - dy * 16}
                stroke="currentColor"
                stroke-opacity="0.45"
                stroke-width={Math.min(4, 1 + Math.log2(edge.count) / 2)}
                marker-end="url(#m6-transition-arrow)"
                ><title>{edge.from.name} → {edge.to.name}: {edge.count}</title></line
              >
            {/each}
            {#each graphPoints as node (node.name)}
              <g
                ><circle cx={node.x} cy={node.y} r="13" class="fill-primary" /><text
                  x={node.x}
                  y={node.y + 4}
                  text-anchor="middle"
                  class="fill-primary-foreground text-[10px]">{node.number}</text
                ><title>{node.name}: {formatDuration(node.duration)}</title></g
              >
            {/each}
          </svg>
          <p class="text-xs text-muted-foreground">
            На схеме до 20 категорий с наибольшей длительностью. Ниже — численные значения
            переходов.
          </p>
          <ol class="grid gap-1 text-xs sm:grid-cols-2">
            {#each graphPoints as node (node.name)}<li class="break-all">
                {node.number}. {node.name}
              </li>{/each}
          </ol>
        {/if}
        {#each edges.slice(0, 100) as edge (JSON.stringify([edge.from, edge.to]))}<div
            class="flex flex-wrap items-center gap-2 border-b border-border py-2 text-sm"
          >
            <span class="min-w-0 break-words">{edge.from}</span><span aria-hidden="true">→</span
            ><span class="min-w-0 break-words">{edge.to}</span><span class="ml-auto tabular-nums"
              >{edge.count}</span
            >
          </div>{:else}<p class="text-sm text-muted-foreground">Нет переходов.</p>{/each}
        {#if edges.length > 100}<p class="text-xs">Показано 100 из {edges.length} рёбер.</p>{/if}
      </Card><GroupSummary title="Узлы графа" groups={nodes} />
    {:else if kind === 'analysis'}
      <div class="grid gap-4 lg:grid-cols-2">
        <GroupSummary title="Категории" groups={visibleGroups} /><GroupSummary
          title="Приложения"
          groups={appGroups}
        />
      </div>
      <Card class="space-y-3 p-4"
        ><h2 class="font-semibold">Локальная сводка</h2>
        <p class="text-sm text-muted-foreground">
          Внешний AI и передача истории не подключены. Агрегаты вычисляются в интерфейсе.
        </p>
        <Button variant="outline" onclick={() => (showAggregate = !showAggregate)}
          >{showAggregate ? 'Скрыть агрегат' : 'Показать агрегат'}</Button
        >
        {#if showAggregate}<pre
            class="max-h-96 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-muted p-3 text-xs">{aggregate}</pre>
          <Button variant="outline" onclick={copyAggregate}>Копировать агрегат</Button
          >{#if copyMessage}<p role="status" class="text-sm">{copyMessage}</p>{/if}{/if}
      </Card>
    {:else if kind === 'alerts'}
      <Card class="space-y-3 p-4"
        ><h2 class="font-semibold">Проверка целей (локальный предварительный расчёт)</h2>
        {#if nativeMode && (!goalsProfile || goalsProfile !== request.data?.profileId)}
          <p role="alert" class="text-sm">Цели и события должны принадлежать одному подтверждённому профилю. Обновите настройки и данные.</p>
        {:else}{#each goals as goal (goal.id)}{@const actual =
            groups.find((group) => group.name === goal.category)?.duration ?? 0}
          <div class="space-y-1 border-b border-border pb-3">
            <p class="font-medium">{goal.name} · {goal.category}</p>
            <p class="text-sm">
              {formatDuration(actual)} / {formatDuration(goal.seconds)} · {actual >= goal.seconds
                ? 'достигнуто'
                : 'в процессе'}
            </p>
            <progress
              class="w-full"
              value={Math.min(actual, goal.seconds)}
              max={goal.seconds}
              aria-label={`Прогресс ${goal.name}`}
            ></progress>
          </div>{:else}<p class="text-sm text-muted-foreground">
            Добавьте цель для расчёта.
          </p>{/each}{/if}
        <p class="text-xs text-muted-foreground">Проверка не запускает уведомления или сбор.</p>
      </Card>
    {/if}
  {/if}
</div>
