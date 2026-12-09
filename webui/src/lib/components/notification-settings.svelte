<script lang="ts">
  import { onMount } from 'svelte';
  import Card from '#lib/components/ui/card.svelte';
  import { nativeMode } from '#lib/api/index.ts';
  import { NativeNotificationClient, type ProfileSetting, type SettingOperation } from '#lib/api/native-appearance.ts';

  const client = new NativeNotificationClient();
  const controller = new AbortController();
  let profile = $state<ProfileSetting<boolean> | null>(null);
  let pending = $state<SettingOperation<boolean> | null>(null);
  let busy = $state(false);
  let message = $state('');
  let failed = $state(false);

  async function refresh() {
    if (busy) return;
    busy = true;
    failed = false;
    message = '';
    try { profile = await client.read(controller.signal); }
    catch { profile = null; failed = true; message = 'Не удалось прочитать профиль.'; }
    finally { busy = false; }
  }

  async function save(value: boolean) {
    if (busy || profile?.mode !== 'durable' || !profile.profileId) return;
    if (pending && pending.profileId !== profile.profileId) {
      failed = true;
      message = 'Профиль изменился. Вернитесь к исходному профилю или отмените повтор.';
      return;
    }
    const operation = pending ?? { requestId: crypto.randomUUID(), profileId: profile.profileId, value };
    pending = operation;
    busy = true;
    failed = false;
    message = '';
    try {
      await client.write(operation, controller.signal);
      pending = null;
      message = 'Изменение подтверждено.';
      try { profile = await client.read(controller.signal); }
      catch { profile = null; failed = true; message += ' Не удалось перечитать профиль.'; }
    } catch { failed = true; message = 'Подтверждение не получено. Повтор возможен только для исходного профиля.'; }
    finally { busy = false; }
  }

  onMount(() => {
    if (nativeMode) void refresh();
    return () => controller.abort();
  });
</script>

<Card class="space-y-4 p-4 sm:p-6">
  <div>
    <h2 class="text-base font-semibold">Локальные уведомления</h2>
    <p class="mt-1 text-sm text-muted-foreground">Разрешение на ручные уведомления aw-notify для выбранного профиля. Автоматическое расписание этой настройкой не запускается.</p>
  </div>
  {#if !nativeMode}
    <p class="text-sm text-muted-foreground">Настройка доступна в native WebUI.</p>
  {:else}
    {#if busy}<p class="text-sm" role="status">Обращение к профилю…</p>{/if}
    {#if profile}
      <p class="text-sm">Уведомления: {profile.value === true ? 'разрешены' : 'выключены'}.</p>
      {#if profile.mode !== 'durable'}<p class="text-sm text-muted-foreground">Профиль не допускает запись.</p>{/if}
    {/if}
    <div class="flex flex-wrap gap-2">
      <button type="button" class="rounded-lg border border-border px-3 py-2 text-sm disabled:opacity-50" disabled={busy} onclick={() => void refresh()}>Обновить</button>
      {#if pending}
        <button type="button" class="rounded-lg border border-border px-3 py-2 text-sm disabled:opacity-50" disabled={busy || profile?.mode !== 'durable'} onclick={() => void save(pending?.value === true)}>Повторить запрос</button>
        <button type="button" class="rounded-lg border border-border px-3 py-2 text-sm disabled:opacity-50" disabled={busy} onclick={() => { pending = null; message = 'Повтор отменён. Обновите профиль для проверки результата.'; }}>Отказаться от повторной отправки</button>
      {:else if profile?.mode === 'durable'}
        <button type="button" class="rounded-lg bg-primary px-3 py-2 text-sm text-primary-foreground disabled:opacity-50" disabled={busy || profile.value === true} onclick={() => void save(true)}>Разрешить уведомления</button>
        <button type="button" class="rounded-lg border border-border px-3 py-2 text-sm disabled:opacity-50" disabled={busy || profile.value !== true} onclick={() => void save(false)}>Выключить уведомления</button>
      {/if}
    </div>
    {#if message}<p class="text-sm" class:text-red-600={failed} role={failed ? 'alert' : 'status'}>{message}</p>{/if}
  {/if}
</Card>
