<script lang="ts">
  import type { EventRow } from '$lib/activity/model';
  import { categoryName, formatDuration, formatTimestamp } from '$lib/activity/model';
  import Button from '$lib/components/ui/button.svelte';
  import Card from '$lib/components/ui/card.svelte';

  let { rows, label = 'События' }: { rows: EventRow[]; label?: string } = $props();
  let limit = $state(50);
  let selected = $state<EventRow | null>(null);

  $effect(() => {
    // Любая новая выборка закрывает карточку предыдущего события.
    void rows;
    limit = 50;
    selected = null;
  });
</script>

<Card class="overflow-hidden">
  <div class="flex flex-wrap items-center justify-between gap-2 border-b border-border p-4">
    <h2 class="font-semibold">{label}</h2>
    <span class="text-xs text-muted-foreground">{rows.length} интервалов · UTC</span>
  </div>
  {#if rows.length === 0}
    <p class="p-8 text-center text-sm text-muted-foreground">
      В выбранном диапазоне и с этими фильтрами нет событий.
    </p>
  {:else}
    <div class="overflow-x-auto">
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
              <td class="max-w-[360px] break-words p-3"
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
                ><Button variant="outline" size="sm" onclick={() => (selected = row)}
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
    <div class="flex items-center justify-between gap-3">
      <h2 class="font-semibold">
        Исходное событие {selected.bucket.id} / {selected.event.id ?? '—'}
      </h2>
      <Button variant="outline" size="sm" onclick={() => (selected = null)}>Закрыть</Button>
    </div>
    <p class="text-xs text-muted-foreground">
      Оригинал в fixture, до применения фильтров и обрезки диапазона.
    </p>
    <pre class="overflow-auto rounded-lg bg-muted p-3 text-xs">{JSON.stringify(
        selected.event,
        null,
        2,
      )}</pre>
  </Card>
{/if}
