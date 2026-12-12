import { describe, expect, test } from 'bun:test';
import { NativeQueryClient, NativeQueryContextChangedError, type NativeQueryContext } from '../src/lib/api/native-query';
import { ApiError } from '../src/lib/api/errors';
import { HttpApiTransport } from '../src/lib/api/http-transport';
import type { ApiRequest, ApiTransport } from '../src/lib/api/types';
import { displayValue, resultCell, resultColumns, resultCsv, resultRows } from '../src/lib/components/query-explorer-model';

const query = { timeperiods: ['2025-01-01T00:00:00Z/2025-01-01T23:59:59.999999999Z'], query: ['RETURN = [];'] };
const synthetic = { api_version: 'v1', mode: 'synthetic' };
const readOnly = { api_version: 'v1', mode: 'read_only' };
const profileId = 'a'.repeat(32);
const durable = { api_version: 'v1', mode: 'durable', profile_id: profileId };
const durableContext: NativeQueryContext = { mode: 'durable', profileId };

function mockTransport(...responses: unknown[]) {
  const calls: ApiRequest[] = [];
  const transport: ApiTransport = {
    async request<T>(request: ApiRequest): Promise<T> {
      calls.push(request);
      const response = responses.shift();
      if (response instanceof Error) throw response;
      return response as T;
    },
  };
  return { calls, transport };
}

describe('NativeQueryClient', () => {
  test('uses the v1 envelope and array-form DSL on the profile-bound durable backend', async () => {
    const { calls, transport } = mockTransport(durable, { ...durable, results: [[{ duration: 2 }]] });
    const signal = new AbortController().signal;
    const result = await new NativeQueryClient(transport).run(query, signal, durableContext);
    expect(result).toEqual([[{ duration: 2 }]]);
    const boundedSignal = calls[0]?.signal;
    expect(boundedSignal).not.toBe(signal);
    expect(calls).toEqual([
      { method: 'GET', path: '/v1/info', signal: boundedSignal },
      { method: 'POST', path: '/v1/profile-bound/query', body: query, signal: boundedSignal, profileId, preserveLargeIntegers: true },
    ]);
  });

  test('identifies only the supported durable mode and validates profile IDs', async () => {
    const { calls, transport } = mockTransport(durable);
    await expect(new NativeQueryClient(transport).context(new AbortController().signal)).resolves.toEqual(durableContext);
    expect(calls).toHaveLength(1);
    for (const id of [undefined, null, '', 'A'.repeat(32), 'a'.repeat(31)]) {
      const { transport } = mockTransport({ ...durable, profile_id: id });
      await expect(new NativeQueryClient(transport).context(new AbortController().signal)).rejects.toMatchObject({ status: 502 });
    }
  });

  test('refuses initial synthetic or read-only sources, even with a profile ID', async () => {
    for (const envelope of [synthetic, readOnly, { ...synthetic, profile_id: profileId }, { ...readOnly, profile_id: profileId }]) {
      const { calls, transport } = mockTransport(envelope);
      await expect(new NativeQueryClient(transport).context(new AbortController().signal)).rejects.toMatchObject({
        status: 409,
        message: 'Query Explorer недоступен в режиме ' + envelope.mode + ': engine не предоставляет привязку запроса к источнику.',
      });
      expect(calls.map(({ method, path }) => ({ method, path }))).toEqual([{ method: 'GET', path: '/v1/info' }]);
    }
  });

  test('rejects obsolete or malformed execution contexts before any transport request', async () => {
    for (const expected of [
      { mode: 'synthetic', profileId: null },
      { mode: 'read_only', profileId: null },
      { mode: 'synthetic', profileId },
      { mode: 'read_only', profileId },
      { mode: 'durable', profileId: null },
      { mode: 'durable', profileId: 'invalid' },
    ]) {
      const { calls, transport } = mockTransport(durable);
      await expect(new NativeQueryClient(transport).run(query, new AbortController().signal, expected as NativeQueryContext))
        .rejects.toMatchObject({ status: 409 });
      expect(calls).toHaveLength(0);
    }
  });

  test('binds a saved-query execution to the same durable profile', async () => {
    // В QueryResponse engine нет profile_id; привязку проверяет серверный middleware.
    const { calls, transport } = mockTransport(durable, { api_version: 'v1', mode: 'durable', results: [[]] });
    const signal = new AbortController().signal;
    await expect(new NativeQueryClient(transport).run(query, signal, durableContext)).resolves.toEqual([[]]);
    expect(calls[1]).toEqual({
      method: 'POST', path: '/v1/profile-bound/query', body: query, signal: calls[0]?.signal, profileId, preserveLargeIntegers: true,
    });
  });

  test('preserves adjacent i64 IDs in the table, JSON preview and CSV on both bound routes', async () => {
    const raw = '{"api_version":"v1","mode":"durable","results":[[{"id":9007199254740992},{"id":9007199254740993}]]}';
    for (const attached of [false, true]) {
      const fetcher = (async (_input: unknown, init?: RequestInit) => new Response(
        init?.method === 'GET' ? JSON.stringify(durable) : raw,
        { headers: { 'Content-Type': 'application/json', 'X-AW-Product-Version': '1.0' } },
      )) as typeof fetch;
      const transport = new HttpApiTransport('/api', undefined, fetcher, attached ? profileId : undefined, attached ? '1.0' : undefined);
      const result = await new NativeQueryClient(transport).run(query, new AbortController().signal, durableContext);
      const rows = resultRows(result);
      expect(rows.map((row) => displayValue(resultCell(row, 'id')))).toEqual(['9007199254740992', '9007199254740993']);
      expect(JSON.stringify(result, null, 2)).toContain('"id": "9007199254740993"');
      expect(resultCsv(rows, resultColumns(rows))).toBe('"id"\r\n"9007199254740992"\r\n"9007199254740993"');
    }
  });

  test('preserves projected and nested i64 limits without rewriting strings, safe integers or floats', async () => {
    const label = 'quoted "id": 9007199254740993 and \\9223372036854775807';
    const raw = '{"api_version":"v1","mode":"durable","results":[[' +
      '-9223372036854775808,{"alias":9223372036854775807,"data":{"id":-9007199254740992}},' +
      '9007199254740991,-9007199254740991,0.12345678901234567,9007199254740993e-16,' + JSON.stringify(label) + ']]}';
    const fetcher = (async (_input: unknown, init?: RequestInit) => init?.method === 'GET'
      ? Response.json(durable) : new Response(raw, { headers: { 'Content-Type': 'application/json' } })) as typeof fetch;
    const client = new NativeQueryClient(new HttpApiTransport('/api', undefined, fetcher));
    expect(await client.run(query, new AbortController().signal, durableContext)).toEqual([[
      '-9223372036854775808', { alias: '9223372036854775807', data: { id: '-9007199254740992' } },
      Number.MAX_SAFE_INTEGER, Number.MIN_SAFE_INTEGER, 0.12345678901234567, 9007199254740993e-16, label,
    ]]);
  });

  test('rejects a switched profile before executing a saved query', async () => {
    const { calls, transport } = mockTransport({ ...durable, profile_id: 'b'.repeat(32) });
    await expect(new NativeQueryClient(transport).run(query, new AbortController().signal, durableContext))
      .rejects.toBeInstanceOf(NativeQueryContextChangedError);
    expect(calls).toHaveLength(1);
  });

  test('fails closed without context, with invalid durable identity, or after a mode switch', async () => {
    const signal = new AbortController().signal;
    const absent = mockTransport();
    await expect(new NativeQueryClient(absent.transport).run(query, signal, undefined as unknown as NativeQueryContext))
      .rejects.toMatchObject({ status: 409 });
    expect(absent.calls).toHaveLength(0);
    const invalid = mockTransport({ ...durable, profile_id: null });
    await expect(new NativeQueryClient(invalid.transport).run(query, signal, durableContext)).rejects.toMatchObject({ status: 502 });
    expect(invalid.calls).toHaveLength(1);
    for (const envelope of [synthetic, readOnly, { ...synthetic, profile_id: profileId }, { ...readOnly, profile_id: profileId }]) {
      const { calls, transport } = mockTransport(envelope);
      await expect(new NativeQueryClient(transport).run(query, signal, durableContext))
        .rejects.toBeInstanceOf(NativeQueryContextChangedError);
      expect(calls).toHaveLength(1);
    }
  });

  test('refuses an unknown backend mode before dispatching query', async () => {
    const { calls, transport } = mockTransport({ api_version: 'v1', mode: 'unknown' });
    await expect(new NativeQueryClient(transport).run(query, new AbortController().signal, durableContext)).rejects.toMatchObject({ status: 502 });
    expect(calls).toHaveLength(1);
  });

  test('rejects an incompatible version before executing the query', async () => {
    const { calls, transport } = mockTransport({ ...durable, api_version: 'v2' });
    await expect(new NativeQueryClient(transport).run(query, new AbortController().signal, durableContext)).rejects.toMatchObject({ status: 502 });
    expect(calls).toHaveLength(1);
  });

  test('rejects a response with a changed backend mode or malformed results', async () => {
    for (const response of [
      { ...durable, mode: 'read_only', results: [[]] },
      { ...durable, results: null },
      { ...durable, results: [] },
    ]) {
      const { transport } = mockTransport(durable, response);
      await expect(new NativeQueryClient(transport).run(query, new AbortController().signal, durableContext)).rejects.toThrow();
    }
  });

  test('reports a profile or mode mismatch from the POST without publishing results', async () => {
    const otherProfile = mockTransport(durable, { ...durable, profile_id: 'b'.repeat(32), results: [[42]] });
    await expect(new NativeQueryClient(otherProfile.transport).run(query, new AbortController().signal, durableContext))
      .rejects.toBeInstanceOf(NativeQueryContextChangedError);
    const switched = mockTransport(durable, { ...synthetic, results: [[]] });
    await expect(new NativeQueryClient(switched.transport).run(query, new AbortController().signal, durableContext))
      .rejects.toBeInstanceOf(NativeQueryContextChangedError);
    const rejected = mockTransport(durable, new ApiError(409, '{"api_version":"v1","error":{"code":"profile_mismatch"}}'));
    await expect(new NativeQueryClient(rejected.transport).run(query, new AbortController().signal, durableContext))
      .rejects.toBeInstanceOf(NativeQueryContextChangedError);
  });

  test('maps known v1 error codes without reflecting arbitrary response content', async () => {
    const privateText = 'unexpected response details';
    const invalid = mockTransport(durable, new ApiError(422, JSON.stringify({
      api_version: 'v1', error: { code: 'invalid_query', message: privateText },
    })));
    await expect(new NativeQueryClient(invalid.transport).run(query, new AbortController().signal, durableContext))
      .rejects.toMatchObject({ status: 422, message: 'Engine отклонил запрос (invalid_query). Проверьте синтаксис, типы DSL и имена бакетов.' });
    const known = mockTransport(durable, new ApiError(500, JSON.stringify({
      api_version: 'v1', error: { code: 'response_too_large', message: privateText },
    })));
    await expect(new NativeQueryClient(known.transport).run(query, new AbortController().signal, durableContext))
      .rejects.toMatchObject({ status: 500, message: 'Результат превышает лимит engine. Уменьшите диапазон или объём результата.' });
    for (const message of [privateText, JSON.stringify({ api_version: 'v1', error: { code: 'constructor', message: privateText } })]) {
      const { transport } = mockTransport(new ApiError(502, message));
      await expect(new NativeQueryClient(transport).context(new AbortController().signal))
        .rejects.toMatchObject({ status: 502, message: 'Запрос к engine завершился ошибкой (HTTP 502).' });
    }
    const offline = mockTransport(new TypeError(privateText));
    await expect(new NativeQueryClient(offline.transport).context(new AbortController().signal))
      .rejects.toMatchObject({ status: 503, message: 'Не удалось получить ответ от engine.' });
  });

  test('does not dispatch the query after the info request was cancelled', async () => {
    const controller = new AbortController();
    const calls: ApiRequest[] = [];
    const transport: ApiTransport = {
      async request<T>(request: ApiRequest): Promise<T> {
        calls.push(request);
        controller.abort();
        return durable as T;
      },
    };
    await expect(new NativeQueryClient(transport).run(query, controller.signal, durableContext)).rejects.toMatchObject({ name: 'AbortError' });
    expect(calls).toHaveLength(1);
    expect(calls[0]?.signal.aborted).toBe(true);
  });

  test('cancels the client wait during POST even when the transport does not settle', async () => {
    const controller = new AbortController();
    const calls: ApiRequest[] = [];
    let postStarted!: () => void;
    const started = new Promise<void>((resolve) => { postStarted = resolve; });
    const transport: ApiTransport = {
      async request<T>(request: ApiRequest): Promise<T> {
        calls.push(request);
        if (request.method === 'GET') return durable as T;
        postStarted();
        return new Promise<T>(() => {});
      },
    };
    const pending = new NativeQueryClient(transport).run(query, controller.signal, durableContext);
    await started;
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    expect(calls[1]?.signal.aborted).toBe(true);
  });

  test('bounds a stalled info or POST request and distinguishes timeout from cancellation', async () => {
    for (const stallAt of ['GET', 'POST']) {
      const calls: ApiRequest[] = [];
      const transport: ApiTransport = {
        async request<T>(request: ApiRequest): Promise<T> {
          calls.push(request);
          if (request.method === stallAt) return new Promise<T>(() => {});
          return durable as T;
        },
      };
      const client = new NativeQueryClient(transport, 20);
      await expect(client.run(query, new AbortController().signal, durableContext))
        .rejects.toMatchObject({ status: 504, name: 'ApiError', message: 'Истекло время ожидания ответа на клиенте.' });
      expect(calls).toHaveLength(stallAt === 'GET' ? 1 : 2);
      expect(calls.at(-1)?.signal.aborted).toBe(true);
    }
  });

  test('uses the same-origin v1 paths and does not use browser HTTP caching', async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    const fetcher = (async (input: string | URL | Request, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      const payload = calls.length === 1 ? durable : { ...durable, results: [[]] };
      return Response.json(payload);
    }) as typeof fetch;
    const client = new NativeQueryClient(new HttpApiTransport('/api', undefined, fetcher));
    expect(await client.run(query, new AbortController().signal, durableContext)).toEqual([[]]);
    expect(calls.map(({ url }) => url)).toEqual(['/api/v1/info', '/api/v1/profile-bound/query']);
    expect(calls.every(({ init }) => init?.cache === 'no-store' && init.credentials === 'same-origin')).toBe(true);
    expect(calls[1]?.init?.body).toBe(JSON.stringify(query));
  });

  test('sends the durable profile header on the profile-bound POST', async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    const fetcher = (async (input: string | URL | Request, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      return Response.json(calls.length === 1 ? durable : { api_version: 'v1', mode: 'durable', results: [[]] });
    }) as typeof fetch;
    const client = new NativeQueryClient(new HttpApiTransport('/api', undefined, fetcher));
    expect(await client.run(query, new AbortController().signal, durableContext)).toEqual([[]]);
    expect(calls.map(({ url }) => url)).toEqual(['/api/v1/info', '/api/v1/profile-bound/query']);
    expect(new Headers(calls[1]?.init?.headers).get('X-AW-Profile-Id')).toBe(profileId);
  });
});
