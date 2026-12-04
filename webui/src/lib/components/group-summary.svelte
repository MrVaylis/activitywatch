<script lang="ts">
  import type { Group } from '#lib/activity/model.ts';
  import { formatDuration } from '#lib/activity/model.ts';
  import Card from '#lib/components/ui/card.svelte';
  import Button from '#lib/components/ui/button.svelte';

  let {
    title,
    groups,
    onSelect,
  }: { title: string; groups: Group[]; onSelect?: (name: string) => void } = $props();
  let expanded = $state(false);
  let total = $derived(groups.reduce((sum, group) => sum + group.duration, 0));
</script>

<Card class="space-y-4 p-5">
  <h2 class="font-semibold">{title}</h2>
  {#each groups.slice(0, expanded ? groups.length : 5) as group (group.name)}
    <div class="space-y-1.5">
      <div class="flex justify-between gap-3 text-sm">
        {#if onSelect}
          <button
            type="button"
            class="min-w-0 break-words text-left font-medium text-primary hover:underline"
            onclick={() => onSelect?.(group.name)}>{group.name}</button
          >
        {:else}
          <span class="min-w-0 break-words">{group.name}</span>
        {/if}
        <span class="shrink-0 tabular-nums">{formatDuration(group.duration)}</span>
      </div>
      <div class="h-2 overflow-hidden rounded-full bg-muted" aria-hidden="true">
        <div
          class="h-full rounded-full bg-primary"
          style:width={`${total ? (group.duration / total) * 100 : 0}%`}
        ></div>
      </div>
    </div>
  {:else}
    <p class="text-sm text-muted-foreground">Нет данных для группировки.</p>
  {/each}
  {#if groups.length > 5}
    <Button size="sm" variant="outline" onclick={() => (expanded = !expanded)}
      >{expanded ? 'Свернуть' : 'Показать все'}</Button
    >
  {/if}
</Card>
