<script lang="ts">
  import { page } from '$app/state';
  import { onMount } from 'svelte';
  import { activityApi, activityDate, nativeMode } from '#lib/api/index.ts';
  import { IgnoredWords, type IgnoredWordsState } from '#lib/api/m6-ignored-words.ts';
  import { NativeM6Client } from '#lib/api/native-m6.ts';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import { loadDataset, type Dataset } from '#lib/activity/dataset.ts';
  import { classify } from '#lib/activity/m6-dataset.ts';
  import { categoryWords, changeIgnoredWords, type CategoryConfig, type IgnoredWordChange } from '#lib/activity/m6-model.ts';
  import { categoryName, eventRows, periodRange } from '#lib/activity/model.ts';
  import Button from './ui/button.svelte';

  let { config, profileId, canApply, onWord }: {
    config: CategoryConfig;
    profileId?: string;
    canApply: boolean;
    onWord: (word: string) => void;
  } = $props();
  const source = new RequestState<Dataset>();
  const suggestions = new RequestState<[string, number][]>();
  let date = $state(activityDate);
  let list = $state.raw<IgnoredWordsState>({ words: [], status: nativeMode ? 'loading' : 'ready' });
  let ignored = $derived(new Set(list.words));
  let store: IgnoredWords | undefined;
  let expanded = $derived(page.url.pathname === '/category-builder' || page.url.searchParams.get('builder') === 'open');

  function changeList(change: IgnoredWordChange) {
    const words = changeIgnoredWords(list.words, change);
    if (nativeMode) void store?.replace(words);
    else list = { words, status: 'ready' };
  }

  function load() {
    if (nativeMode && !profileId) return;
    const selected = date;
    void source.load(async (signal) => {
      try {
        return await loadDataset(activityApi, periodRange('day', selected), signal, undefined,
          (bucket) => bucket.type === 'currentwindow', profileId);
      } catch {
        throw new Error('Не удалось загрузить события за этот день. Проверьте дату и повторите запрос.');
      }
    });
  }
  // Родитель пересоздаёт конструктор при смене profileId.
  onMount(() => {
    const controller = new AbortController();
    if (nativeMode && profileId) {
      store = new IgnoredWords(profileId, new NativeM6Client(), controller.signal, (next) => {
        list = next;
        if (next.status === 'blocked') source.reset();
      });
      void store.load();
    }
    return () => {
      controller.abort();
      source.cancel();
    };
  });
  $effect(() => {
    const data = source.data;
    const draft = config;
    if (!data) {
      suggestions.reset();
      return;
    }
    void suggestions.load(async (signal) => {
      const categories = await classify(data, draft, signal);
      if (signal.aborted) throw new DOMException('Запрос отменён', 'AbortError');
      const rows = eventRows(data.buckets, data.events, {}, categories);
      return categoryWords(rows.filter((row) => categoryName(row) === 'Без категории').map((row) => row.event));
    });
    return () => suggestions.cancel();
  });
</script>

<details open={expanded} class="space-y-2 text-sm">
  <summary>Подобрать слова для правила</summary>
  <p>Используются приложения и заголовки окон без категории по активным наборам черновика.
    {canApply ? 'Выберите слово, чтобы добавить его в выражение ниже.' : 'Чтобы добавить слово в правило, создайте набор.'}</p>
  {#if nativeMode}
    <p>Скрытые слова автоматически сохраняются в параметрах профиля отдельно от черновика правил.</p>
  {:else}
    <p>В демонстрационном режиме слова скрыты до закрытия редактора.</p>
  {/if}
  {#if list.warning}<p role="alert">{list.warning}</p>{/if}
  {#if list.status === 'blocked'}
    <Button type="button" size="sm" onclick={() => void store?.load()}>Проверить и повторить при необходимости</Button>
    <a class="underline" href="/dev#recovery">Восстановление M6</a>
  {:else if list.status === 'loading'}
    <p role="status">Загрузка скрытых слов…</p>
  {:else}
    {#if list.status === 'saving'}<p role="status">Сохранение скрытых слов…</p>{/if}
    <details class="space-y-2">
      <summary>Скрытые слова ({list.words.length})</summary>
      {#if list.words.length}
        <ul class="max-h-60 space-y-1 overflow-y-auto">
          {#each list.words as word (word)}
            <li class="flex items-center justify-between gap-2">
              <span class="min-w-0 break-all">{word}</span>
              <Button type="button" size="sm" variant="outline" aria-label={'Вернуть ' + word}
                onclick={() => changeList({ restore: word })}>Вернуть</Button>
            </li>
          {/each}
        </ul>
        <Button type="button" size="sm" variant="outline" onclick={() => changeList('reset')}>Вернуть все слова</Button>
      {:else}
        <p>Скрытых слов нет.</p>
      {/if}
    </details>
    <label>День (UTC) <input type="date" bind:value={date} onchange={() => source.reset()} /></label>
    <Button type="button" size="sm" disabled={!date || source.status === 'loading'} onclick={load}>
      {source.status === 'error' ? 'Повторить' : 'Загрузить слова'}
    </Button>
    {#if source.error || suggestions.error}
      <p role="alert">{source.error ?? suggestions.error}</p>
    {:else if source.status === 'loading' || suggestions.status === 'loading'}
      <p role="status">Подбор слов…</p>
    {:else if suggestions.data}
      <div class="flex flex-wrap gap-2">
        {#each suggestions.data.filter(([word]) => !ignored.has(word)) as [word, count] (word)}
          <span class="inline-flex min-w-0 max-w-full">
            <Button type="button" size="sm" variant="outline" disabled={!canApply} class="min-w-0 shrink" onclick={() => onWord(word)}>
              <span class="truncate">{word} · {count}</span>
            </Button>
            <Button type="button" size="sm" variant="ghost" aria-label={'Скрыть ' + word}
              onclick={() => changeList({ hide: word })}>×</Button>
          </span>
        {:else}
          <p role="status">Нет доступных слов.</p>
        {/each}
      </div>
    {/if}
  {/if}
</details>
