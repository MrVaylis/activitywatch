<script lang="ts">
  import { getContext, onMount } from 'svelte';
  import { Monitor, Moon, Sun } from '@lucide/svelte';
  import Card from '#lib/components/ui/card.svelte';
  import { themeContextKey, type ThemePreference, type ThemeSettings } from '#lib/theme.ts';
  import { nativeMode } from '#lib/api/index.ts';
  import { NativeAppearanceClient, type AppearanceOperation, type ProfileAppearance } from '#lib/api/native-appearance.ts';

  const theme = getContext<ThemeSettings>(themeContextKey);
  const options = [
    { value: 'system', label: 'Системная', description: 'Следует настройкам устройства', icon: Monitor },
    { value: 'light', label: 'Светлая', description: 'Светлый фон и контрастный текст', icon: Sun },
    { value: 'dark', label: 'Тёмная', description: 'Тёмный фон и светлый текст', icon: Moon },
  ] satisfies { value: ThemePreference; label: string; description: string; icon: typeof Sun }[];

  const nativeClient = new NativeAppearanceClient();
  const controller = new AbortController();
  let profile = $state<ProfileAppearance | null>(null);
  let pending = $state<AppearanceOperation | null>(null);
  let busy = $state(false);
  let message = $state('');
  let failure = $state(false);

  async function refresh(): Promise<void> {
    if (busy) return;
    busy = true;
    message = '';
    failure = false;
    try {
      profile = await nativeClient.read(controller.signal);
    } catch {
      if (!controller.signal.aborted) { profile = null; failure = true; message = 'Не удалось прочитать настройку профиля.'; }
    } finally { busy = false; }
  }

  async function submit(value: ThemePreference | null): Promise<void> {
    if (busy || profile?.mode !== 'durable' || !profile.profileId) return;
    if (pending && pending.profileId !== profile.profileId) {
      failure = true;
      message = 'Профиль изменился. Вернитесь к исходному профилю или откажитесь от повтора.';
      return;
    }
    const operation = pending ?? { requestId: crypto.randomUUID(), profileId: profile.profileId, value };
    pending = operation;
    busy = true;
    message = '';
    failure = false;
    try {
      await nativeClient.write(operation, controller.signal);
      pending = null;
      message = operation.value === null ? 'Удаление подтверждено.' : 'Сохранение подтверждено.';
      try { profile = await nativeClient.read(controller.signal); }
      catch { profile = null; message += ' Не удалось перечитать профиль.'; failure = true; }
    } catch {
      if (!controller.signal.aborted) { failure = true; message = 'Подтверждение не получено. Перед повтором убедитесь, что открыт тот же профиль.'; }
    } finally { busy = false; }
  }

  onMount(() => {
    if (nativeMode) void refresh();
    return () => controller.abort();
  });
</script>

<Card class="p-4 sm:p-6">
  <fieldset class="min-w-0">
    <legend class="text-base font-semibold">Цветовая тема</legend>
    <p class="mt-1 text-sm text-muted-foreground">
      Настройка применяется сразу и сохраняется в этом браузере, если хранилище доступно.
    </p>
    <div class="mt-4 grid gap-3 md:grid-cols-3">
      {#each options as option (option.value)}
        {@const Icon = option.icon}
        <label
          class="flex min-w-0 cursor-pointer items-start gap-3 rounded-xl border border-border p-3 motion-safe:transition-colors motion-safe:duration-100 hover:bg-accent/50 has-[:checked]:border-primary has-[:checked]:bg-primary/5"
        >
          <input
            type="radio"
            name="workspace-theme"
            value={option.value}
            checked={theme.preference === option.value}
            onchange={() => theme.setPreference(option.value)}
            class="mt-1 size-4 shrink-0 accent-primary"
          />
          <Icon size={20} class="shrink-0 text-muted-foreground" aria-hidden="true" />
          <span class="min-w-0">
            <span class="block text-sm font-semibold">{option.label}</span>
            <span class="mt-1 block text-xs leading-5 text-muted-foreground">{option.description}</span>
          </span>
        </label>
      {/each}
    </div>
    <p class="mt-4 text-xs text-muted-foreground" aria-live="polite">
      Активная тема: {theme.effective === 'dark' ? 'тёмная' : 'светлая'}.
    </p>
  </fieldset>
</Card>

{#if nativeMode}
  <Card class="mt-4 space-y-3 p-4 sm:p-6">
    <h2 class="text-base font-semibold">Тема локального профиля</h2>
    <p class="text-sm text-muted-foreground">Выберите тему выше и сохраните её в текущем профиле. Настройка браузера остаётся отдельной.</p>
    {#if busy}<p class="text-sm" role="status">Обращение к профилю…</p>{/if}
    {#if profile}
      <p class="text-sm">Сохранённая тема: {profile.value === null ? 'не задана' : options.find(option => option.value === profile?.value)?.label}.</p>
      {#if profile.mode !== 'durable'}<p class="text-sm text-muted-foreground">Этот профиль не допускает запись.</p>{/if}
    {/if}
    <div class="flex flex-wrap gap-2">
      <button type="button" class="rounded-lg border border-border px-3 py-2 text-sm disabled:opacity-50" disabled={busy} onclick={() => void refresh()}>Обновить</button>
      {#if profile?.value}
        <button type="button" class="rounded-lg border border-border px-3 py-2 text-sm disabled:opacity-50" disabled={busy} onclick={() => { if (profile?.value) theme.setPreference(profile.value); }}>Применить из профиля</button>
      {/if}
      {#if profile?.mode === 'durable'}
        {#if pending}
          <button type="button" class="rounded-lg border border-border px-3 py-2 text-sm disabled:opacity-50" disabled={busy} onclick={() => void submit(pending?.value ?? null)}>Повторить запрос</button>
          <button type="button" class="rounded-lg border border-border px-3 py-2 text-sm disabled:opacity-50" disabled={busy} onclick={() => { pending = null; message = 'Повтор отменён. Обновите профиль для проверки результата.'; }}>Отказаться от повторной отправки</button>
        {:else}
          <button type="button" class="rounded-lg bg-primary px-3 py-2 text-sm text-primary-foreground disabled:opacity-50" disabled={busy} onclick={() => void submit(theme.preference)}>Сохранить в профиле</button>
          <button type="button" class="rounded-lg border border-border px-3 py-2 text-sm disabled:opacity-50" disabled={busy || profile.value === null} onclick={() => void submit(null)}>Удалить настройку профиля</button>
        {/if}
      {/if}
    </div>
    {#if message}<p class="text-sm" class:text-red-600={failure} role={failure ? 'alert' : 'status'}>{message}</p>{/if}
  </Card>
{/if}
