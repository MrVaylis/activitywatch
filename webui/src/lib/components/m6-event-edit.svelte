<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { nativeMode } from '#lib/api/index.ts';
  import { M6ActionState } from '#lib/api/m6-action-state.svelte.ts';
  import { parseEventDraft } from '#lib/activity/m6-model.ts';
  import type { EventRow } from '#lib/activity/model.ts';
  import Button from './ui/button.svelte';
  import ActionStatus from './m6-action-status.svelte';
  let { row, onSaved }: { row: EventRow; onSaved: () => void } = $props();
  const action = new M6ActionState('event-edit');
  const original = untrack(() =>
    JSON.stringify(
      { timestamp: row.event.timestamp, duration: row.event.duration, duration_ns: row.event.duration_ns, data: row.event.data },
      null,
      2,
    ),
  );
  let draft = $state(original);
  let confirmed = $state(false);
  let validation = $derived.by(() => {
    try {
      return { event: parseEventDraft(draft), error: '' };
    } catch (error) {
      return {
        event: null,
        error: error instanceof Error ? error.message : 'Некорректное событие.',
      };
    }
  });
  onMount(() => {
    if (nativeMode && row.event.profile_id && row.event.id_str && row.event.duration_ns) void action.check(row.event.profile_id);
    return () => action.dispose();
  });
  async function submit() {
    if (!row.event.id_str || !row.event.profile_id || row.event.profile_id !== action.profileId || action.recovery || !validation.event || !confirmed) return;
    if (
      await action.run({
        bucket_id: row.bucket.id,
        event_id: row.event.id_str,
        expected_event: row.event,
        event: validation.event,
      })
    )
      onSaved();
  }
  async function retry() {
    if (await action.retry()) onSaved();
  }
</script>

<div class="space-y-3 border-t border-border pt-3">
  <h3 class="font-semibold">Редактирование исходного события</h3>
  <label class="grid gap-1 text-sm"
    >JSON события<textarea
      rows="8"
      bind:value={draft}
      oninput={() => (confirmed = false)}
      disabled={action.busy || !!action.pending}
      spellcheck="false"
      class="w-full rounded-lg border border-border bg-background p-3 font-mono text-xs"
    ></textarea></label
  >
  {#if validation.error}<p role="alert" class="text-sm text-red-600">{validation.error}</p>{/if}
  {#if row.event.id === undefined}<p class="text-sm">
      Событие не имеет ID для адресного изменения.
    </p>{/if}
  {#if action.profileId && !action.pending && row.event.id !== undefined}<label
      class="flex items-center gap-2 text-sm"
      ><input type="checkbox" bind:checked={confirmed} /> Подтверждаю изменение исходного события</label
    >{/if}
  <div class="flex flex-wrap gap-2">
    <Button
      disabled={action.busy ||
        !!action.pending ||
        !!action.recovery ||
        !action.profileId ||
        row.event.id === undefined ||
        !validation.event ||
        draft === original ||
        !confirmed}
      onclick={() => void submit()}>Сохранить</Button
    ><Button
      variant="outline"
      disabled={action.busy || !!action.pending}
      onclick={() => {
        draft = original;
        confirmed = false;
      }}>Сбросить</Button
    >
  </div>
  <ActionStatus
    busy={action.busy}
    ready={!!action.profileId}
    pending={!!action.pending}
    recovery={!!action.recovery}
    message={action.message}
    failed={action.failed}
    onCheck={() => { if (row.event.profile_id) void action.check(row.event.profile_id); }}
    onRetry={() => void retry()}
    onAbandon={() => {
      void action.abandon();
      confirmed = false;
    }}
  />
</div>
