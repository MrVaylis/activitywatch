import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { ApiError } from '../src/lib/api/errors';
import {
  clearRecovery, confirmStopwatch, finishRecovery, readRecovery, reserveRecovery,
  submitNewAction, verifyRecovery,
} from '../src/lib/api/m6-recovery';
import { NativeM6Client } from '../src/lib/api/native-m6';
import type { ApiRequest } from '../src/lib/api/types';

const profile = 'a'.repeat(32);
const otherProfile = 'b'.repeat(32);
const type = 'action:import' as const;
const requestId = '12345678-1234-1234-1234-123456789abc';
const secondId = 'abcdefab-1234-1234-1234-123456789abc';
const data = { data: { app: 'synthetic-only' }, value: [1, 2] };
const stopwatch = 'action:stopwatch' as const;
const start = {
  operation: 'start' as const,
  timestamp: '2026-01-01T00:00:00.123Z',
  label: 'synthetic-only',
  tags: [],
};
const envelope = { api_version: 'v1', mode: 'durable' };
const ack = {
  ...envelope,
  durable: true,
  bucket_id: 'aw-stopwatch',
  receipt: { request_id: requestId, accepted: 1, event_ids: ['42'] },
};

function syntheticClient(
  respond: (request: ApiRequest) => unknown,
  capabilities = ['stopwatch'],
  activeProfile = profile,
) {
  const calls: ApiRequest[] = [];
  const client = new NativeM6Client({
    async request<T>(request: ApiRequest): Promise<T> {
      calls.push(request);
      if (request.path === '/v1/info')
        return { ...envelope, profile_id: activeProfile, durable_writes: true } as T;
      if (request.path === '/v1/profile-bound/m6/capabilities')
        return { ...envelope, profile_id: activeProfile, contract_version: 1, capabilities } as T;
      return respond(request) as T;
    },
  });
  return { calls, client };
}

const storage = new Map<string, string>();
const tails = new Map<string, Promise<unknown>>();
let previousStorage: PropertyDescriptor | undefined;
let previousNavigator: PropertyDescriptor | undefined;

beforeEach(() => {
  storage.clear();
  tails.clear();
  previousStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  previousNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => storage.set(key, value),
      removeItem: (key: string) => storage.delete(key),
    },
  });
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: { locks: { request: <T>(key: string, _options: unknown, action: () => T | Promise<T>) => {
      const result = (tails.get(key) ?? Promise.resolve()).then(action);
      tails.set(key, result.catch(() => undefined));
      return result;
    } } },
  });
});

afterEach(() => {
  if (previousStorage) Object.defineProperty(globalThis, 'localStorage', previousStorage);
  else Reflect.deleteProperty(globalThis, 'localStorage');
  if (previousNavigator) Object.defineProperty(globalThis, 'navigator', previousNavigator);
  else Reflect.deleteProperty(globalThis, 'navigator');
  storage.clear();
  tails.clear();
});

describe('M6 recovery with synthetic in-memory storage and locks', () => {
  test('после перезагрузки достаточно GET квитанции без времени запуска и повторного POST', async () => {
    for (const event_ids of [['42'], []]) {
      await reserveRecovery(profile, stopwatch, requestId, start);
      const raw = [...storage.values()][0];
      expect(raw).not.toContain(start.timestamp);
      expect(raw).not.toContain(start.label);
      const entry = readRecovery(profile, stopwatch)!;
      const { calls, client } = syntheticClient(() => ({ ...ack, receipt: { ...ack.receipt, event_ids } }));
      const result = await confirmStopwatch(entry, client, new AbortController().signal);
      expect(result.stored).toBe(event_ids.length === 1);
      expect(calls.map(({ method, path, profileId, body }) => [method, path, profileId, body])).toEqual([
        ['GET', '/v1/info', undefined, undefined],
        ['GET', `/v1/profile-bound/buckets/aw-stopwatch/receipts/${requestId}`, profile, undefined],
      ]);
      expect(readRecovery(profile, stopwatch)).toBeNull();
    }
  });

  test('нет подтверждения или сменился профиль — сохраняем запись', async () => {
    const entry = await reserveRecovery(profile, stopwatch, requestId, start);
    const signal = new AbortController().signal;
    for (const response of [
      { ...ack, profile_id: otherProfile },
      { ...ack, mode: 'read_only' },
      { ...ack, durable: false },
      { ...ack, bucket_id: 'other' },
      { ...ack, receipt: { ...ack.receipt, request_id: secondId } },
      { ...ack, receipt: { ...ack.receipt, accepted: 0 } },
      { ...ack, receipt: { ...ack.receipt, event_ids: [42] } },
      new ApiError(404, 'missing'),
      new Error('timeout'),
    ]) {
      const { client } = syntheticClient(() => {
        if (response instanceof Error) throw response;
        return response;
      });
      await expect(confirmStopwatch(entry, client, signal)).rejects.toThrow();
      expect(readRecovery(profile, stopwatch)).toEqual(entry);
    }
    const { client, calls } = syntheticClient(() => ack, ['stopwatch'], otherProfile);
    await expect(confirmStopwatch(entry, client, signal)).rejects.toThrow();
    expect(calls).toHaveLength(1);
    expect(readRecovery(profile, stopwatch)).toEqual(entry);
  });

  test('проверяет квитанцию выбранного источника секундомера в том же профиле', async () => {
    const entry = await reserveRecovery(profile, stopwatch, requestId, start);
    const bucket = 'aw-stopwatch-work';
    const { client, calls } = syntheticClient(({ path }) => path.endsWith('/' + bucket)
      ? { ...envelope, bucket: { id: bucket, type: 'general.stopwatch' } }
      : { ...ack, bucket_id: bucket });
    expect(await confirmStopwatch(entry, client, new AbortController().signal, bucket)).toEqual({ stored: true });
    expect(calls.at(-1)?.path).toBe(`/v1/profile-bound/buckets/${bucket}/receipts/${requestId}`);
    expect(readRecovery(profile, stopwatch)).toBeNull();
  });

  test('устаревшая запись не позволяет подтвердить запрос другого окна', async () => {
    const stale = await reserveRecovery(profile, stopwatch, requestId, start);
    await clearRecovery(stale);
    const current = await reserveRecovery(profile, stopwatch, secondId, start);
    const { client, calls } = syntheticClient(() => ack);
    await expect(confirmStopwatch(stale, client, new AbortController().signal)).rejects.toThrow();
    expect(calls).toHaveLength(0);
    expect(readRecovery(profile, stopwatch)).toEqual(current);
  });

  test('400 освобождает только первую попытку, после таймаута повтор сохраняет ID', async () => {
    let timeout = false;
    const { client } = syntheticClient(({ method }) => {
      if (method === 'GET') return { ...envelope, bucket: { type: 'general.stopwatch' } };
      if (timeout) throw new Error('timeout');
      throw new ApiError(400, 'invalid');
    });
    const execute = () => client.action('stopwatch', {
      requestId, profileId: profile, payload: start,
    }, new AbortController().signal);
    const submit = () => submitNewAction(profile, stopwatch, requestId, start, execute);
    await expect(submit()).rejects.toMatchObject({ status: 400 });
    expect(readRecovery(profile, stopwatch)).toBeNull();
    timeout = true;
    await expect(submit()).rejects.toMatchObject({ code: 'unconfirmed' });
    const entry = readRecovery(profile, stopwatch)!;
    expect(entry.requestId).toBe(requestId);
    timeout = false;
    await expect(finishRecovery(entry, start, execute)).rejects.toMatchObject({ status: 400 });
    expect(readRecovery(profile, stopwatch)).toEqual(entry);
  });

  test('проверяет конкретное действие, сохраняя совместимость с настройками v1', async () => {
    const signal = new AbortController().signal;
    const settings = ['categories', 'alerts', 'preferences', 'views'];
    const { client, calls } = syntheticClient(() => undefined, [...settings, 'import']);
    expect(await client.actionProfile('import', signal)).toBe(profile);
    await expect(client.actionProfile('stopwatch', signal)).rejects.toMatchObject({ code: 'unsupported' });
    await expect(client.actionProfile('event-edit', signal)).rejects.toMatchObject({ code: 'unsupported' });
    expect(calls.some(({ path }) => path.endsWith('/log'))).toBe(false);
    const legacy = syntheticClient(() => undefined, settings);
    expect(await legacy.client.actionProfile('stopwatch', signal)).toBe(profile);
    const empty = syntheticClient(() => undefined, []);
    await expect(empty.client.actionProfile('import', signal)).rejects.toThrow();
  });

  test('stores only metadata and requires the original payload, even after a reload', async () => {
    const entry = await reserveRecovery(profile, type, requestId, data);
    expect(readRecovery(profile, type)).toEqual(entry);
    expect(readRecovery(otherProfile, type)).toBeNull();
    expect(Object.keys(JSON.parse([...storage.values()][0])).sort()).toEqual(['digest', 'profileId', 'requestId', 'type']);
    expect([...storage.values()][0]).not.toContain('synthetic-only');
    await verifyRecovery(entry, { value: [1, 2], data: { app: 'synthetic-only' } });
    let executed = false;
    await expect(finishRecovery(entry, { ...data, value: [2, 1] }, async () => { executed = true; })).rejects.toThrow();
    expect(executed).toBe(false);
    expect(readRecovery(profile, type)).toEqual(entry);
  });

  test('keeps the original request after uncertain failure and clears after confirmed completion', async () => {
    const entry = await reserveRecovery(profile, type, requestId, data);
    await expect(finishRecovery(entry, data, async () => { throw new Error('synthetic timeout'); })).rejects.toThrow('synthetic timeout');
    expect(readRecovery(profile, type)).toEqual(entry);
    expect(await finishRecovery(entry, data, async () => 'synthetic receipt')).toBe('synthetic receipt');
    expect(readRecovery(profile, type)).toBeNull();
  });

  test('serializes competing reservations and refuses to clear a different request', async () => {
    const results = await Promise.allSettled([
      reserveRecovery(profile, type, requestId, data),
      reserveRecovery(profile, type, secondId, data),
    ]);
    expect(results.filter((result) => result.status === 'fulfilled')).toHaveLength(1);
    const entry = readRecovery(profile, type)!;
    const mismatch = { ...entry, requestId: entry.requestId === requestId ? secondId : requestId };
    await expect(clearRecovery(mismatch)).rejects.toThrow();
    expect(readRecovery(profile, type)).toEqual(entry);
    await clearRecovery(entry);
    expect(readRecovery(profile, type)).toBeNull();
  });

  test('fails closed without exclusive locking', async () => {
    Object.defineProperty(globalThis, 'navigator', { configurable: true, value: {} });
    await expect(reserveRecovery(profile, type, requestId, data)).rejects.toThrow();
    expect(storage.size).toBe(0);
  });
});
