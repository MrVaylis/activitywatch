import { describe, expect, test } from 'bun:test';
import { NativeQueryClient } from '../src/lib/api/native-query';
import { HttpApiTransport } from '../src/lib/api/http-transport';
import type { ApiRequest, ApiTransport } from '../src/lib/api/types';

const query = { timeperiods: ['2025-01-01T00:00:00Z/2025-01-02T00:00:00Z'], query: ['RETURN = [];'] };
const synthetic = { api_version: 'v1', mode: 'synthetic' };

function mockTransport(...responses: unknown[]) {
  const calls: ApiRequest[] = [];
  const transport: ApiTransport = {
    async request<T>(request: ApiRequest): Promise<T> {
      calls.push(request);
      return responses.shift() as T;
    },
  };
  return { calls, transport };
}

describe('NativeQueryClient', () => {
  test('uses the v1 envelope and array-form DSL on the synthetic backend', async () => {
    const { calls, transport } = mockTransport(synthetic, { ...synthetic, results: [[{ duration: 2 }]] });
    const signal = new AbortController().signal;
    const result = await new NativeQueryClient(transport).run(query, signal);
    expect(result).toEqual([[{ duration: 2 }]]);
    expect(calls).toEqual([
      { method: 'GET', path: '/v1/info', signal },
      { method: 'POST', path: '/v1/query', body: query, signal },
    ]);
  });

  test('queries explicitly selected read-only and durable profiles', async () => {
    for (const mode of ['read_only', 'durable']) {
      const envelope = { api_version: 'v1', mode };
      const { calls, transport } = mockTransport(envelope, { ...envelope, results: [[]] });
      await expect(new NativeQueryClient(transport).run(query, new AbortController().signal)).resolves.toEqual([[]]);
      expect(calls).toHaveLength(2);
    }
  });

  test('refuses an unknown backend mode before dispatching query', async () => {
    const { calls, transport } = mockTransport({ api_version: 'v1', mode: 'unknown' });
    await expect(new NativeQueryClient(transport).run(query, new AbortController().signal)).rejects.toMatchObject({ status: 502 });
    expect(calls).toHaveLength(1);
  });

  test('rejects an incompatible version before executing the query', async () => {
    const { calls, transport } = mockTransport({ ...synthetic, api_version: 'v2' });
    await expect(new NativeQueryClient(transport).run(query, new AbortController().signal)).rejects.toMatchObject({ status: 502 });
    expect(calls).toHaveLength(1);
  });

  test('rejects a response with a changed backend mode or malformed results', async () => {
    for (const response of [
      { ...synthetic, mode: 'read_only', results: [] },
      { ...synthetic, results: null },
      { ...synthetic, results: [] },
    ]) {
      const { transport } = mockTransport(synthetic, response);
      await expect(new NativeQueryClient(transport).run(query, new AbortController().signal)).rejects.toThrow();
    }
  });

  test('does not dispatch the query after the info request was cancelled', async () => {
    const controller = new AbortController();
    const calls: ApiRequest[] = [];
    const transport: ApiTransport = {
      async request<T>(request: ApiRequest): Promise<T> {
        calls.push(request);
        controller.abort();
        return synthetic as T;
      },
    };
    await expect(new NativeQueryClient(transport).run(query, controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
    expect(calls).toHaveLength(1);
  });

  test('uses the same-origin v1 paths and does not use browser HTTP caching', async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    const fetcher = (async (input: string | URL | Request, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      const payload = calls.length === 1 ? synthetic : { ...synthetic, results: [[]] };
      return Response.json(payload);
    }) as typeof fetch;
    const client = new NativeQueryClient(new HttpApiTransport('/api', undefined, fetcher));
    expect(await client.run(query, new AbortController().signal)).toEqual([[]]);
    expect(calls.map(({ url }) => url)).toEqual(['/api/v1/info', '/api/v1/query']);
    expect(calls.every(({ init }) => init?.cache === 'no-store' && init.credentials === 'same-origin')).toBe(true);
    expect(calls[1]?.init?.body).toBe(JSON.stringify(query));
  });
});
