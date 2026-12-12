import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { ApiError } from '../src/lib/api/errors';
import {
  clearRecovery, confirmStopwatch, finishRecovery, readRecovery, reserveRecovery,
  submitNewAction, verifyRecovery,
} from '../src/lib/api/m6-recovery';
import { NativeM6Client } from '../src/lib/api/native-m6';
import { IgnoredWords, type IgnoredWordsState } from '../src/lib/api/m6-ignored-words';
import { changeIgnoredWords, type ProfilePreferences } from '../src/lib/activity/m6-model';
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

function preferencesServer(id = profile) {
  const resource = 'preferences';
  const response = { ...envelope, profile_id: id };
  const settings = '/v1/profile-bound/m6/settings/preferences';
  const receipts = new Set<string>();
  const posts: { request_id: string; expected_revision: string; value: ProfilePreferences }[] = [];
  const server = {
    revision: 0,
    afterCommit: () => {},
    value: { locale: 'ru-RU', startOfDay: '04:00', startOfWeek: 1, hostOrder: ['host'] } as ProfilePreferences,
    failure: 'none' as 'none' | 'before' | 'after',
    receipt: 'valid' as 'valid' | 'missing' | 'wrong-profile' | 'wrong-id' | 'wrong-resource',
    posts,
  };
  const ack = (request_id: string) => ({
    ...response, durable: true, receipt: { request_id, resource },
  });
  const { client, calls } = syntheticClient((request) => {
    if (request.profileId !== id) throw new ApiError(409, 'profile');
    if (request.path.startsWith(settings + '/receipts/')) {
      const requestId = request.path.slice(settings.length + '/receipts/'.length);
      if (!receipts.has(requestId) || server.receipt === 'missing') throw new ApiError(404, 'missing');
      if (server.receipt === 'wrong-profile') return { ...ack(requestId), profile_id: otherProfile };
      if (server.receipt === 'wrong-id') return ack(secondId);
      if (server.receipt === 'wrong-resource') return { ...ack(requestId), receipt: { request_id: requestId, resource: 'views' } };
      return ack(requestId);
    }
    if (request.path !== settings) throw new ApiError(404, 'unknown');
    if (request.method === 'GET')
      return { ...response, resource, revision: String(server.revision), value: structuredClone(server.value) };
    const body = request.body as (typeof posts)[number];
    posts.push(structuredClone(body));
    if (server.failure === 'before') throw new Error('timeout');
    if (receipts.has(body.request_id)) return ack(body.request_id);
    if (body.expected_revision !== String(server.revision)) throw new ApiError(409, 'stale');
    server.value = structuredClone(body.value);
    server.revision++;
    receipts.add(body.request_id);
    server.afterCommit();
    if (server.failure === 'after') throw new Error('timeout');
    return ack(body.request_id);
  }, [resource], id);
  return { server, client, calls };
}

async function openBuilder(client: NativeM6Client, id = profile) {
  const controller = new AbortController();
  const tab = { state: { status: 'loading', words: [] } as IgnoredWordsState };
  const store = new IgnoredWords(id, client, controller.signal, (next) => { tab.state = next; });
  await store.load();
  return { tab, store, controller };
}

describe('M6 — скрытые слова конструктора', () => {
  test('C165–C167: быстрые изменения, reload, выборочный возврат и полный сброс', async () => {
    const { server, client } = preferencesServer();
    const old = structuredClone(server.value);
    const { tab, store } = await openBuilder(client);
    const saving = store.replace(changeIgnoredWords(tab.state.words, { hide: 'Код' }));
    void store.replace(changeIgnoredWords(tab.state.words, { hide: 'Редактор' }));
    void store.replace(changeIgnoredWords(tab.state.words, { restore: 'Код' }));
    void store.replace(changeIgnoredWords(tab.state.words, { hide: 'C++' }));
    expect(tab.state).toMatchObject({ status: 'saving', words: ['Редактор', 'C++'] });
    await saving;
    expect(server.posts.map((body) => body.expected_revision)).toEqual(['0', '1']);
    expect(server.value).toEqual({ ...old, categoryBuilderIgnoredWords: ['Редактор', 'C++'] });
    const reload = await openBuilder(client);
    expect(reload.tab.state.words).toEqual(['Редактор', 'C++']);
    await reload.store.replace(changeIgnoredWords(reload.tab.state.words, { restore: 'Редактор' }));
    expect((await openBuilder(client)).tab.state.words).toEqual(['C++']);
    await reload.store.replace(changeIgnoredWords(reload.tab.state.words, 'reset'));
    expect((await openBuilder(client)).tab.state).toEqual({ status: 'ready', words: [] });
    expect(server.revision).toBe(4);
    expect(storage.size).toBe(0);
  });

  test('две вкладки: устаревший сброс не затирает новые слова и другие параметры', async () => {
    const { server, client } = preferencesServer();
    server.value.categoryBuilderIgnoredWords = ['Код'];
    const first = await openBuilder(client);
    const stale = await openBuilder(client);
    await first.store.replace(['Код', 'Редактор']);
    await stale.store.replace([]);
    expect(stale.tab.state.status).toBe('blocked');
    expect(server.revision).toBe(1);
    expect(storage.size).toBe(0);
    await stale.store.load();
    expect(stale.tab.state.words).toEqual(['Код', 'Редактор']);
    await stale.store.replace(['Редактор']);
    expect(server.value.categoryBuilderIgnoredWords).toEqual(['Редактор']);
    expect(server.posts.map((p) => p.expected_revision)).toEqual(['0', '0', '1']);
  });

  test('изменение между квитанцией и чтением останавливает очередь без перезаписи', async () => {
    const { server, client } = preferencesServer();
    const { tab, store } = await openBuilder(client);
    server.afterCommit = () => {
      server.revision++;
      server.value = { ...server.value, locale: 'en-US', categoryBuilderIgnoredWords: ['Другое'] };
    };
    const saving = store.replace(['Код']);
    void store.replace([]);
    await saving;
    expect(server.posts).toHaveLength(1);
    expect(tab.state.words).toEqual(['Другое']);
    expect(tab.state.warning).toBeTruthy();
    expect(server.value.locale).toBe('en-US');
  });

  test('потерянный ответ после записи проверяется по квитанции без второго POST', async () => {
    const { server, client, calls } = preferencesServer();
    server.failure = 'after';
    const { tab, store } = await openBuilder(client);
    await store.replace(['Код']);
    expect(tab.state).toEqual({ status: 'ready', words: ['Код'] });
    expect(server.posts).toHaveLength(1);
    expect(calls.some(({ path }) => path.endsWith('/receipts/' + server.posts[0].request_id))).toBe(true);
    expect(storage.size).toBe(0);
  });

  test('после обрыва до записи повтор отправляет тот же ID и значение только из исходной вкладки', async () => {
    const { server, client } = preferencesServer();
    server.failure = 'before';
    const { tab, store } = await openBuilder(client);
    const saving = store.replace(['Редактор']);
    void store.replace(['Редактор', 'Код']);
    await saving;
    expect(tab.state.status).toBe('blocked');
    expect((await openBuilder(client)).tab.state.status).toBe('blocked');
    expect(server.posts).toHaveLength(1);
    server.failure = 'none';
    await store.load();
    expect(server.posts).toHaveLength(3);
    expect(server.posts[1]).toEqual(server.posts[0]);
    expect(server.posts[2].expected_revision).toBe('1');
    expect(tab.state).toEqual({ status: 'ready', words: ['Редактор', 'Код'] });
    expect(storage.size).toBe(0);
  });

  test('после reload принимается только квитанция своего профиля, ID и ресурса', async () => {
    const { server, client } = preferencesServer();
    server.failure = 'after';
    server.receipt = 'missing';
    const { tab, store } = await openBuilder(client);
    await store.replace(['Синтетика']);
    expect(tab.state.status).toBe('blocked');
    expect([...storage.values()][0]).not.toContain('Синтетика');
    const other = preferencesServer(otherProfile);
    const second = await openBuilder(other.client, otherProfile);
    expect(second.tab.state.words).toEqual([]);
    await second.store.replace(['Другое']);
    expect(other.server.value.categoryBuilderIgnoredWords).toEqual(['Другое']);
    for (const receipt of ['wrong-profile', 'wrong-id', 'wrong-resource'] as const) {
      server.receipt = receipt;
      expect((await openBuilder(client)).tab.state.status).toBe('blocked');
      expect(storage.size).toBe(1);
    }
    server.receipt = 'valid';
    expect((await openBuilder(client)).tab.state.words).toEqual(['Синтетика']);
    expect(server.posts).toHaveLength(1);
    expect(storage.size).toBe(0);
  });

  test('несовпадение профиля и размонтирование не допускают запись из старого редактора', async () => {
    const { server, client } = preferencesServer();
    const wrong = await openBuilder(client, otherProfile);
    expect(wrong.tab.state.status).toBe('blocked');
    const { store, controller } = await openBuilder(client);
    const write = store.replace(['Код']);
    controller.abort();
    await write;
    expect(server.posts).toHaveLength(0);
    expect(storage.size).toBe(0);
  });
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
