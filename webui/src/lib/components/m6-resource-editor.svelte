<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { activityDate, nativeMode } from '#lib/api/index.ts';
  import {
    NativeM6Client,
    safeM6Error,
    validResource,
    type M6Resource,
    type M6Resources,
    type M6Snapshot,
    type ResourceOperation,
  } from '#lib/api/native-m6.ts';
  import { clearRecovery, finishRecovery, readRecovery, reserveRecovery, type RecoveryEntry } from '#lib/api/m6-recovery.ts';
  import {
    isCategories,
    appendCategoryWord,
    isGoals,
    isPreferences,
    isPrivacy,
    isViews,
    parseStrictJson,
    updateCategoryBranch,
    viewWidgets,
    type CategoryConfig,
    type CategoryRule,
    type ViewWidget,
  } from '#lib/activity/m6-model.ts';
  import { parsePresetCategorySets } from '#lib/activity/research.ts';
  import { downloadFixture } from '#lib/activity/download.ts';
  import CategorySuggestions from './m6-category-suggestions.svelte';
  import Card from './ui/card.svelte';
  import Button from './ui/button.svelte';

  let {
    resource,
    onDraft,
    priority,
  }: {
    resource: M6Resource;
    onDraft?: (value: M6Resources[M6Resource] | null, profileId?: string) => void;
    priority?: { profileId: string; hosts: string[] };
  } = $props();
  const defaults: M6Resources = {
    categories: { sets: [], active_set_ids: [] },
    views: [],
    alerts: [],
    privacy: [],
    preferences: { locale: 'ru-RU', startOfDay: '00:00', startOfWeek: 1, hostOrder: [] },
  };
  const titles: Record<M6Resource, string> = {
    categories: 'Наборы и правила категорий',
    views: 'Сохранённые представления',
    alerts: 'Цели активности',
    privacy: 'Правила приватности',
    preferences: 'Параметры профиля',
  };
  const client = new NativeM6Client();
  const controller = new AbortController();
  let draft = $state(untrack(() => JSON.stringify(defaults[resource], null, 2)));
  let baseline = $state(draft);
  let snapshot = $state.raw<M6Snapshot<M6Resource> | null>(null);
  let pending = $state.raw<ResourceOperation<M6Resource> | null>(null);
  let recovery = $state.raw<RecoveryEntry | null>(null);
  let busy = $state(false);
  let confirmed = $state(false);
  let message = $state('');
  let failed = $state(false);
  let localError = $state('');
  let selectedSet = $state('');
  let setName = $state('');
  let categoryName = $state('');
  let color = $state('');
  let pattern = $state('');
  let ignoreCase = $state(true);
  let editIndex = $state<number | null>(null);
  let fileMode = $state<'replace' | 'merge'>('replace');
  let importGeneration = 0;
  let viewName = $state('');
  let viewSearch = $state('');
  let viewCategory = $state('');
  let viewAfk = $state(false);
  let widgets = $state<ViewWidget[]>([...viewWidgets]);
  const widgetTitles: Record<ViewWidget, string> = {
    categories: 'Категории', apps: 'Приложения', titles: 'Заголовки', events: 'События',
  };
  let editViewId = $state<string | null>(null);
  let goalName = $state('');
  let goalCategory = $state('');
  let goalMinutes = $state<number | undefined>(60);
  let editGoalId = $state<string | null>(null);
  let parsed = $derived.by(() => {
    try {
      return parseStrictJson(draft);
    } catch {
      return undefined;
    }
  });
  let value = $derived(validResource(resource, parsed) ? parsed : null);
  let categories = $derived(resource === 'categories' && isCategories(parsed) ? parsed : null);
  let currentSet = $derived(
    categories?.sets.find((set) => set.id === selectedSet) ?? categories?.sets[0],
  );
  let views = $derived(resource === 'views' && isViews(parsed) ? parsed : null);
  let goals = $derived(resource === 'alerts' && isGoals(parsed) ? parsed : null);
  let privacy = $derived(resource === 'privacy' && isPrivacy(parsed) ? parsed : null);
  let preferences = $derived(resource === 'preferences' && isPreferences(parsed) ? parsed : null);
  let dirty = $derived(draft !== baseline);
  let oversized = $derived(value !== null && new TextEncoder().encode(JSON.stringify({
    request_id: '0'.repeat(36), expected_revision: snapshot?.revision ?? '0', value,
  })).length > 256 * 1024);

  $effect(() => {
    onDraft?.(nativeMode && !snapshot ? null : value, snapshot?.profileId);
  });

  function setDraft(next: unknown) {
    if (!validResource(resource, next)) {
      localError = 'Некорректная структура или превышен лимит.';
      return false;
    }
    importGeneration++;
    draft = JSON.stringify(next, null, 2);
    confirmed = false;
    localError = '';
    return true;
  }

  function resetEditors() {
    importGeneration++;
    changeSet('');
    setName = '';
    resetView();
    editGoalId = null;
    goalName = '';
    goalCategory = '';
    goalMinutes = 60;
    localError = '';
    confirmed = false;
  }

  function loadSnapshot(next: M6Snapshot<M6Resource>) {
    snapshot = next;
    draft = JSON.stringify(next.value, null, 2);
    baseline = draft;
    resetEditors();
  }

  async function refresh(initial = false) {
    if (busy || pending || !nativeMode) return;
    if (
      !initial &&
      dirty &&
      !window.confirm('Перечитать профиль и заменить несохранённый черновик?')
    )
      return;
    busy = true;
    failed = false;
    message = '';
    snapshot = null;
    recovery = null;
    try {
      const next = await client.read(resource, controller.signal, priority?.profileId);
      recovery = readRecovery(next.profileId, `setting:${resource}`);
      loadSnapshot(next);
      if (priority && isPreferences(next.value) && !recovery) {
        setDraft({
          ...next.value,
          hostOrder: [...new Set([...priority.hosts, ...next.value.hostOrder])],
        });
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        failed = true;
        message = safeM6Error(error).message;
      }
    } finally {
      busy = false;
    }
  }

  async function save() {
    if (busy || !nativeMode || (!pending && (recovery || !snapshot || value === null || oversized || !confirmed || !dirty)))
      return;
    importGeneration++;
    const operation = pending ?? {
      requestId: crypto.randomUUID(),
      snapshot: snapshot!,
      value: value!,
    };
    busy = true;
    message = '';
    failed = false;
    try {
      const payload = { expected_revision: operation.snapshot.revision, value: operation.value };
      if (!recovery) recovery = await reserveRecovery(operation.snapshot.profileId, `setting:${resource}`, operation.requestId, payload);
      pending = operation;
      await finishRecovery(recovery, payload, () => client.write(resource, operation, controller.signal));
      pending = null;
      recovery = null;
      snapshot = null;
      try {
        const next = await client.read(resource, controller.signal, operation.snapshot.profileId);
        loadSnapshot(next);
        message = 'Durable-подтверждение получено. Настройки перечитаны из профиля.';
      } catch (error) {
        failed = true;
        message = `Durable-подтверждение получено, но перечитать настройки не удалось. ${safeM6Error(error).message}`;
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      const safe = safeM6Error(error);
      failed = true;
      message = safe.message;
      // Не теряем ID и digest при неизвестном результате; сервер проверяет fingerprint при повторе.
      if (!recovery) {
        try { recovery = readRecovery(operation.snapshot.profileId, `setting:${resource}`); }
        catch { snapshot = null; }
      }
    } finally {
      busy = false;
      confirmed = false;
    }
  }

  async function abandonRecovery() {
    if (busy || !recovery || !window.confirm('Операция могла быть зафиксирована. Удалить только локальную запись восстановления и затем перечитать профиль?')) return;
    busy = true;
    try {
      await clearRecovery(recovery);
      recovery = null;
      pending = null;
      snapshot = null;
      message = 'Локальная запись удалена. Перечитайте профиль для проверки результата.';
      failed = false;
    } catch (error) { failed = true; message = safeM6Error(error).message; }
    finally { busy = false; confirmed = false; }
  }

  onMount(() => {
    if (nativeMode) void refresh(true);
    return () => controller.abort();
  });

  function createSet() {
    if (!categories || !setName.trim()) return;
    const id = crypto.randomUUID();
    if (!setDraft({
      ...categories,
      sets: [...categories.sets, { id, name: setName.trim(), categories: [] }],
      active_set_ids: [...categories.active_set_ids, id],
    })) return;
    changeSet(id);
    setName = '';
  }

  function changeSet(id: string) {
    selectedSet = id;
    localError = '';
    editIndex = null;
    categoryName = '';
    color = '';
    pattern = '';
    ignoreCase = true;
  }

  function removeSet(id: string) {
    if (!categories || !window.confirm('Удалить набор из черновика?')) return;
    const editing = currentSet?.id === id;
    setDraft({
      ...categories,
      sets: categories.sets.filter((set) => set.id !== id),
      active_set_ids: categories.active_set_ids.filter((item) => item !== id),
    });
    if (editing) changeSet('');
  }

  function toggleSet(id: string, active: boolean) {
    if (!categories) return;
    setDraft({
      ...categories,
      active_set_ids: active
        ? [...new Set([...categories.active_set_ids, id])]
        : categories.active_set_ids.filter((item) => item !== id),
    });
  }

  function saveRule() {
    if (!categories || !currentSet) return;
    const original = editIndex === null ? undefined : currentSet.categories[editIndex];
    const name = original && original.name.join(' / ') === categoryName
      ? original.name : categoryName.split('/').map((part) => part.trim());
    const category: CategoryRule = {
      name,
      ...(color.trim() ? { color: color.trim() } : {}),
      rule: pattern.trim()
        ? { type: 'regex', regex: pattern, ignore_case: ignoreCase }
        : { type: 'none' },
    };
    const existing = currentSet.categories;
    if (
      existing.some(
        (rule, index) => index !== editIndex && JSON.stringify(rule.name) === JSON.stringify(name),
      )
    ) {
      localError = 'Такая категория уже есть в наборе.';
      return;
    }
    let rules: CategoryRule[];
    try {
      rules = editIndex === null
        ? [...existing, category]
        : updateCategoryBranch(existing, editIndex, category);
    } catch (error) {
      localError = error instanceof Error ? error.message : 'Не удалось изменить категорию.';
      return;
    }
    const next = {
      ...categories,
      sets: categories.sets.map((set) =>
        set.id === currentSet?.id ? { ...set, categories: rules } : set,
      ),
    };
    if (!isCategories(next)) {
      localError = 'Проверьте имя и регулярное выражение.';
      return;
    }
    setDraft(next);
    changeSet(currentSet.id);
  }

  function editRule(index: number) {
    const rule = currentSet?.categories[index];
    if (!rule) return;
    editIndex = index;
    categoryName = rule.name.join(' / ');
    color = rule.color ?? '';
    pattern = rule.rule.type === 'regex' ? rule.rule.regex : '';
    ignoreCase = rule.rule.type === 'regex' && rule.rule.ignore_case === true;
  }

  function removeRule(index: number) {
    if (!categories || !currentSet) return;
    let remaining: CategoryRule[];
    try {
      remaining = updateCategoryBranch(currentSet.categories, index, null);
    } catch (error) {
      localError = error instanceof Error ? error.message : 'Не удалось удалить категорию.';
      return;
    }
    const count = currentSet.categories.length - remaining.length;
    if (count > 1 && !window.confirm(`Удалить категорию вместе с дочерними из черновика? Всего правил — ${count}.`)) return;
    setDraft({
      ...categories,
      sets: categories.sets.map((set) =>
        set.id === currentSet?.id
          ? { ...set, categories: remaining }
          : set,
      ),
    });
    changeSet(currentSet.id);
  }

  async function importCategories(file: File | undefined) {
    if (!file || busy || pending || !categories) return;
    const generation = ++importGeneration;
    if (file.size > 2 * 1024 * 1024) {
      localError = 'Файл превышает лимит 2 МиБ.';
      return;
    }
    const previous = draft;
    const mode = fileMode;
    try {
      const text = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
      if (controller.signal.aborted || generation !== importGeneration || busy || pending || draft !== previous) return;
      const input = parseStrictJson(text);
      let imported: CategoryConfig;
      if (isCategories(input)) imported = input;
      else if (Array.isArray(input) && input.some((item) => item?.categories !== undefined)) {
        const sets = parsePresetCategorySets(input);
        if (!sets.length || sets.length !== input.length ||
            sets.some((set, index) => set.categories.length !== input[index].categories?.length))
          throw new Error();
        imported = { sets, active_set_ids: [sets[0].id] };
      } else if (Array.isArray(input)) {
        const id = crypto.randomUUID();
        const candidate = {
          sets: [{ id, name: 'Импорт', categories: input }],
          active_set_ids: [id],
        };
        if (!isCategories(candidate)) throw new Error();
        imported = candidate;
      } else throw new Error();
      if (mode === 'merge') {
        const previousCategories = categories;
        if (imported.sets.some((set) => previousCategories.sets.some((old) => old.id === set.id))) {
          localError = 'Конфликт ID наборов. Выберите замену или исправьте ID.';
          return;
        }
        imported = {
          sets: [...previousCategories.sets, ...imported.sets],
          active_set_ids: [...previousCategories.active_set_ids, ...imported.active_set_ids],
        };
      }
      if (mode === 'replace' && dirty && !window.confirm('Заменить несохранённый черновик категорий?')) return;
      if (setDraft(imported)) changeSet('');
    } catch {
      if (!controller.signal.aborted && generation === importGeneration)
        localError = 'Не удалось прочитать категории. Проверьте JSON, правила и размер.';
    }
  }

  function saveView() {
    if (!views || !viewName.trim() || !widgets.length) return;
    const view = {
      id: editViewId ?? crypto.randomUUID(),
      name: viewName.trim(),
      widgets: [...widgets],
      filters: { search: viewSearch, category: viewCategory, excludeAfk: viewAfk },
    };
    if (setDraft(
      editViewId ? views.map((item) => (item.id === editViewId ? view : item)) : [...views, view],
    )) resetView();
  }

  function resetView() {
    editViewId = null;
    viewName = '';
    viewSearch = '';
    viewCategory = '';
    viewAfk = false;
    widgets = [...viewWidgets];
  }

  function moveWidget(index: number, delta: number) {
    const other = index + delta;
    if (other < 0 || other >= widgets.length) return;
    const next = [...widgets];
    [next[index], next[other]] = [next[other], next[index]];
    widgets = next;
  }

  function saveGoal() {
    if (!goals || goalMinutes === undefined) return;
    const goal = {
      id: editGoalId ?? crypto.randomUUID(),
      name: goalName.trim(),
      category: goalCategory.trim(),
      seconds: goalMinutes * 60,
    };
    const next = editGoalId
      ? goals.map((item) => (item.id === editGoalId ? goal : item))
      : [...goals, goal];
    if (!isGoals(next)) {
      localError = 'Введите имя, категорию и положительное время цели.';
      return;
    }
    setDraft(next);
    editGoalId = null;
    goalName = '';
    goalCategory = '';
    goalMinutes = 60;
  }
</script>

<Card class="min-w-0 space-y-4 p-4 sm:p-6">
  <h2 class="font-semibold">{titles[resource]}</h2>
  <p class="text-sm text-muted-foreground">
    {snapshot
      ? 'Настройки прочитаны из выбранного профиля.'
      : 'Локальный черновик. Сохранение доступно после подтверждения контракта API v1 M6.'}
  </p>
  {#if resource === 'privacy'}
    <div class="space-y-2 rounded-lg border border-border p-3 text-sm">
      <p class="font-medium">Область действия правил приватности</p>
      <p>
        Сервер применяет правила через PrivacyFilterEngine после получения события и до его
        сохранения. Drop исключает подходящее событие из записи, redact заменяет значение указанного поля.
      </p>
      <p>
        Правила не удаляют и не изменяют уже сохранённые события, не управляют сбором и не заменяют
        согласие пользователя (consent) или локальную политику приватности, включая независимую
        политику CLI Agent до помещения события в очередь. События могут поступить на сервер до фильтрации.
      </p>
      <p class="text-muted-foreground">
        Сохранение доступно только после подтверждения backend capability privacy и этих границ
        действия. Проверка JSON или изменение черновика не активируют правила.
      </p>
    </div>
  {/if}
  {#if !nativeMode}<p role="status" class="text-sm">
      Демонстрационный режим: черновики не записываются в профиль.
    </p>{/if}
  {#if busy}<p role="status" class="text-sm">Обращение к профилю…</p>{/if}
  {#if message}<p role={failed ? 'alert' : 'status'} class="text-sm" class:text-red-600={failed}>
      {message}
    </p>{/if}
  <fieldset disabled={busy || pending !== null} class="min-w-0 space-y-4 disabled:opacity-70">
    {#if categories}
      <form
        class="flex flex-wrap items-end gap-2"
        onsubmit={(event) => {
          event.preventDefault();
          createSet();
        }}
      >
        <label class="grid gap-1 text-sm"
          >Имя набора<input
            maxlength="200"
            required
            bind:value={setName}
            class="rounded-lg border border-border bg-background p-2"
          /></label
        ><Button type="submit">Создать набор</Button>
      </form>
      {#if !categories.sets.length}
        <p class="text-sm">Создайте набор или импортируйте JSON, чтобы добавить первое правило.</p>
      {/if}
      {#each categories.sets as set (set.id)}<div
          class="flex flex-wrap items-center gap-2 rounded-lg border border-border p-2 text-sm"
        >
          <label class="flex flex-1 items-center gap-2"
            ><input
              type="checkbox"
              checked={categories.active_set_ids.includes(set.id)}
              onchange={(event) => toggleSet(set.id, event.currentTarget.checked)}
            />{set.name} · {set.categories.length} правил</label
          ><Button type="button" size="sm" variant="outline" onclick={() => changeSet(set.id)}
            >Редактировать</Button
          ><Button type="button" size="sm" variant="outline" onclick={() => removeSet(set.id)}
            >Удалить</Button
          >
        </div>{/each}
      {#if currentSet}<div class="space-y-3 rounded-lg border border-border p-3">
          <h3 class="font-medium">{currentSet.name}</h3>
          {#if !nativeMode || snapshot}
            {#key snapshot?.profileId}
              <CategorySuggestions config={categories} profileId={snapshot?.profileId}
                onWord={(word) => {
                  const next = appendCategoryWord(pattern, word);
                  if (next.length > 500) {
                    localError = 'Выражение с этим словом будет длиннее 500 символов.';
                    return;
                  }
                  pattern = next;
                  if (!categoryName) categoryName = word;
                  localError = '';
                }} />
            {/key}
          {/if}
          {#each currentSet.categories as rule, index}<div
              class="flex flex-wrap items-center gap-2 text-sm"
            >
              <div class="min-w-0 flex-1 break-all">
                <p>{rule.name.join(' / ')}</p>
                <p class="text-xs text-muted-foreground">
                  {rule.rule.type === 'regex' ? rule.rule.regex : 'Без правила'}
                </p>
              </div>
              <Button size="sm" variant="outline" onclick={() => editRule(index)}>Изменить</Button
              ><Button size="sm" variant="outline" onclick={() => {
                changeSet(currentSet!.id);
                categoryName = rule.name.join(' / ') + ' / ';
              }}>Добавить дочернюю</Button>
              <Button size="sm" variant="outline" onclick={() => removeRule(index)}>Убрать</Button>
            </div>{/each}
          <form
            class="grid gap-2 sm:grid-cols-2"
            onsubmit={(event) => {
              event.preventDefault();
              saveRule();
            }}
          >
            <label class="grid gap-1 text-sm"
              >Путь категории через /<input
                required
                maxlength="500"
                bind:value={categoryName}
                class="rounded-lg border border-border bg-background p-2"
              /></label
            ><label class="grid gap-1 text-sm"
              >Регулярное выражение<input
                maxlength="500"
                bind:value={pattern}
                class="rounded-lg border border-border bg-background p-2"
              /></label
            ><label class="grid gap-1 text-sm">Цвет категории
              <input maxlength="200" bind:value={color} placeholder="#336699"
                class="rounded-lg border border-border bg-background p-2" />
            </label><label class="flex items-center gap-2 text-sm"
              ><input type="checkbox" bind:checked={ignoreCase} /> Без учёта регистра</label
            ><Button type="submit"
              >{editIndex === null ? 'Добавить правило' : 'Изменить правило'}</Button
            >
            <Button type="button" variant="outline" onclick={() => changeSet(currentSet!.id)}>Отменить ввод</Button>
          </form>
        </div>{/if}
      <div class="flex flex-wrap items-end gap-2">
        <label class="grid gap-1 text-sm"
          >Импорт категорий<select
            bind:value={fileMode}
            class="rounded-lg border border-border bg-background p-2"
            ><option value="replace">Заменить черновик</option><option value="merge"
              >Добавить наборы</option
            ></select
          ></label
        ><label class="grid gap-1 text-sm"
          >JSON-файл<input
            type="file"
            accept=".json,application/json"
            onchange={(event) => {
              void importCategories(event.currentTarget.files?.[0]);
              event.currentTarget.value = '';
            }}
          /></label
        ><Button
          type="button"
          variant="outline"
          onclick={() => downloadFixture('categories.json', draft, 'application/json')}
          >Экспорт черновика</Button
        >
      </div>
    {:else if views}
      {#each views as view (view.id)}<div
          class="flex flex-wrap items-center gap-2 rounded-lg border border-border p-2 text-sm"
        >
          <span class="min-w-0 flex-1 break-words">{view.name}</span>{#if snapshot && !dirty}<a
              class="text-primary underline"
              href={`/activity/@all/day/${activityDate}/view/${encodeURIComponent(view.id)}`}
              >Открыть</a
            >{/if}<Button
            size="sm"
            variant="outline"
            onclick={() => {
              editViewId = view.id;
              viewName = view.name;
              viewSearch = view.filters.search;
              viewCategory = view.filters.category;
              viewAfk = view.filters.excludeAfk;
              widgets = [...view.widgets];
            }}>Изменить</Button
          ><Button
            size="sm"
            variant="outline"
            onclick={() => {
              if (setDraft(views?.filter((item) => item.id !== view.id)) && editViewId === view.id)
                resetView();
            }}>Удалить</Button
          >
        </div>{/each}
      <form
        class="grid gap-2"
        onsubmit={(event) => {
          event.preventDefault();
          saveView();
        }}
      >
        <label class="grid gap-1 text-sm"
          >Название<input
            required
            maxlength="200"
            bind:value={viewName}
            class="rounded-lg border border-border bg-background p-2"
          /></label
        >
        <div class="grid gap-2 sm:grid-cols-2">
          <label class="grid gap-1 text-sm"
            >Поиск<input
              maxlength="200"
              bind:value={viewSearch}
              class="rounded-lg border border-border bg-background p-2"
            /></label
          ><label class="grid gap-1 text-sm"
            >Категория<input
              maxlength="200"
              bind:value={viewCategory}
              class="rounded-lg border border-border bg-background p-2"
            /></label
          >
        </div>
        <div class="flex flex-wrap gap-3 text-sm">
          {#each viewWidgets as widget}<label class="flex items-center gap-1"
              ><input
                type="checkbox"
                checked={widgets.includes(widget)}
                onchange={(event) => {
                  widgets = event.currentTarget.checked
                    ? [...widgets, widget]
                    : widgets.filter((item) => item !== widget);
                }}
              />{widgetTitles[widget]}</label
            >{/each}
        </div>
        <ol class="space-y-1">
          {#each widgets as widget, index (widget)}
            <li class="flex items-center gap-2 text-sm">
              <span class="flex-1">{index + 1}. {widgetTitles[widget]}</span>
              <Button type="button" size="sm" variant="outline" disabled={index === 0}
                aria-label={`Выше — ${widgetTitles[widget]}`} onclick={() => moveWidget(index, -1)}>↑</Button>
              <Button type="button" size="sm" variant="outline" disabled={index === widgets.length - 1}
                aria-label={`Ниже — ${widgetTitles[widget]}`} onclick={() => moveWidget(index, 1)}>↓</Button>
            </li>
          {/each}
        </ol>
        <label class="flex items-center gap-2 text-sm"
          ><input type="checkbox" bind:checked={viewAfk} /> Исключать AFK</label
        ><Button type="submit" disabled={!widgets.length}
          >{editViewId ? 'Изменить представление' : 'Добавить представление'}</Button
        >
        <Button type="button" variant="outline" onclick={resetView}>Отменить ввод</Button>
      </form>
    {:else if goals}
      {#each goals as goal (goal.id)}<div
          class="flex flex-wrap items-center gap-2 rounded-lg border border-border p-2 text-sm"
        >
          <span class="min-w-0 flex-1 break-words"
            >{goal.name} · {goal.category} · {goal.seconds / 60} мин</span
          ><Button
            variant="outline"
            size="sm"
            onclick={() => {
              editGoalId = goal.id;
              goalName = goal.name;
              goalCategory = goal.category;
              goalMinutes = goal.seconds / 60;
            }}>Изменить</Button
          ><Button
            variant="outline"
            size="sm"
            onclick={() => {
              if (setDraft(goals?.filter((item) => item.id !== goal.id)) && editGoalId === goal.id)
                resetEditors();
            }}>Удалить</Button
          >
        </div>{/each}
      <form
        class="grid items-end gap-2 sm:grid-cols-2"
        onsubmit={(event) => {
          event.preventDefault();
          saveGoal();
        }}
      >
        <label class="grid gap-1 text-sm"
          >Имя цели<input
            required
            maxlength="200"
            bind:value={goalName}
            class="rounded-lg border border-border bg-background p-2"
          /></label
        ><label class="grid gap-1 text-sm"
          >Категория<input
            required
            maxlength="200"
            bind:value={goalCategory}
            class="rounded-lg border border-border bg-background p-2"
          /></label
        ><label class="grid gap-1 text-sm"
          >Цель, минуты<input
            required
            type="number"
            min="1"
            max="44640"
            bind:value={goalMinutes}
            class="rounded-lg border border-border bg-background p-2"
          /></label
        ><Button type="submit">{editGoalId ? 'Изменить цель' : 'Добавить цель'}</Button>
      </form>
    {:else if privacy}
      <p class="text-sm text-muted-foreground">
        Укажите action (drop/redact), поле события, регулярное выражение и при необходимости
        префикс источника. Для redact обязательно непустое replacement. Окончательную проверку
        правила выполняет сервер перед сохранением.
      </p>
      <Button
        variant="outline"
        onclick={() =>
          setDraft([
            ...privacy!,
            { enabled: false, action: 'drop', field: 'title', pattern: 'example' },
          ])}>Добавить выключенное правило</Button
      >
    {:else if preferences && priority}
      <p class="text-sm">Устройства из сводки идут первыми. Остальные сохраняют взаимный порядок.</p>
      <ol class="list-inside list-decimal text-sm">
        {#each preferences.hostOrder as host (host)}<li>{host}</li>{/each}
      </ol>
    {:else if preferences}
      <div class="grid gap-3 sm:grid-cols-2">
        <label class="grid gap-1 text-sm"
          >Локаль профиля<input
            maxlength="32"
            value={preferences.locale}
            onchange={(event) => setDraft({ ...preferences, locale: event.currentTarget.value })}
            class="rounded-lg border border-border bg-background p-2"
          /></label
        ><label class="grid gap-1 text-sm"
          >Начало дня<input
            type="time"
            value={preferences.startOfDay}
            onchange={(event) =>
              setDraft({ ...preferences, startOfDay: event.currentTarget.value })}
            class="rounded-lg border border-border bg-background p-2"
          /></label
        ><label class="grid gap-1 text-sm"
          >Начало недели (0 = воскресенье)<input
            type="number"
            min="0"
            max="6"
            value={preferences.startOfWeek}
            onchange={(event) =>
              setDraft({ ...preferences, startOfWeek: event.currentTarget.valueAsNumber })}
            class="rounded-lg border border-border bg-background p-2"
          /></label
        >
      </div>
      <label class="grid gap-1 text-sm"
        >Приоритет устройств (одно имя на строку)<textarea
          rows="4"
          value={preferences.hostOrder.join('\n')}
          onchange={(event) =>
            setDraft({
              ...preferences,
              hostOrder: event.currentTarget.value
                .split(/\r?\n/)
                .map((host) => host.trim())
                .filter(Boolean),
            })}
          class="rounded-lg border border-border bg-background p-2"
        ></textarea></label
      >
      <p class="text-xs text-muted-foreground">
        Порядок устройств применяется в сводках при разрешении пересечений. Локаль и начало
        дня/недели сохраняются, но текущие диапазоны и подписи остаются UTC/ru-RU.
      </p>
    {/if}
    <label class="grid gap-1 text-sm font-medium"
      >JSON черновика<textarea
        rows="9"
        spellcheck="false"
        readonly={!!priority}
        bind:value={draft}
        oninput={resetEditors}
        class="w-full rounded-lg border border-border bg-background p-3 font-mono text-xs"
      ></textarea></label
    >
    {#if value === null}<p role="alert" class="text-sm text-red-600">
        Некорректный JSON или структура ресурса.
      </p>{/if}
    {#if oversized}<p role="alert" class="text-sm text-red-600">Запрос превышает лимит 256 КиБ. Уменьшите черновик перед сохранением.</p>{/if}
    {#if localError}<p role="alert" class="text-sm text-red-600">{localError}</p>{/if}
  </fieldset>
  {#if pending}
    <p class="text-sm" role="status">
      Есть операция с неподтверждённым результатом. Повтор использует исходный ID и профиль.
    </p>
    <div class="flex flex-wrap gap-2">
      <Button disabled={busy} onclick={() => void save()}>Повторить запрос</Button><Button
        variant="outline"
        disabled={busy}
        onclick={() => void abandonRecovery()}>Отказаться от повтора</Button
      >
    </div>
  {:else if recovery}
    <p class="text-sm" role="status">Есть незавершённая запись настроек. Для проверки и повтора с прежним ID откройте <a href="/dev#recovery" class="underline">восстановление</a>.</p>
    <Button variant="outline" disabled={busy} onclick={() => void abandonRecovery()}>Отказаться от восстановления</Button>
  {:else}
    {#if snapshot && dirty && value !== null && !oversized}<label class="flex items-center gap-2 text-sm"
        ><input type="checkbox" bind:checked={confirmed} /> {resource === 'privacy'
          ? 'Подтверждаю сохранение серверных правил приватности в выбранный профиль'
          : 'Подтверждаю запись черновика в выбранный профиль'}</label
      >{/if}
    <div class="flex flex-wrap gap-2">
      <Button
        disabled={busy || !snapshot || !dirty || value === null || oversized || !confirmed}
        onclick={() => void save()}>Сохранить в профиль</Button
      ><Button variant="outline" disabled={busy || !nativeMode} onclick={() => void refresh()}
        >Перечитать профиль</Button
      ><Button
        variant="outline"
        disabled={busy || !dirty}
        onclick={() => {
          draft = baseline;
          resetEditors();
        }}>Сбросить черновик</Button
      >
    </div>
  {/if}
</Card>
