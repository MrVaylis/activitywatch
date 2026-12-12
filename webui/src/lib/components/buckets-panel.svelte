<script lang="ts">
  import { onMount } from 'svelte';
  import { activityApi as api, nativeMode, type BucketMetadata } from '#lib/api/index.ts';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import { loadDataset } from '#lib/activity/dataset.ts';
  import { bucketExport, formatTimestamp } from '#lib/activity/model.ts';
  import { downloadFixture } from '#lib/activity/download.ts';
  import { researchEdition } from '#lib/activity/research.ts';
  import { NativeReadClient } from '#lib/api/native-data.ts';
  import { transferError } from '#lib/api/native-archive.ts';
  import Button from '#lib/components/ui/button.svelte';
  import Card from '#lib/components/ui/card.svelte';
  import Badge from '#lib/components/ui/badge.svelte';
  import M6Import from './m6-import.svelte';

  const request = new RequestState<Record<string, BucketMetadata>>();
  let groups = $derived.by(() => {
    const byHost = new Map<string, BucketMetadata[]>();
    for (const bucket of Object.values(request.data ?? {})) {
      const list = byHost.get(bucket.hostname) ?? [];
      list.push(bucket);
      byHost.set(bucket.hostname, list);
    }
    return [...byHost.entries()].sort(([a], [b]) => a.localeCompare(b));
  });
  let exporting = $state(false);
  let progress = $state('');
  let exportError = $state('');
  let controller: AbortController | null = null;
  let bound = $state.raw<NativeReadClient | undefined>(undefined);

  async function loadBuckets(signal: AbortSignal) {
    const client = api instanceof NativeReadClient ? await api.bind(signal) : undefined;
    const buckets = await (client ?? api).getBuckets(signal);
    if (!signal.aborted) bound = client;
    return buckets;
  }

  function reload(): void {
    controller?.abort();
    api.invalidateData();
    void request.load(loadBuckets);
  }

  onMount(() => {
    void request.load(loadBuckets);
    return () => {
      request.cancel();
      controller?.abort();
    };
  });

  async function exportData(bucketId?: string, archive = false): Promise<void> {
    if (exporting) return;
    const operation = new AbortController();
    controller = operation;
    exporting = true;
    progress = bucketId ? 'Подготовка CSV…' : 'Подготовка экспорта…';
    exportError = '';
    try {
      if (bucketId !== undefined) {
        if (!bound || researchEdition) throw new Error('Выгрузка CSV недоступна.');
        const content = await bound.exportCsv(operation.signal, bucketId);
        if (!operation.signal.aborted) downloadFixture('aw-bucket-export.csv', content, 'text/csv;charset=utf-8');
        return;
      }
      if (bound?.mode === 'durable') {
        const content = await bound.exportFile(operation.signal, researchEdition, text => progress = text, undefined, archive);
        if (!operation.signal.aborted) downloadFixture(
          typeof content === 'string' ? 'aw-buckets-export.json' : 'aw-buckets-export.awarchive', content, 'application/json');
        return;
      }
      if (researchEdition) throw new Error('Для экспорта необходим исследовательский профиль.');
      const data = await loadDataset(api, {}, operation.signal, undefined, undefined, bound?.profileId, bound?.mode);
      if (!operation.signal.aborted)
        downloadFixture(
          `${nativeMode ? 'activitywatch' : 'fixture'}-buckets.json`,
          JSON.stringify(bucketExport(data.buckets, data.events), null, 2),
          'application/json',
        );
    } catch (error) {
      if (!operation.signal.aborted)
        exportError = transferError(error);
    } finally {
      exporting = false;
      if (controller === operation) controller = null;
    }
  }
</script>

<div class="space-y-5">
  <div class="flex flex-wrap items-end justify-between gap-3">
    <div>
      <Badge variant="success">{nativeMode ? 'Native API v1' : 'Синтетические данные'}</Badge>
      <h1 class="mt-3 text-3xl font-semibold tracking-tight">Источники данных</h1>
      <p class="mt-2 text-sm text-muted-foreground">
        Метаданные источников, устройства и события выбранного профиля.
      </p>
    </div>
    <div class="flex flex-wrap gap-2">
      <Button variant="outline" onclick={reload} disabled={exporting}>Обновить</Button><Button
        onclick={() => exportData()}
        disabled={request.status !== 'success' || exporting}
        >Экспорт всех JSON</Button
      >
      {#if bound?.mode === 'durable'}
        <Button variant="outline" onclick={() => exportData(undefined, true)}
          disabled={request.status !== 'success' || exporting}>Экспорт архива</Button>
      {/if}
      {#if exporting}
        <Button variant="outline" onclick={() => controller?.abort()}>Отменить экспорт</Button>
      {/if}
    </div>
  </div>
  {#if exporting}<p role="status">{progress}</p>{/if}
  {#if exportError}<p role="alert" class="text-sm text-red-600 dark:text-red-400">
      {exportError}
    </p>{/if}
  {#if !nativeMode || bound?.profileId}
    {#key bound?.profileId}
      <M6Import onImported={reload} profileId={bound?.profileId} ready={request.status === 'success'} />
    {/key}
  {:else if request.status === 'success'}
    <p role="status" class="text-sm">Для импорта выберите профиль с поддержкой записи.</p>
  {/if}
  {#if request.status === 'loading' || request.status === 'idle'}<Card
      class="p-5 text-sm"
      role="status">Загрузка источников…</Card
    >
  {:else if request.status === 'error'}<Card class="space-y-3 p-5"
      ><p role="alert" class="text-sm text-red-600 dark:text-red-400">{request.error}</p>
      <Button variant="outline" onclick={reload}>Повторить</Button></Card
    >
  {:else if groups.length === 0}<Card class="p-6 text-sm" role="status"
      >Источников данных пока нет.</Card
    >
  {:else}
    {#each groups as [host, buckets] (host)}
      <Card class="overflow-hidden"
        ><div class="flex flex-wrap items-center justify-between gap-2 border-b border-border p-4">
          <h2 class="font-semibold">{host}</h2>
          <span class="text-xs text-muted-foreground">{buckets.length} источников</span>
        </div>
        <div class="divide-y divide-border">
          {#each buckets as bucket (bucket.id)}
            <div class="flex flex-wrap items-center gap-2 pr-4">
            <a
              href={`/buckets/${encodeURIComponent(bucket.id)}`}
              class="flex min-w-0 flex-1 basis-64 flex-wrap items-center justify-between gap-3 p-4 hover:bg-accent/50 focus-visible:-outline-offset-2"
              ><div class="min-w-0 flex-1 basis-44">
                <p class="font-medium [overflow-wrap:anywhere]">{bucket.name}</p>
                <p class="mt-1 text-xs text-muted-foreground [overflow-wrap:anywhere]">
                  {bucket.id} · {bucket.client}
                </p>
              </div>
              <div class="min-w-0 text-xs sm:text-right">
                <Badge variant="outline">{bucket.type}</Badge>
                <p class="mt-1 text-muted-foreground">
                  {bucket.data.event_count ?? '—'} событий · {bucket.last_updated
                    ? formatTimestamp(bucket.last_updated)
                    : 'без обновлений'}
                </p>
              </div></a
            >
            {#if bound?.mode === 'durable' && !researchEdition}
              <Button variant="outline" disabled={exporting} onclick={() => exportData(bucket.id)}
                aria-label={'Экспорт событий в CSV — ' + bucket.id}>CSV</Button>
            {/if}
            </div>
          {/each}
        </div></Card
      >
    {/each}
  {/if}
</div>
