<script lang="ts">
  import { page } from '$app/state';
  import { onDestroy } from 'svelte';
  import { activityApi, activityDate, nativeMode } from '#lib/api/index.ts';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import { loadDataset, type Dataset } from '#lib/activity/dataset.ts';
  import { classify } from '#lib/activity/m6-dataset.ts';
  import { categoryWords, type CategoryConfig } from '#lib/activity/m6-model.ts';
  import { categoryName, eventRows, periodRange } from '#lib/activity/model.ts';
  import Button from './ui/button.svelte';

  let { config, profileId, onWord }: {
    config: CategoryConfig;
    profileId?: string;
    onWord: (word: string) => void;
  } = $props();
  const source = new RequestState<Dataset>();
  const suggestions = new RequestState<[string, number][]>();
  let date = $state(activityDate);
  let ignored = $state<string[]>([]);
  let expanded = $derived(page.url.pathname === '/category-builder' || page.url.searchParams.get('builder') === 'open');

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
  onDestroy(() => source.cancel());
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
    Выберите слово, чтобы добавить его в выражение ниже. Скрытые слова действуют до закрытия редактора.</p>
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
      {#each suggestions.data.filter(([word]) => !ignored.includes(word)) as [word, count] (word)}
        <span class="inline-flex max-w-full">
          <Button type="button" size="sm" variant="outline" onclick={() => onWord(word)}>
            <span class="truncate">{word} · {count}</span>
          </Button>
          <Button type="button" size="sm" variant="ghost" aria-label={'Скрыть ' + word}
            onclick={() => (ignored = [...ignored, word])}>×</Button>
        </span>
      {:else}
        <p role="status">Нет доступных слов.</p>
      {/each}
    </div>
  {/if}
  {#if ignored.length}
    <Button type="button" size="sm" variant="outline" onclick={() => (ignored = [])}>Вернуть скрытые слова</Button>
  {/if}
</details>
