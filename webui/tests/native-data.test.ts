import { describe, expect, test } from 'bun:test';
import { NativeReadClient } from '../src/lib/api/native-data';
import { loadDataset } from '../src/lib/activity/dataset';
import type { ApiRequest, ApiTransport } from '../src/lib/api/types';

const envelope = { api_version: 'v1', mode: 'durable' };
const profile = 'a'.repeat(32);
const info = { ...envelope, durable_writes: true, profile_id: profile, server: { version: 'v1.0.0', hostname: 'synthetic', testing: false } };
const event = (id: number | string, durationNs = '5000000000') => ({
  id: Number(id), id_str: String(id), timestamp: '2025-01-01T00:00:00Z',
  duration: Number(durationNs) / 1e9, duration_ns: durationNs, data: { app: 'synthetic' },
});
const decoded = (id: number | string, durationNs?: string) => ({ ...event(id, durationNs), id: String(id), profile_id: profile });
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
    const { client, calls } = mock(info, { ...envelope, buckets: { real: bucket } });
    expect(await client.getBuckets()).toEqual({ real: { ...bucket, name: 'real', last_updated: undefined } });
    expect(calls.map(({ path, profileId }) => ({ path, profileId }))).toEqual([
      { path: '/v1/info', profileId: undefined },
      { path: '/v1/profile-bound/buckets', profileId: profile },
    ]);
  });

  test('follows opaque cursors with the same encoded bucket and range', async () => {
    const { client, calls } = mock(
      info,
      { ...envelope, events: [event(1)], next_cursor: '9:10:1' },
      { ...envelope, events: [event(2)], next_cursor: null },
    );
    const start = '2025-01-01T00:00:00Z';
    expect(await client.getEvents('my bucket', { start })).toEqual([decoded(1), decoded(2)]);
    expect(calls.map((call) => call.path)).toEqual([
      '/v1/info',
      '/v1/profile-bound/buckets/my%20bucket/events?limit=100&start=2025-01-01T00%3A00%3A00Z',
      '/v1/profile-bound/buckets/my%20bucket/events?limit=100&start=2025-01-01T00%3A00%3A00Z&cursor=9%3A10%3A1',
    ]);
    expect(calls.slice(1).every((call) => call.profileId === profile)).toBe(true);
  });

  test('fails closed on mode drift, repeated cursor, duplicate IDs and invalid pages', async () => {
    for (const second of [
      { ...envelope, mode: 'synthetic', events: [event(2)], next_cursor: null },
      { ...envelope, events: [event(2)], next_cursor: 'a' },
      { ...envelope, events: [event(1)], next_cursor: null },
      { ...envelope, events: [], next_cursor: 'b' },
      { ...envelope, profile_id: 'b'.repeat(32), events: [event(2)], next_cursor: null },
    ]) {
      const { client, calls } = mock(info, { ...envelope, events: [event(1)], next_cursor: 'a' }, second);
      await expect(client.getEvents('bucket')).rejects.toThrow();
      expect(calls).toHaveLength(3);
    }
  });

  test('requires a valid durable identity before issuing bound data requests', async () => {
    for (const response of [{ ...info, profile_id: null }, { ...info, profile_id: 'wrong' }, { ...info, durable_writes: false }]) {
      const { client, calls } = mock(response);
      await expect(client.getBuckets()).rejects.toThrow();
      expect(calls.map((call) => call.path)).toEqual(['/v1/info']);
    }
    const { client, calls } = mock(info);
    await expect(client.bind(new AbortController().signal, 'b'.repeat(32))).rejects.toThrow();
    expect(calls).toHaveLength(1);
  });

  test('preserves distinct exact i64 identifiers and nanoseconds beyond JS integer precision', async () => {
    const first = '9007199254740992';
    const second = '9007199254740993';
    const ns = '9007199254740993';
    expect(event(first).id).toBe(event(second).id);
    const { client } = mock(info, { ...envelope, events: [event(first, ns), event(second, ns)], next_cursor: null });
    expect(await client.getEvents('bucket')).toEqual([decoded(first, ns), decoded(second, ns)]);
  });

  test('retains the native source mode and rejects mode drift even without a profile ID', async () => {
    const readOnly = { ...info, mode: 'read_only', durable_writes: false, profile_id: null };
    const synthetic = { ...readOnly, mode: 'synthetic' };
    const signal = new AbortController().signal;
    const { client, calls } = mock(readOnly, { api_version: 'v1', mode: 'read_only', buckets: {} }, synthetic);
    const dataset = await loadDataset(client, {}, signal);
    expect(dataset.sourceMode).toBe('read_only');
    expect(dataset.profileId).toBeUndefined();
    await expect(loadDataset(client, {}, signal, undefined, undefined, dataset.profileId, dataset.sourceMode)).rejects.toThrow();
    expect(calls.map((call) => call.path)).toEqual(['/v1/info', '/v1/buckets', '/v1/info']);
    const bound = await mock(readOnly).client.bind(signal);
    await expect(bound.bind(signal, undefined, 'synthetic')).rejects.toThrow();
  });

  test('rejects missing or inconsistent native event precision fields', async () => {
    for (const malformed of [
      { ...event(1), id_str: undefined },
      { ...event(1), duration_ns: undefined },
      { ...event(1), id_str: '2' },
      { ...event(1), duration_ns: '6000000000' },
      { ...event(1), id_str: '9223372036854775808' },
    ]) {
      const { client, calls } = mock(info, { ...envelope, events: [malformed], next_cursor: null });
      await expect(client.getEvents('bucket')).rejects.toThrow();
      expect(calls).toHaveLength(2);
    }
  });

  test('honors explicit preview limit and cancellation', async () => {
    const { client, calls } = mock(info, { ...envelope, events: [event(1)], next_cursor: 'a' });
    expect(await client.getEvents('bucket', { limit: 1 })).toEqual([decoded(1)]);
    expect(calls).toHaveLength(2);
    const controller = new AbortController();
    controller.abort();
    await expect(client.getEvents('bucket', {}, controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
    expect(calls).toHaveLength(2);
  });
});
