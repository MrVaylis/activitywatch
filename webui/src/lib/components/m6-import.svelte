<script lang="ts">
  import { onMount } from 'svelte';
  import { nativeMode } from '#lib/api/index.ts';
  import { M6ActionState } from '#lib/api/m6-action-state.svelte.ts';
  import { parseImport, type ImportData } from '#lib/activity/m6-model.ts';
  import Card from './ui/card.svelte';
  import Button from './ui/button.svelte';
  import ActionStatus from './m6-action-status.svelte';
  let { onImported, profileId, ready }: {
    onImported: () => void;
    profileId?: string;
    ready: boolean;
  } = $props();
  const action = new M6ActionState('import');
  let preview = $state.raw<ImportData | null>(null);
  let error = $state('');
  let confirmed = $state(false);
  let loading = $state(false);
  let generation = 0;
  let buckets = $derived(Object.values(preview?.buckets ?? {}));
  let count = $derived(buckets.reduce((sum, bucket) => sum + bucket.events.length, 0));
  let canImport = $derived(nativeMode && ready && !!profileId && action.profileId === profileId);
  onMount(() => {
    if (nativeMode && profileId) void action.check(profileId);
    return () => {
      generation++;
      action.dispose();
    };
  });

  async function read(file: File | undefined) {
    if (!file || action.pending || action.busy) return;
    const current = ++generation;
    confirmed = false;
    error = '';
    preview = null;
    if (file.size > 4 * 1024 * 1024) {
      error = 'Файл превышает лимит 4 МиБ.';
      loading = false;
      return;
    }
    loading = true;
    try {
      const bytes = await file.arrayBuffer();
      if (generation !== current) return;
      const parsed = parseImport(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
      if (generation === current) preview = parsed;
    } catch (reason) {
      if (generation === current)
        error = reason instanceof Error ? reason.message : 'Не удалось прочитать файл.';
    } finally {
      if (generation === current) loading = false;
    }
  }
  function completed() {
    preview = null;
    confirmed = false;
    onImported();
  }
  async function submit() {
    if (!canImport || !preview || !buckets.length || !confirmed) return;
    if (await (action.recovery ? action.recover(preview) : action.run(preview))) completed();
  }
  async function retry() {
    if (canImport && await action.retry()) completed();
  }
</script>

<Card class="space-y-3 p-4">
  <h2 class="font-semibold">Импорт событий из JSON</h2>
  <p class="text-sm text-muted-foreground">
    Файл читается локально. Предпросмотр показывает состав источников и число событий. Запись должна
    быть атомарной и иметь durable receipt.
  </p>
  <label class="grid gap-1 text-sm"
    >Файл экспорта ActivityWatch<input
      type="file"
      accept=".json,application/json"
      disabled={action.busy || !!action.pending}
      onchange={(event) => {
        void read(event.currentTarget.files?.[0]);
        event.currentTarget.value = '';
      }}
    /></label
  >
  {#if loading}<p role="status" class="text-sm">Проверка JSON…</p>{/if}
  {#if error}<p role="alert" class="text-sm text-red-600">{error}</p>{/if}
  {#if preview}
    <p class="text-sm">Источников: {buckets.length} · Событий: {count}</p>
    <div class="max-h-60 overflow-auto rounded-lg border border-border p-3 text-sm">
      {#each buckets as bucket (bucket.id)}<div class="flex justify-between gap-2 py-1">
          <span class="min-w-0 break-all">{bucket.id}</span><span class="tabular-nums"
            >{bucket.events.length}</span
          >
        </div>{:else}<p>Файл не содержит источников.</p>{/each}
    </div>
    {#if canImport && !action.pending}<label class="flex items-center gap-2 text-sm"
        ><input type="checkbox" bind:checked={confirmed} /> Подтверждаю импорт в выбранный профиль</label
      >{/if}
    <Button
      disabled={!canImport ||
        action.busy ||
        !!action.pending ||
        buckets.length === 0 ||
        !confirmed}
      onclick={() => void submit()}>{action.recovery ? 'Восстановить импорт исходного файла' : 'Импортировать'}</Button
    >
  {/if}
  <ActionStatus
    busy={action.busy || !ready}
    ready={canImport}
    pending={!!action.pending}
    recovery={!!action.recovery}
    message={action.message}
    failed={action.failed}
    onCheck={() => { if (profileId) void action.check(profileId); }}
    onRetry={() => void retry()}
    onAbandon={() => {
      void action.abandon();
      confirmed = false;
    }}
  />
</Card>
