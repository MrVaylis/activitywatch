<script lang="ts">
  import { nativeMode } from '#lib/api/index.ts';
  import Button from './ui/button.svelte';
  let {
    busy,
    ready,
    pending,
    recovery = false,
    message,
    failed,
    onCheck,
    onRetry,
    onAbandon,
  }: {
    busy: boolean;
    ready: boolean;
    pending: boolean;
    recovery?: boolean;
    message: string;
    failed: boolean;
    onCheck: () => void;
    onRetry: () => void;
    onAbandon: () => void;
  } = $props();
</script>

{#if !nativeMode}
  <p class="text-sm text-muted-foreground" role="status">
    Демонстрационный режим. Изменения в профиль не записываются.
  </p>
{:else}
  {#if busy}<p class="text-sm" role="status">Обращение к профилю…</p>{/if}
  {#if message}<p role={failed ? 'alert' : 'status'} class="text-sm" class:text-red-600={failed}>
      {message}
    </p>{/if}
  {#if pending}
    <p class="text-sm" role="status">Повтор использует исходные данные, профиль и ID запроса.</p>
    <div class="flex flex-wrap gap-2">
      <Button variant="outline" disabled={busy} onclick={onRetry}>Повторить запрос</Button><Button
        variant="outline"
        disabled={busy}
        onclick={onAbandon}>Отказаться от повтора</Button
      >
    </div>
  {:else if recovery}
    <p class="text-sm" role="status">Есть незавершённая операция в локальном журнале. Повторите исходную операцию с тем же ID в разделе <a href="/dev#recovery" class="underline">восстановления</a>.</p>
    <Button variant="outline" disabled={busy} onclick={onAbandon}>Отказаться от восстановления</Button>
  {:else if !ready}
    <p class="text-xs text-muted-foreground">Запись требует подтверждённой поддержки API v1 M6.</p>
    <Button variant="outline" disabled={busy} onclick={onCheck}>Проверить поддержку API</Button>
  {/if}
{/if}
