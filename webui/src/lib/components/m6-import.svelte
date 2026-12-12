<script lang="ts">
  import { onMount } from 'svelte';
  import { nativeMode } from '#lib/api/index.ts';
  import { NativeReadClient } from '#lib/api/native-data.ts';
  import { inspectArchive, transferError, type Archive } from '#lib/api/native-archive.ts';
  import { researchEdition } from '#lib/activity/research.ts';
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
  let archive = $state.raw<Archive | null>(null);
  let upload = $state.raw<AbortController | null>(null);
  let progress = $state('');
  let committing = $state(false);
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
      upload?.abort();
      action.dispose();
    };
  });

  async function read(file: File | undefined) {
    if (!file || action.pending || action.busy || upload) return;
    const current = ++generation;
    confirmed = false;
    error = '';
    preview = null;
    archive = null;
    progress = '';
    const multipart = file.name.toLowerCase().endsWith('.awarchive');
    if (!multipart && file.size > 4 * 1024 * 1024) {
      error = 'Файл превышает лимит 4 МиБ.';
      loading = false;
      return;
    }
    loading = true;
    try {
      if (multipart) {
        if (!nativeMode || action.recovery) throw new Error('Для архива нужен профиль без незавершённого импорта JSON.');
        const parsed = await inspectArchive(file);
        if (generation === current) archive = parsed;
        return;
      }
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
    archive = null;
    confirmed = false;
    onImported();
  }
  async function submitArchive() {
    if (!archive || !canImport || !confirmed || upload || !profileId || action.busy || action.recovery) return;
    const operation = new AbortController();
    const current = generation;
    upload = operation;
    committing = false;
    progress = 'Проверка профиля…';
    error = '';
    try {
      const client = await new NativeReadClient().bind(operation.signal, profileId, 'durable');
      await client.importArchive(operation.signal, researchEdition, text => progress = text,
        archive, () => committing = true);
      if (current === generation) {
        progress = 'Импорт архива подтверждён.';
        completed();
      }
    } catch (reason) {
      if (current === generation) {
        progress = operation.signal.aborted ? 'Загрузка отменена до фиксации.' : '';
        if (!operation.signal.aborted) error = transferError(reason);
      }
    } finally {
      upload = null;
      committing = false;
    }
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
  <h2 class="font-semibold">Импорт событий из JSON или .awarchive</h2>
  <p class="text-sm text-muted-foreground">
    Файл читается локально. Предпросмотр показывает состав источников и число событий. Запись должна
    быть атомарной и иметь durable receipt.
  </p>
  <label class="grid gap-1 text-sm"
    >Файл экспорта ActivityWatch<input
      type="file"
      accept=".json,application/json,.awarchive"
      disabled={action.busy || !!action.pending || !!upload}
      onchange={(event) => {
        void read(event.currentTarget.files?.[0]);
        event.currentTarget.value = '';
      }}
    /></label
  >
  {#if loading}<p role="status" class="text-sm">Проверка файла…</p>{/if}
  {#if progress}<p role="status" class="text-sm">{progress}</p>{/if}
  {#if archive}
    <p class="text-sm">По манифесту частей {archive.parts.length}, событий {archive.events}. Все части будут проверены перед записью.</p>
    <label class="flex items-center gap-2 text-sm"><input type="checkbox" bind:checked={confirmed}
      disabled={!canImport || !!upload} />Подтверждаю импорт архива в выбранный профиль</label>
    <Button disabled={!canImport || !confirmed || !!upload || !!action.recovery || action.busy}
      onclick={submitArchive}>Импортировать архив</Button>
    {#if upload && !committing}
      <Button variant="outline" onclick={() => upload?.abort()}>Отменить импорт</Button>
    {/if}
  {/if}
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
    busy={action.busy || !ready || !!upload}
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
