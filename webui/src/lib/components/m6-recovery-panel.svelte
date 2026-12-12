<script lang="ts">
  import { onMount } from 'svelte';
  import { nativeMode } from '#lib/api/index.ts';
  import { isRecord } from '#lib/activity/m6-model.ts';
  import { M6Error, NativeM6Client, safeM6Error, validResource, type M6Resource, type M6Action, type ActionPayloads } from '#lib/api/native-m6.ts';
  import { clearRecovery, confirmStopwatch, finishRecovery, readRecovery, type RecoveryEntry, type RecoveryType } from '#lib/api/m6-recovery.ts';
  import Card from './ui/card.svelte';
  import Button from './ui/button.svelte';

  const types: RecoveryType[] = ['action:import', 'action:stopwatch', 'action:event-edit', 'setting:categories', 'setting:views', 'setting:alerts', 'setting:privacy', 'setting:preferences'];
  const client = new NativeM6Client();
  const controller = new AbortController();
  let entries = $state.raw<RecoveryEntry[]>([]);
  let selected = $state.raw<RecoveryEntry | null>(null);
  let profileId = $state<string | null>(null);
  let payload = $state('');
  let confirmed = $state(false);
  let busy = $state(false);
  let failed = $state(false);
  let message = $state('');

  function resetDraft() { selected = null; payload = ''; confirmed = false; }
  function loadEntries(id: string) {
    entries = types.map((type) => readRecovery(id, type)).filter((entry): entry is RecoveryEntry => entry !== null);
  }
  async function refresh() {
    if (busy || !nativeMode) return;
    busy = true;
    failed = false;
    message = '';
    resetDraft();
    entries = [];
    profileId = null;
    try { const id = await client.confirmedProfile(controller.signal); loadEntries(id); profileId = id; }
    catch (error) { failed = true; message = safeM6Error(error).message; }
    finally { busy = false; }
  }
  let stopwatchSource = $state('aw-stopwatch');
  async function checkStopwatch(entry: RecoveryEntry) {
    if (busy || profileId !== entry.profileId) return;
    busy = true;
    failed = false;
    message = '';
    try {
      const result = await confirmStopwatch(entry, client, controller.signal, stopwatchSource);
      if (selected === entry) resetDraft();
      loadEntries(entry.profileId);
      message = result.stored
        ? 'Сервер подтвердил операцию секундомера. Обновите список таймеров.'
        : 'Сервер подтвердил запрос. Событие отфильтровано и не сохранено.';
    } catch (error) {
      failed = true;
      const safe = safeM6Error(error);
      message = safe.status === 404
        ? 'Подтверждение не найдено. Проверьте ID источника и повторите проверку позже.'
        : safe.message;
    } finally { busy = false; }
  }
  async function replay() {
    const entry = selected;
    if (busy || !entry || !confirmed || profileId !== entry.profileId) return;
    let value: unknown;
    try { value = JSON.parse(payload); }
    catch { failed = true; message = 'Некорректный JSON операции.'; return; }
    busy = true;
    failed = false;
    message = '';
    try {
      const result = await finishRecovery(entry, value, async () => {
        if (entry.type.startsWith('setting:')) {
          const resource = entry.type.slice('setting:'.length) as M6Resource;
          if (!isRecord(value) || typeof value.expected_revision !== 'string' || !/^(?:0|[1-9]\d{0,19})$/.test(value.expected_revision) || BigInt(value.expected_revision) > 18446744073709551615n || !validResource(resource, value.value)) throw new M6Error('rejected', 'Некорректный payload настройки.');
          await client.write(resource, { requestId: entry.requestId, snapshot: { profileId: entry.profileId, revision: value.expected_revision, value: value.value }, value: value.value }, controller.signal);
          return { stored: true };
        }
        const action = entry.type.slice('action:'.length) as M6Action;
        return client.action(action, { requestId: entry.requestId, profileId: entry.profileId, payload: value as ActionPayloads[M6Action] }, controller.signal);
      });
      message = result.stored ? 'Durable-подтверждение получено для исходной операции.' : 'Запрос принят, событие отфильтровано и не сохранено.';
      resetDraft();
      loadEntries(entry.profileId);
    } catch (error) { failed = true; message = safeM6Error(error).message; }
    finally { busy = false; }
  }
  async function discard(entry: RecoveryEntry) {
    if (busy || !window.confirm('Операция могла быть зафиксирована. Удалить только локальную запись восстановления?')) return;
    busy = true;
    try { await clearRecovery(entry); resetDraft(); loadEntries(entry.profileId); failed = false; message = 'Локальная запись удалена. Проверьте фактическое состояние профиля.'; }
    catch (error) { failed = true; message = safeM6Error(error).message; }
    finally { busy = false; }
  }
  onMount(() => { if (nativeMode) void refresh(); return () => controller.abort(); });
</script>

{#if nativeMode}
  <Card class="space-y-3 p-5" id="recovery">
    <h2 class="text-xl font-semibold">Восстановление операций M6</h2>
    <p class="text-sm text-muted-foreground">Журнал хранит только ID запроса, ID профиля, тип операции и digest. Исходные события, настройки и файлы не сохраняются. Повтор возможен только для совпадающего исходного payload в том же профиле.</p>
    <Button variant="outline" disabled={busy} onclick={() => void refresh()}>Перечитать журнал текущего профиля</Button>
    {#if message}<p role={failed ? 'alert' : 'status'} class="text-sm" class:text-red-600={failed}>{message}</p>{/if}
    {#if profileId && !entries.length}<p class="text-sm">Незавершённых операций нет.</p>{/if}
    {#each entries as entry (entry.requestId)}
      <div class="flex flex-wrap items-center gap-2 rounded-lg border border-border p-3 text-sm">
        <div class="min-w-0 flex-1"><p class="font-medium">{entry.type}</p><p class="break-all font-mono text-xs">{entry.requestId}</p></div>
        {#if entry.type === 'action:stopwatch'}
          <label>Источник секундомера
            <input class="rounded-md border border-border bg-background px-2 py-1" bind:value={stopwatchSource} disabled={busy} />
          </label>
          <Button variant="outline" disabled={busy} onclick={() => void checkStopwatch(entry)}>Проверить без повтора</Button>
        {/if}
        <Button variant="outline" disabled={busy} onclick={() => { resetDraft(); selected = entry; }}>Восстановить по JSON</Button>
        <Button variant="outline" disabled={busy} onclick={() => void discard(entry)}>Удалить локальную запись</Button>
      </div>
    {/each}
    {#if selected}
      <p class="text-sm">Вставьте исходный JSON операции. Для настройки это объект с полями expected_revision и value, для действия — исходный payload. Импорт можно восстановить на странице импорта, заново выбрав тот же файл. Для запуска секундомера выберите «Проверить без повтора», чтобы получить подтверждение без ввода времени запуска.</p>
      <label class="grid gap-1 text-sm">Исходный payload (только в памяти)<textarea rows="8" autocomplete="off" spellcheck="false" bind:value={payload} oninput={() => { confirmed = false; }} disabled={busy} class="w-full rounded-lg border border-border bg-background p-3 font-mono text-xs"></textarea></label>
      <label class="flex items-center gap-2 text-sm"><input type="checkbox" bind:checked={confirmed} disabled={busy} /> Подтверждаю повтор исходной операции с прежним ID</label>
      <Button disabled={busy || !confirmed || !payload.trim()} onclick={() => void replay()}>Сверить digest и повторить</Button>
      <Button variant="outline" disabled={busy} onclick={resetDraft}>Закрыть черновик</Button>
    {/if}
  </Card>
{/if}
