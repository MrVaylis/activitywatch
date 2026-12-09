<script lang="ts">
  import Button from '#lib/components/ui/button.svelte';
  import Card from '#lib/components/ui/card.svelte';
  import { NativeQueryClient } from '#lib/api/native-query.ts';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import { customRange } from '#lib/activity/model.ts';
  import { activityDate, nativeMode } from '#lib/api/index.ts';
  import { onDestroy } from 'svelte';

  const client = new NativeQueryClient();
  const request = new RequestState<{ json: string; truncated: boolean; elapsedMs: number }>();
  const previewLimit = 64_000;

  let from = $state(nativeMode ? activityDate : '2025-01-01');
  let to = $state(nativeMode ? activityDate : '2025-01-01');
  let query = $state('RETURN = [];');
  let validationError = $state('');

  function reset(): void {
    request.reset();
    validationError = '';
  }

  function run(): void {
    reset();
    if (!query.trim()) {
      validationError = 'Введите Query DSL.';
      return;
    }
    try {
      const { start, end } = customRange(from, to);
      const body = { timeperiods: [`${start}/${end}`], query: query.split('\n') };
      void request.load(async (signal) => {
        const startedAt = performance.now();
        const result = await client.run(body, signal);
        const json = JSON.stringify(result, null, 2);
        return {
          json: json.slice(0, previewLimit),
          truncated: json.length > previewLimit,
          elapsedMs: performance.now() - startedAt,
        };
      });
    } catch (error) {
      validationError = error instanceof Error ? error.message : 'Некорректный диапазон.';
    }
  }

  onDestroy(() => request.reset());
</script>

<div class="space-y-5">
  <div>
    <h1 class="text-3xl font-semibold tracking-tight">Query Explorer</h1>
    <p class="mt-2 text-sm text-muted-foreground">
      Выполнение Query DSL через локальный /api/v1 на выбранном профиле. Запрос отправляется
      по вашему действию на тот же origin.
    </p>
  </div>

  <Card class="space-y-4 p-5">
    <form class="space-y-4" onsubmit={(event) => { event.preventDefault(); run(); }}>
      <div class="grid gap-3 sm:grid-cols-2">
        <label class="space-y-1 text-sm font-medium">
          <span>Начало (UTC)</span>
          <input type="date" bind:value={from} oninput={reset} required
            class="block w-full rounded-lg border border-border bg-background px-3 py-2" />
        </label>
        <label class="space-y-1 text-sm font-medium">
          <span>Конец включительно (UTC)</span>
          <input type="date" bind:value={to} oninput={reset} required
            class="block w-full rounded-lg border border-border bg-background px-3 py-2" />
        </label>
      </div>
      <label class="block space-y-2 text-sm font-medium">
        <span>Query DSL</span>
        <textarea bind:value={query} oninput={reset} rows={8} spellcheck={false}
          class="block w-full resize-y rounded-lg border border-border bg-background p-3 font-mono text-sm"></textarea>
      </label>
      <div class="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={request.status === 'loading'}>Выполнить</Button>
        <Button type="button" variant="outline" disabled={request.status !== 'loading'} onclick={reset}>Отменить</Button>
      </div>
    </form>
    {#if validationError || request.error}
      <p role="alert" class="break-words text-sm text-destructive">{validationError || request.error}</p>
    {/if}
  </Card>

  <Card class="space-y-3 p-5">
    <h2 class="text-lg font-semibold">Результат</h2>
    <div aria-live="polite" class="text-sm text-muted-foreground">
      {#if request.status === 'loading'}
        Выполняется запрос…
      {:else if request.status === 'success' && request.data}
        Время с проверкой API и подготовкой вывода: {request.data.elapsedMs.toFixed(1)} мс.
      {:else if request.status === 'error'}
        Запрос завершился ошибкой.
      {:else}
        Выполните запрос для просмотра результата.
      {/if}
    </div>
    {#if request.data}
      {#if request.data.truncated}
        <p class="text-sm text-muted-foreground">Предпросмотр ограничен {previewLimit} символами.</p>
      {/if}
      <pre class="max-h-[32rem] overflow-auto rounded-lg bg-muted p-3 text-xs">{request.data.json}</pre>
    {/if}
  </Card>
</div>
