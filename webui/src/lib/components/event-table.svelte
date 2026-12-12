<script lang="ts">
  import { tick } from 'svelte';
  import type { EventRow } from '#lib/activity/model.ts';
  import { categoryName, formatDuration, formatTimestamp } from '#lib/activity/model.ts';
  import Button from '#lib/components/ui/button.svelte';
  import Card from '#lib/components/ui/card.svelte';
  import M6EventEdit from './m6-event-edit.svelte';

  let {
    rows,
    label = 'События',
    onChanged,
  }: { rows: EventRow[]; label?: string; onChanged?: () => void } = $props();
  let limit = $state(50);
  let selected = $state.raw<EventRow | null>(null);
  let detailHeading = $state<HTMLHeadingElement>();
  let selectedTrigger: HTMLButtonElement | null = null;

  $effect(() => {
    // Любая новая выборка закрывает карточку предыдущего события.
    void rows;
    limit = 50;
    selected = null;
    selectedTrigger = null;
  });

  async function openDetails(row: EventRow, trigger: HTMLButtonElement): Promise<void> {
    selectedTrigger = trigger;
    selected = row;
    await tick();
    detailHeading?.focus();
  }

  async function closeDetails(): Promise<void> {
    selected = null;
    await tick();
    selectedTrigger?.focus();
    selectedTrigger = null;
  }
</script>

<Card class="overflow-hidden">
  <div class="flex flex-wrap items-center justify-between gap-2 border-b border-border p-4">
    <h2 class="font-semibold">{label}</h2>
    <span class="text-xs text-muted-foreground">{rows.length} интервалов · UTC</span>
  </div>
  {#if rows.length === 0}
    <p class="p-8 text-center text-sm text-muted-foreground" role="status">
      В выбранном диапазоне и с этими фильтрами нет событий.
    </p>
  {:else}
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (Прокрутка таблицы с клавиатуры) -->
    <div
      class="overflow-x-auto focus-visible:-outline-offset-2"
      role="region"
      aria-label={`${label} — таблица`}
      tabindex={0}
    >
      <table class="w-full text-left text-sm">
        <thead class="bg-muted/50 text-xs text-muted-foreground">
          <tr
            ><th class="p-3" scope="col">Начало</th><th class="p-3" scope="col">Источник</th><th
              class="p-3"
              scope="col">Данные</th
            ><th class="p-3" scope="col">Категория</th><th class="p-3" scope="col">Интервал</th><th
              class="p-3"
              scope="col">Детали</th
            ></tr
          >
        </thead>
        <tbody class="divide-y divide-border">
          {#each rows.slice(0, limit) as row}
            <tr>
              <td class="whitespace-nowrap p-3 tabular-nums">{formatTimestamp(row.start)}</td>
              <td class="p-3"
                ><a
                  class="text-primary hover:underline"
                  href={`/buckets/${encodeURIComponent(row.bucket.id)}`}>{row.bucket.id}</a
                >
                <p class="text-xs text-muted-foreground">{row.bucket.hostname}</p></td
              >
              <td class="max-w-[360px] p-3 [overflow-wrap:anywhere]"
                ><p class="font-medium">
                  {String(
                    row.event.data.app ??
                      row.event.data.status ??
                      row.event.data.url ??
                      row.bucket.type,
                  )}
                </p>
                <p class="text-xs text-muted-foreground">
                  {String(row.event.data.title ?? '')}
                </p></td
              >
              <td class="p-3">{categoryName(row)}</td>
              <td class="whitespace-nowrap p-3 tabular-nums">{formatDuration(row.duration)}</td>
              <td class="p-3"
                ><Button
                  variant="outline"
                  size="sm"
                  onclick={(event) => openDetails(row, event.currentTarget)}
                  >ID {row.event.id ?? '—'}</Button
                ></td
              >
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    {#if limit < rows.length}
      <div class="p-4">
        <Button variant="outline" onclick={() => (limit += 50)}
          >Показать ещё {Math.min(50, rows.length - limit)}</Button
        >
      </div>
    {/if}
  {/if}
</Card>

{#if selected}
  <Card class="space-y-3 p-5">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <h2
        bind:this={detailHeading}
        tabindex="-1"
        class="min-w-0 font-semibold [overflow-wrap:anywhere]"
      >
        Исходное событие {selected.bucket.id} / {selected.event.id ?? '—'}
      </h2>
      <Button variant="outline" size="sm" onclick={closeDetails}>Закрыть</Button>
    </div>
    <p class="text-xs text-muted-foreground">
      Исходная запись до применения фильтров и обрезки диапазона.
    </p>
    <pre
      class="overflow-auto rounded-lg bg-muted p-3 text-xs whitespace-pre-wrap [overflow-wrap:anywhere]">{JSON.stringify(
        selected.event,
        null,
        2,
      )}</pre>
    {#if onChanged}
      {#key JSON.stringify([selected.bucket.id, selected.event.id])}
        <M6EventEdit
          row={selected}
          onSaved={() => {
            void closeDetails();
            onChanged?.();
          }}
        />
      {/key}
    {/if}
  </Card>
{/if}
