import { describe, expect, test } from 'bun:test';
import { NativeReadClient } from '../src/lib/api/native-data';
import type { ApiRequest, ApiTransport } from '../src/lib/api/types';

const envelope = { api_version: 'v1', mode: 'durable' };
const event = (id: number) => ({ id, timestamp: '2025-01-01T00:00:00Z', duration: 5, data: { app: 'synthetic' } });
function mock(...responses: unknown[]) {
  const calls: ApiRequest[] = [];
  const transport: ApiTransport = {
    async request<T>(request: ApiRequest): Promise<T> {
      calls.push(request);
      return responses.shift() as T;
    },
  };
  return { client: new NativeReadClient(transport), calls };
}

describe('NativeReadClient', () => {
  test('reads and preserves actual bucket metadata without fixtures', async () => {
    const bucket = { id: 'real', type: 'currentwindow', client: 'test', hostname: 'local', created: null, data: {}, metadata: { start: null } };
    const { client, calls } = mock({ ...envelope, buckets: { real: bucket } });
    expect(await client.getBuckets()).toEqual({ real: { ...bucket, name: 'real', last_updated: undefined } });
    expect(calls[0]?.path).toBe('/v1/buckets');
  });

  test('follows opaque cursors with the same encoded bucket and range', async () => {
    const { client, calls } = mock(
      { ...envelope, events: [event(1)], next_cursor: '9:10:1' },
      { ...envelope, events: [event(2)], next_cursor: null },
    );
    const start = '2025-01-01T00:00:00Z';
    expect(await client.getEvents('my bucket', { start })).toEqual([event(1), event(2)]);
    expect(calls.map((call) => call.path)).toEqual([
      '/v1/buckets/my%20bucket/events?limit=100&start=2025-01-01T00%3A00%3A00Z',
      '/v1/buckets/my%20bucket/events?limit=100&start=2025-01-01T00%3A00%3A00Z&cursor=9%3A10%3A1',
    ]);
  });

  test('fails closed on mode drift, repeated cursor, duplicate IDs and invalid pages', async () => {
    for (const second of [
      { ...envelope, mode: 'synthetic', events: [event(2)], next_cursor: null },
      { ...envelope, events: [event(2)], next_cursor: 'a' },
      { ...envelope, events: [event(1)], next_cursor: null },
      { ...envelope, events: [], next_cursor: 'b' },
    ]) {
      const { client } = mock({ ...envelope, events: [event(1)], next_cursor: 'a' }, second);
      await expect(client.getEvents('bucket')).rejects.toThrow();
    }
  });

  test('honors explicit preview limit and cancellation', async () => {
    const { client, calls } = mock({ ...envelope, events: [event(1)], next_cursor: 'a' });
    expect(await client.getEvents('bucket', { limit: 1 })).toEqual([event(1)]);
    expect(calls).toHaveLength(1);
    const controller = new AbortController();
    controller.abort();
    await expect(client.getEvents('bucket', {}, controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
    expect(calls).toHaveLength(1);
  });
});
