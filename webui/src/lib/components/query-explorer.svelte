<script lang="ts">
  import { researchEdition } from '#lib/activity/research.ts';
  import Button from '#lib/components/ui/button.svelte';
  import Card from '#lib/components/ui/card.svelte';
  import { NativeQueryClient, NativeQueryContextChangedError, type NativeQueryContext } from '#lib/api/native-query.ts';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import { activityDate, nativeMode } from '#lib/api/index.ts';
  import type { JsonValue } from '#lib/api/types.ts';
  import { onDestroy, onMount, tick } from 'svelte';
  import {
    CHART_ROW_LIMIT, completeQuery, displayValue, highlightQuery, MAX_SAVED_QUERIES, queryCompletions,
    queryDiagnostic, queryError, querySignature, queryTimeperiod, rangeError, readSavedQueries, resultCell, resultChartColumns, resultChartValues,
    resultColumns, resultCsv, resultRows, type QueryEntry,
  } from './query-explorer-model';

  const client = new NativeQueryClient();
  const request = new RequestState<{ json: string; result: JsonValue[]; elapsedMs: number; prepareMs: number }>();
  const previewLimit = 64_000;
  const tableLimit = 200;
  const csvCellLimit = 200_000;
  const initialQuery = 'RETURN = [];';

  let from = $state(nativeMode ? activityDate : '2025-01-01');
  let to = $state(nativeMode ? activityDate : '2025-01-01');
  let query = $state(initialQuery);
  let validationError = $state('');
  let storageMessage = $state('');
  let connectionError = $state('');
  let connecting = $state(false);
  let connectionController: AbortController | null = null;
  let cancelled = $state(false);
  let editor = $state<HTMLTextAreaElement>();
  let completions = $state<HTMLDivElement>();
  let cursor = $state(0);
  let selectionEnd = $state(0);
  let outputMode = $state<'json' | 'table' | 'chart'>('json');
  let chartKey = $state<string | undefined>(undefined);
  let context = $state<NativeQueryContext | null>(null);
  let profileId = $derived(context?.profileId ?? null);
  let saved = $state<QueryEntry[]>([]);
  let savedSnapshot: string | null = null;
  let history = $state<QueryEntry[]>([]);
  let savedName = $state('');
  let highlighted = $derived(highlightQuery(query));
  let diagnostic = $derived(queryDiagnostic(query));
  let suggestions = $derived(queryCompletions(query, cursor, selectionEnd));
  let rows = $derived(request.data ? resultRows(request.data.result) : []);
  let columns = $derived(resultColumns(rows));
  let chartColumns = $derived(resultChartColumns(rows));
  let selectedChartKey = $derived(chartKey !== undefined && chartColumns.includes(chartKey) ? chartKey :
    chartColumns.includes('duration') ? 'duration' : chartColumns[0]);
  let chartValues = $derived(resultChartValues(rows, selectedChartKey));
  let chartMax = $derived(Math.max(1, ...chartValues.map((entry) => Math.abs(entry.value))));

  const storageKey = (id: string) => `aw.query-explorer.v1.${id}`;

  async function connect(): Promise<void> {
    if (connecting || context) return;
    reset();
    connecting = true;
    connectionError = '';
    storageMessage = '';
    const controller = new AbortController();
    connectionController = controller;
    try {
      const identified = await client.context(controller.signal);
      if (controller.signal.aborted) return;
      context = identified;
      try {
        savedSnapshot = localStorage.getItem(storageKey(identified.profileId));
        saved = readSavedQueries(savedSnapshot);
      } catch {
        storageMessage = 'Хранение запросов профиля недоступно.';
      }
    } catch (error) {
      if (!controller.signal.aborted) connectionError = error instanceof Error ? error.message : 'Не удалось определить профиль engine.';
    } finally {
      if (connectionController === controller) {
        connectionController = null;
        connecting = false;
      }
    }
  }

  onMount(() => {
    selectInitialValue();
    void connect();
    return () => connectionController?.abort();
  });

  function reset(): void {
    request.reset();
    validationError = '';
    cancelled = false;
  }

  function cancel(): void {
    reset();
    cancelled = true;
  }

  function clearContext(): void {
    context = null;
    saved = [];
    savedSnapshot = null;
    history = [];
    savedName = '';
    storageMessage = '';
    query = initialQuery;
    from = to = nativeMode ? activityDate : '2025-01-01';
    void tick().then(selectInitialValue);
    chartKey = undefined;
  }

  function run(): void {
    const expected = context;
    if (!expected || connecting || request.status === 'loading') return;
    reset();
    validationError = queryError(query);
    if (validationError) return;
    try {
      const body = { timeperiods: [queryTimeperiod(from, to)], query: query.split('\n') };
      const entry = makeEntry('Запрос');
      history = [entry, ...history].slice(0, MAX_SAVED_QUERIES);
      void request.load(async (signal) => {
        const startedAt = performance.now();
        let result: JsonValue[];
        try {
          result = await client.run(body, signal, expected);
        } catch (error) {
          if (!signal.aborted && error instanceof NativeQueryContextChangedError) clearContext();
          throw error;
        }
        const receivedAt = performance.now();
        const json = JSON.stringify(result, null, 2);
        return {
          json, result,
          elapsedMs: receivedAt - startedAt,
          prepareMs: performance.now() - receivedAt,
        };
      });
    } catch (error) {
      validationError = error instanceof Error ? error.message : 'Некорректный диапазон.';
    }
  }

  function makeEntry(name: string): QueryEntry {
    return { id: crypto.randomUUID(), name, query, from, to };
  }

  async function restoreEntry(entry: QueryEntry): Promise<void> {
    reset();
    ({ query, from, to } = entry);
    const position = query.length;
    cursor = selectionEnd = position;
    await tick();
    editor?.focus();
    editor?.setSelectionRange(position, position);
    updateCursor();
  }

  function persist(entries: QueryEntry[]): boolean {
    if (!profileId) return false;
    try {
      const key = storageKey(profileId);
      const current = localStorage.getItem(key);
      if (current !== savedSnapshot) {
        savedSnapshot = current;
        saved = readSavedQueries(current);
        storageMessage = 'Список изменился в другой вкладке. Проверьте обновлённый список и повторите действие.';
        return false;
      }
      const next = JSON.stringify(entries);
      localStorage.setItem(key, next);
      savedSnapshot = next;
      saved = entries;
      storageMessage = '';
      return true;
    } catch {
      storageMessage = 'Не удалось сохранить запросы в локальном браузере.';
      return false;
    }
  }

  function saveQuery(): void {
    validationError = queryError(query) || rangeError(from, to);
    if (validationError || !profileId || !savedName.trim()) return;
    if (saved.length >= MAX_SAVED_QUERIES) {
      storageMessage = `Сохранено ${MAX_SAVED_QUERIES} запросов. Удалите ненужный запрос перед добавлением нового.`;
      return;
    }
    if (persist([makeEntry(savedName.trim().slice(0, 100)), ...saved])) savedName = '';
  }

  function updateCursor(): void {
    cursor = editor?.selectionStart ?? query.length;
    selectionEnd = editor?.selectionEnd ?? cursor;
  }

  function selectInitialValue(): void {
    // Первое нажатие на функцию заменяет пустой список, сохраняя RETURN.
    if (editor && query === initialQuery) {
      const start = initialQuery.indexOf('[]');
      editor.setSelectionRange(start, start + 2);
      updateCursor();
    }
  }

  function editorShortcut(event: KeyboardEvent): void {
    if (event.isComposing || !(event.ctrlKey || event.metaKey)) return;
    if (event.key === 'Enter') {
      event.preventDefault();
      run();
    } else if (event.code === 'Space' && suggestions.length) {
      event.preventDefault();
      if (suggestions.length === 1) void insertCompletion(suggestions[0]!);
      else if (completions) {
        const panel = completions.closest('details');
        if (panel) panel.open = true;
        completions.querySelector('button')?.focus();
      }
    }
  }

  async function insertCompletion(name: string): Promise<void> {
    const start = editor?.selectionStart ?? cursor;
    const end = editor?.selectionEnd ?? start;
    const next = completeQuery(query, start, end, name);
    if (next.query === query && next.cursor === start) return;
    if (next.query !== query) {
      query = next.query;
      reset();
    }
    await tick();
    editor?.focus();
    editor?.setSelectionRange(next.cursor, next.cursor);
    updateCursor();
  }

  function download(format: 'json' | 'csv'): void {
    if (researchEdition) return;
    if (!request.data) return;
    if (format === 'csv' && rows.length * columns.length > csvCellLimit) return;
    const content = format === 'json' ? request.data.json : resultCsv(rows, columns);
    const blob = new Blob([content], { type: format === 'json' ? 'application/json;charset=utf-8' : 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `aw-query-result.${format}`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
  }

  onDestroy(() => request.reset());
</script>

<div class="space-y-5">
  <div>
    <h1 class="text-3xl font-semibold tracking-tight">Query Explorer</h1>
    <p class="mt-2 text-sm text-muted-foreground">
      Выполнение Query DSL через локальный /api/v1 с привязкой к выбранному durable-профилю.
      Режимы read_only и synthetic недоступны до появления серверной привязки к источнику.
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
        <textarea bind:this={editor} bind:value={query} oninput={() => { reset(); updateCursor(); }}
          aria-describedby="query-diagnostic query-shortcuts" aria-keyshortcuts="Control+Enter Meta+Enter Control+Space"
          onclick={updateCursor} onkeyup={updateCursor} onselect={updateCursor} onfocus={updateCursor}
          onkeydown={editorShortcut}
          rows={8} spellcheck={false}
          class="block w-full resize-y rounded-lg border border-border bg-background p-3 font-mono text-sm"></textarea>
      </label>
      <p id="query-diagnostic" role="status" class="break-words text-sm text-muted-foreground">{diagnostic}</p>
      <details class="rounded-lg border border-border p-3" open>
        <summary class="cursor-pointer text-sm font-medium">Подсветка и автодополнение</summary>
        <code class="mt-2 block max-h-48 overflow-auto whitespace-pre-wrap rounded bg-muted p-2 text-xs" aria-hidden="true">{#each highlighted as token}<span class:text-blue-600={token.kind === 'function'} class:text-violet-600={token.kind === 'keyword'} class:text-emerald-700={token.kind === 'string'} class:text-amber-700={token.kind === 'number'} class:text-muted-foreground={token.kind === 'comment'}>{token.text}</span>{/each}</code>
        <div bind:this={completions} class="mt-2 flex flex-wrap gap-1" role="group" aria-label="Доступные функции DSL">
          {#each suggestions as name}
            <Button type="button" variant="outline" size="sm" title={querySignature(name)} aria-label={querySignature(name)}
              onkeydown={(event) => { if (event.key === 'Escape') editor?.focus(); }}
              onclick={() => insertCompletion(name)}>{name}</Button>
          {/each}
        </div>
        {#if !suggestions.length}<p class="mt-2 text-xs text-muted-foreground">Нет совпадающих функций.</p>{/if}
      </details>
      <p id="query-shortcuts" class="text-xs text-muted-foreground">Ctrl+Пробел — дополнить или перейти к подсказкам, Esc — вернуться. Ctrl+Enter или ⌘+Enter — выполнить. Движок проверяет синтаксис и типы при запуске.</p>
      <div class="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={!context || connecting || request.status === 'loading'}>Выполнить</Button>
        <Button type="button" variant="outline" disabled={request.status !== 'loading'} onclick={cancel}>Отменить ожидание</Button>
        {#if !context && !connecting}<Button type="button" variant="outline" onclick={connect}>Подключиться заново</Button>{/if}
      </div>
      {#if connecting}<p role="status" class="text-sm text-muted-foreground">Определяется профиль engine…</p>{/if}
    </form>
    {#if connectionError || validationError || request.error}
      <p role="alert" class="break-words text-sm text-destructive">{connectionError || validationError || request.error}</p>
    {/if}
  </Card>

  <Card class="space-y-3 p-5">
    <h2 class="text-lg font-semibold">История и сохранённые запросы</h2>
    <div class="flex flex-wrap items-end gap-2">
      <label class="space-y-1 text-sm font-medium">
        <span>Название запроса</span>
        <input bind:value={savedName} maxlength={100} disabled={!profileId} class="block rounded-lg border border-border bg-background px-3 py-2" />
      </label>
      <Button type="button" variant="outline" disabled={!profileId || !savedName.trim()} onclick={saveQuery}>Сохранить</Button>
      <Button type="button" variant="outline" disabled={!history.length} onclick={() => { history = []; }}>Очистить историю сеанса</Button>
    </div>
    <p class="text-xs text-muted-foreground">История существует до закрытия страницы. Явно сохранённые запросы хранятся только в локальном браузере для выбранного durable-профиля. Результаты не сохраняются.</p>
    {#if storageMessage}<p role="status" class="text-sm text-muted-foreground">{storageMessage}</p>{/if}
    {#each saved as entry (entry.id)}
      <div class="flex flex-wrap items-center gap-2 text-sm">
        <Button type="button" variant="outline" size="sm" onclick={() => restoreEntry(entry)}>{entry.name}</Button>
        <span class="text-muted-foreground">{entry.from} — {entry.to}</span>
        <Button type="button" variant="ghost" size="sm" onclick={() => persist(saved.filter((item) => item.id !== entry.id))}>Удалить</Button>
      </div>
    {/each}
    {#each history as entry (entry.id)}
      <div class="flex flex-wrap items-center gap-2 text-sm">
        <Button type="button" variant="ghost" size="sm" onclick={() => restoreEntry(entry)}>Открыть</Button>
        <code class="max-w-full truncate">{entry.query.slice(0, 120)}</code>
        <span class="text-muted-foreground">{entry.from} — {entry.to}</span>
      </div>
    {/each}
  </Card>

  <Card class="space-y-3 p-5">
    <h2 class="text-lg font-semibold">Результат</h2>
    <div aria-live="polite" class="text-sm text-muted-foreground">
      {#if request.status === 'loading'}
        Выполняется запрос…
      {:else if request.status === 'success' && request.data}
        API и декодирование: {request.data.elapsedMs.toFixed(1)} мс. Подготовка JSON: {request.data.prepareMs.toFixed(1)} мс. Строк: {rows.length}.
      {:else if request.status === 'error'}
        Запрос завершился ошибкой.
      {:else if cancelled}
        Ожидание ответа отменено на клиенте.
      {:else}
        Выполните запрос для просмотра результата.
      {/if}
    </div>
    {#if request.data}
      <div class="flex flex-wrap gap-2">
        {#each ['json', 'table', 'chart'] as mode}
          <Button type="button" variant={outputMode === mode ? 'default' : 'outline'} aria-pressed={outputMode === mode} onclick={() => { outputMode = mode as typeof outputMode; }}>{mode === 'json' ? 'JSON' : mode === 'table' ? 'Таблица' : 'График'}</Button>
        {/each}
        {#if !researchEdition}
        <Button type="button" variant="outline" onclick={() => download('json')}>Экспорт JSON</Button>
        <Button type="button" variant="outline" disabled={!columns.length || rows.length * columns.length > csvCellLimit} onclick={() => download('csv')}>Экспорт CSV</Button>
        {/if}
      </div>
      {#if outputMode === 'json'}
        {#if request.data.json.length > previewLimit}<p class="text-sm text-muted-foreground">Предпросмотр ограничен {previewLimit} символами. Экспорт содержит весь ответ.</p>{/if}
        <pre class="max-h-[32rem] overflow-auto rounded-lg bg-muted p-3 text-xs">{request.data.json.slice(0, previewLimit)}</pre>
      {:else if outputMode === 'table'}
        {#if rows.length > tableLimit || columns.length > 24}<p class="text-sm text-muted-foreground">Предпросмотр: до {tableLimit} строк и 24 столбцов.</p>{/if}
        <div class="max-h-[32rem] overflow-auto">
          <table class="w-full text-left text-xs">
            <thead><tr>{#each columns.slice(0, 24) as key}<th scope="col" class="border-b border-border p-2">{key}</th>{/each}</tr></thead>
            <tbody>{#each rows.slice(0, tableLimit) as row}<tr>{#each columns.slice(0, 24) as key}<td class="max-w-xs break-words border-b border-border p-2">{displayValue(resultCell(row, key)).slice(0, 1000)}</td>{/each}</tr>{/each}</tbody>
          </table>
          {#if !rows.length}<p class="text-sm text-muted-foreground">Нет строк.</p>{/if}
        </div>
      {:else}
        {#if chartColumns.length && selectedChartKey !== undefined}
          <label class="block text-sm">Числовой столбец
            <select class="ml-2 rounded border border-border bg-background p-2" value={selectedChartKey} onchange={(event) => { chartKey = event.currentTarget.value; }}>
              {#each chartColumns as key}<option value={key}>{key}</option>{/each}
            </select>
          </label>
          {#if rows.length > CHART_ROW_LIMIT}<p class="text-xs text-muted-foreground">График по первым {CHART_ROW_LIMIT} строкам.</p>{/if}
          <div class="space-y-2" aria-label={`Числовые значения, первые ${CHART_ROW_LIMIT} строк`}>
            {#each chartValues as entry}
              <div class="grid grid-cols-[minmax(5rem,1fr)_2fr_auto] items-center gap-2 text-xs">
                <span class="truncate" title={entry.label}>{entry.label}</span>
                <div class="h-3 rounded bg-muted"><div class="h-3 rounded" class:bg-primary={entry.value >= 0} class:bg-destructive={entry.value < 0} style:width={`${Math.abs(entry.value) / chartMax * 100}%`}></div></div>
                <span>{entry.value}</span>
              </div>
            {/each}
          </div>
        {:else}<p class="text-sm text-muted-foreground">В первых {CHART_ROW_LIMIT} строках нет числовых значений для графика.</p>{/if}
      {/if}
    {/if}
  </Card>
</div>
