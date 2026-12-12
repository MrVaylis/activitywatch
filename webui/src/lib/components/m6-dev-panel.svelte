<script lang="ts">
  import { onMount } from 'svelte';
  import { activityApi, nativeMode } from '#lib/api/index.ts';
  import { HttpApiTransport } from '#lib/api/http-transport.ts';
  import { requireNativeEnvelope } from '#lib/api/native-data.ts';
  import { safeM6Error } from '#lib/api/native-m6.ts';
  import { isRecord } from '#lib/activity/m6-model.ts';
  import Card from './ui/card.svelte';
  import Button from './ui/button.svelte';
  import { RequestState } from '#lib/api/request-state.svelte.ts';
  import M6RecoveryPanel from './m6-recovery-panel.svelte';
  type Entry = { method: string; status: number; elapsed_ms: number };
  type Diagnostic = {
    version: string;
    mode: string;
    writable: boolean;
    embedded: boolean;
    entries: Entry[];
    logError: string;
  };
  const request = new RequestState<Diagnostic>();
  const transport = new HttpApiTransport();
  function reload() {
    void request.load(async (signal) => {
      try {
        if (!nativeMode) {
          const info = await activityApi.getInfo(signal);
          return {
            version: info.version,
            mode: 'synthetic',
            writable: false,
            embedded: false,
            entries: [],
            logError: 'Диагностика engine недоступна в fixture.',
          };
        }
        const info = requireNativeEnvelope(
          await transport.request({ method: 'GET', path: '/v1/info', signal }),
        );
        const server = info.server;
        const version =
          isRecord(server) && typeof server.version === 'string' ? server.version : '—';
        let entries: Entry[] = [],
          logError = '';
        try {
          const log = requireNativeEnvelope(
            await transport.request({ method: 'GET', path: '/v1/log', signal }),
            info.mode,
          );
          if (
            !Array.isArray(log.entries) ||
            !log.entries.every(
              (e) =>
                isRecord(e) &&
                typeof e.method === 'string' &&
                ['GET', 'POST', 'PUT', 'DELETE', 'OTHER'].includes(e.method) &&
                Number.isInteger(e.status) &&
                typeof e.elapsed_ms === 'number' &&
                Number.isFinite(e.elapsed_ms) &&
                e.elapsed_ms >= 0,
            )
          )
            throw new Error('Invalid diagnostic response');
          entries = log.entries.map((e) => ({
            method: e.method,
            status: e.status,
            elapsed_ms: e.elapsed_ms,
          }));
        } catch (error) {
          if (signal.aborted) throw error;
          logError = safeM6Error(error).message;
        }
        return {
          version,
          mode: info.mode,
          writable: info.durable_writes === true,
          embedded: info.embedded_webui === true,
          entries,
          logError,
        };
      } catch (error) {
        if (signal.aborted) throw error;
        throw safeM6Error(error);
      }
    });
  }
  onMount(() => {
    reload();
    return () => request.cancel();
  });
</script>

<Card class="space-y-4 p-5">
  <div class="flex flex-wrap items-center justify-between gap-2">
    <h2 class="text-xl font-semibold">Локальный профиль и диагностика API</h2>
    <Button variant="outline" onclick={reload} disabled={request.status === 'loading'}
      >Обновить</Button
    >
  </div>
  {#if request.status === 'loading' || request.status === 'idle'}<p role="status">Загрузка…</p>
  {:else if request.status === 'error'}<p role="alert" class="text-sm text-red-600">
      {request.error}
    </p>
  {:else if request.data}
    <dl class="grid gap-3 text-sm sm:grid-cols-2">
      <div>
        <dt class="text-muted-foreground">Версия</dt>
        <dd>{request.data.version}</dd>
      </div>
      <div>
        <dt class="text-muted-foreground">Режим</dt>
        <dd>{request.data.mode}</dd>
      </div>
      <div>
        <dt class="text-muted-foreground">Durable writes</dt>
        <dd>{request.data.writable ? 'Доступны' : 'Недоступны'}</dd>
      </div>
      <div>
        <dt class="text-muted-foreground">Встроенный WebUI</dt>
        <dd>{request.data.embedded ? 'Да' : 'Нет'}</dd>
      </div>
    </dl>
    <h3 class="font-semibold">Диагностика запросов</h3>
    {#if request.data.logError}<p role="status" class="text-sm text-muted-foreground">
        {request.data.logError}
      </p>
    {:else if request.data.entries.length === 0}<p class="text-sm text-muted-foreground">
        Записей пока нет.
      </p>
    {:else}<div class="max-h-96 overflow-auto">
        <table class="w-full text-left text-sm">
          <thead
            ><tr><th scope="col">Метод</th><th scope="col">Статус</th><th scope="col">мс</th></tr
            ></thead
          ><tbody
            >{#each request.data.entries as entry}<tr class="border-b border-border"
                ><td class="py-2">{entry.method}</td><td>{entry.status}</td><td
                  >{entry.elapsed_ms}</td
                ></tr
              >{/each}</tbody
          >
        </table>
      </div>{/if}
  {/if}
  <p class="text-xs text-muted-foreground">
    Без URL, параметров запросов, содержимого событий и идентификатора профиля. Данные не
    отправляются наружу.
  </p>
</Card>
<M6RecoveryPanel />
