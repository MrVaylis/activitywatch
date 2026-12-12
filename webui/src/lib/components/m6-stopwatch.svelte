<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { activityApi, nativeMode } from '#lib/api/index.ts';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import { M6ActionState } from '#lib/api/m6-action-state.svelte.ts';
  import { safeM6Error, type StopwatchAction } from '#lib/api/native-m6.ts';
  import { stopwatchDuration } from '#lib/activity/m6-model.ts';
  import { loadDataset, type Dataset } from '#lib/activity/dataset.ts';
  import {
    eventRows,
    formatDuration,
    formatTimestamp,
    type EventRow,
  } from '#lib/activity/model.ts';
  import Card from './ui/card.svelte';
  import Button from './ui/button.svelte';
  import ActionStatus from './m6-action-status.svelte';

  const action = new M6ActionState('stopwatch');
  const request = new RequestState<Dataset>();
  let label = $state('');
  let tags = $state('');
  let editRow = $state.raw<EventRow | null>(null);
  let runningLimit = $state(100);
  let historyLimit = $state(100);
  let now = $state(Date.now());
  let error = $state('');
  let rows = $derived(
    request.data ? eventRows(request.data.buckets, request.data.events).reverse() : [],
  );
  let running = $derived(rows.filter((row) => row.event.data.running === true));
  let history = $derived(rows.filter((row) => row.event.data.running === false));
  let invalidCount = $derived(rows.length - running.length - history.length);
  let canWrite = $derived(
    !!action.profileId && action.profileId === request.data?.profileId && !action.busy && !action.pending && !action.recovery && request.status === 'success',
  );

  function refresh() {
    editRow = null;
    void request.load(async (signal) => {
      try {
        return await loadDataset(
          activityApi,
          {},
          signal,
          undefined,
          (bucket) => bucket.type === 'general.stopwatch' || bucket.id === 'aw-stopwatch',
        );
      } catch (reason) {
        if (signal.aborted) throw reason;
        throw safeM6Error(reason);
      }
    });
  }
  onMount(() => {
    refresh();
    const timer = setInterval(() => (now = Date.now()), 1000);
    return () => {
      clearInterval(timer);
      request.cancel();
      action.dispose();
    };
  });
  $effect(() => {
    const profileId = request.data?.profileId;
    if (nativeMode && profileId) untrack(() => void action.check(profileId));
  });
  function tagList(row: EventRow): string[] {
    const value = row.event.data.tags;
    return Array.isArray(value)
      ? value.filter((item): item is string => typeof item === 'string')
      : [];
  }
  function eventRef(row: EventRow) {
    if (!row.event.id_str || !row.event.profile_id || row.event.profile_id !== action.profileId) return null;
    return { bucket_id: row.bucket.id, event_id: row.event.id_str, expected_event: row.event };
  }
  async function perform(payload: StopwatchAction) {
    if (!canWrite) return;
    error = '';
    if (await action.run(payload)) {
      label = '';
      tags = '';
      refresh();
    }
  }
  async function submit() {
    const name = label.trim();
    const parsedTags = [
      ...new Set(
        tags
          .split(',')
          .map((tag) => tag.trim())
          .filter(Boolean),
      ),
    ];
    if (
      !name ||
      name.length > 200 ||
      parsedTags.length > 50 ||
      parsedTags.some((tag) => tag.length > 100)
    ) {
      error = 'Введите название и допустимые теги.';
      return;
    }
    if (editRow) {
      const ref = eventRef(editRow);
      if (ref) await perform({ operation: 'edit', ...ref, label: name, tags: parsedTags });
    } else
      await perform({
        operation: 'start',
        label: name,
        tags: parsedTags,
        timestamp: new Date().toISOString(),
      });
  }
  function edit(row: EventRow) {
    editRow = row;
    label = String(row.event.data.label ?? '');
    tags = tagList(row).join(', ');
  }
  function stop(row: EventRow) {
    const ref = eventRef(row);
    if (!ref) return;
    try {
      void perform({ operation: 'stop', ...ref, ...stopwatchDuration(row.event, Date.now()) });
    } catch (reason) {
      error = reason instanceof Error ? reason.message : 'Не удалось определить длительность.';
    }
  }
  function remove(row: EventRow) {
    const ref = eventRef(row);
    if (ref && window.confirm('Удалить запись секундомера из выбранного профиля?'))
      void perform({ operation: 'delete', ...ref });
  }
  async function retry() {
    if (await action.retry()) {
      label = '';
      tags = '';
      refresh();
    }
  }
</script>

<div class="space-y-5">
  <div class="flex flex-wrap items-end justify-between gap-2">
    <h1 class="text-3xl font-semibold tracking-tight">Секундомер</h1>
    <Button variant="outline" disabled={action.busy || !!action.pending} onclick={refresh}
      >Обновить</Button
    >
  </div>
  <Card class="space-y-3 p-4"
    ><h2 class="font-semibold">{editRow ? 'Редактировать таймер' : 'Новый таймер'}</h2>
    <form
      class="grid gap-2 sm:grid-cols-2"
      onsubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <label class="grid gap-1 text-sm"
        >Название<input
          required
          maxlength="200"
          bind:value={label}
          disabled={action.busy || !!action.pending}
          class="rounded-lg border border-border bg-background p-2"
        /></label
      ><label class="grid gap-1 text-sm"
        >Теги через запятую<input
          maxlength="1000"
          bind:value={tags}
          disabled={action.busy || !!action.pending}
          class="rounded-lg border border-border bg-background p-2"
        /></label
      ><Button type="submit" disabled={!canWrite}
        >{editRow ? 'Сохранить изменения' : 'Запустить'}</Button
      >{#if editRow}<Button
          variant="outline"
          disabled={action.busy || !!action.pending}
          onclick={() => {
            editRow = null;
            label = '';
            tags = '';
          }}>Отменить редактирование</Button
        >{/if}
    </form>
    {#if error}<p role="alert" class="text-sm text-red-600">{error}</p>{/if}
    <ActionStatus
      busy={action.busy}
      ready={!!action.profileId}
      pending={!!action.pending}
      recovery={!!action.recovery}
      message={action.message}
      failed={action.failed}
      onCheck={() => { if (request.data?.profileId) void action.check(request.data.profileId); }}
      onRetry={() => void retry()}
      onAbandon={() => {
        void action.abandon().then(refresh);
      }}
    />
  </Card>
  {#if request.status === 'loading' || request.status === 'idle'}<Card class="p-4" role="status"
      >Загрузка таймеров…</Card
    >
  {:else if request.status === 'error'}<Card class="space-y-2 p-4"
      ><p role="alert" class="text-sm text-red-600">{request.error}</p>
      <Button variant="outline" onclick={refresh}>Повторить</Button></Card
    >
  {:else}
    {#if invalidCount}<p class="text-sm" role="status">
        Пропущено {invalidCount} событий без валидного статуса running.
      </p>{/if}
    <Card class="space-y-3 p-4"
      ><h2 class="font-semibold">Запущенные</h2>
      {#each running.slice(0, runningLimit) as row}<div
          class="flex flex-wrap items-center gap-2 border-b border-border pb-2"
        >
          <div class="min-w-0 flex-1 break-words">
            <p class="font-medium">{String(row.event.data.label ?? 'Без названия')}</p>
            <p class="text-xs text-muted-foreground">
              {row.bucket.hostname} · {formatTimestamp(row.start)} · {tagList(row).join(', ')}
            </p>
          </div>
          <p class="tabular-nums">
            {formatDuration(Math.max(row.event.duration, (now - row.start) / 1000, 0))}
          </p>
          <Button
            size="sm"
            disabled={!canWrite || row.event.id === undefined}
            onclick={() => stop(row)}>Остановить</Button
          ><Button
            size="sm"
            variant="outline"
            disabled={!canWrite || row.event.id === undefined}
            onclick={() => edit(row)}>Изменить</Button
          ><Button
            size="sm"
            variant="outline"
            disabled={!canWrite || row.event.id === undefined}
            onclick={() => remove(row)}>Удалить</Button
          >
        </div>{:else}<p class="text-sm text-muted-foreground">
          Нет запущенных таймеров.
        </p>{/each}{#if running.length > runningLimit}<Button
          variant="outline"
          onclick={() => (runningLimit += 100)}>Показать ещё</Button
        >{/if}</Card
    >
    <Card class="space-y-3 p-4"
      ><h2 class="font-semibold">История</h2>
      {#each history.slice(0, historyLimit) as row}<div
          class="flex flex-wrap items-center gap-2 border-b border-border pb-2"
        >
          <div class="min-w-0 flex-1 break-words">
            <p class="font-medium">{String(row.event.data.label ?? 'Без названия')}</p>
            <p class="text-xs text-muted-foreground">
              {row.bucket.hostname} · {formatTimestamp(row.start)} · {tagList(row).join(', ')}
            </p>
          </div>
          <p class="tabular-nums">{formatDuration(row.duration)}</p>
          <Button
            size="sm"
            variant="outline"
            disabled={!canWrite || typeof row.event.data.label !== 'string'}
            onclick={() => {
              label = String(row.event.data.label ?? '');
              tags = tagList(row).join(', ');
              editRow = null;
              void submit();
            }}>Повторить</Button
          ><Button
            size="sm"
            variant="outline"
            disabled={!canWrite || row.event.id === undefined}
            onclick={() => edit(row)}>Изменить</Button
          ><Button
            size="sm"
            variant="outline"
            disabled={!canWrite || row.event.id === undefined}
            onclick={() => remove(row)}>Удалить</Button
          >
        </div>{:else}<p class="text-sm text-muted-foreground">
          История пуста.
        </p>{/each}{#if history.length > historyLimit}<Button
          variant="outline"
          onclick={() => (historyLimit += 100)}>Показать ещё</Button
        >{/if}</Card
    >
  {/if}
</div>
