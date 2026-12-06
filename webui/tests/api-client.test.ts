import { describe, expect, test } from 'bun:test';
import { ActivityWatchApiClient, RequestSupersededError } from '../src/lib/api/client';
import { RequestCache } from '../src/lib/api/cache';
import { FixtureTransport } from '../src/lib/api/fixture-transport';
import type { ApiRequest, ApiTransport, ServerInfo } from '../src/lib/api/types';

interface PendingCall {
  request: ApiRequest;
  resolve(value: unknown): void;
  reject(error: unknown): void;
}

class DeferredTransport implements ApiTransport {
  readonly calls: PendingCall[] = [];

  request<T>(request: ApiRequest): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      this.calls.push({
        request,
        resolve: (value) => resolve(value as T),
        reject,
      });
    });
  }
}

async function waitForCallCount(transport: DeferredTransport, count: number): Promise<void> {
  for (let attempt = 0; attempt < 20 && transport.calls.length < count; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  expect(transport.calls).toHaveLength(count);
}

const serverInfo: ServerInfo = {
  version: 'fixture-test',
  testing: true,
  hostname: 'fixture-host',
};

describe('ActivityWatchApiClient', () => {
  test('applies synthetic settings and event writes to subsequent fixture reads', async () => {
    const client = new ActivityWatchApiClient(new FixtureTransport());
    const before = await client.getEvents('fixture-window');

    await client.insertEvents('fixture-window', [
      {
        timestamp: '2024-11-04T12:00:00Z',
        duration: 60,
        data: { app: 'Fixture writer', title: 'synthetic-write', category: 'Test' },
      },
    ]);
    await client.setSetting('theme', 'dark');

    const [after, settings, buckets] = await Promise.all([
      client.getEvents('fixture-window'),
      client.getSettings(),
      client.getBuckets(),
    ]);
    expect(after).toHaveLength(before.length + 1);
    expect(after.at(-1)?.data.title).toBe('synthetic-write');
    expect(settings.theme).toBe('dark');
    expect(buckets['fixture-window'].last_updated).toBe('2024-11-04T12:00:00Z');
    expect(buckets['fixture-window'].data.event_count).toBe(after.length);
  });

  test('aborts and rejects an older query when a newer filter request starts', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const older = client.query({ timeperiods: ['today'], query: 'first' });
    const newer = client.query({ timeperiods: ['week'], query: 'second' });

    expect(transport.calls[0].request.signal.aborted).toBe(true);
    transport.calls[0].resolve([{ data: { result: 'stale' } }]);
    await expect(older).rejects.toBeInstanceOf(RequestSupersededError);

    transport.calls[1].resolve([{ data: { result: 'latest' } }]);
    await expect(newer).resolves.toEqual([{ data: { result: 'latest' } }]);
  });

  test('keeps requests for different buckets independent', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const first = client.getEvents('bucket-a');
    const second = client.getEvents('bucket-b');

    expect(transport.calls[0].request.signal.aborted).toBe(false);
    expect(transport.calls[1].request.signal.aborted).toBe(false);
    transport.calls[1].resolve([]);
    transport.calls[0].resolve([]);
    await expect(Promise.all([first, second])).resolves.toEqual([[], []]);
  });

  test('propagates a consumer abort to the active transport request', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const controller = new AbortController();
    const pending = client.getEvents('bucket-a', {}, controller.signal);
    await waitForCallCount(transport, 1);

    controller.abort();
    expect(transport.calls[0].request.signal.aborted).toBe(true);
    transport.calls[0].resolve([]);
    await expect(pending).rejects.toBeInstanceOf(RequestSupersededError);
  });

  test('isolates independent query scopes while preserving latest-wins within a scope', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const activityQuery = client.query({ timeperiods: ['today'], query: 'activity' }, 'activity');
    const reportQuery = client.query({ timeperiods: ['month'], query: 'report' }, 'report');
    const nextActivityQuery = client.query(
      { timeperiods: ['week'], query: 'activity' },
      'activity',
    );

    expect(transport.calls[0].request.signal.aborted).toBe(true);
    expect(transport.calls[1].request.signal.aborted).toBe(false);
    transport.calls[0].resolve([]);
    transport.calls[1].resolve([{ data: { source: 'report' } }]);
    transport.calls[2].resolve([{ data: { source: 'latest-activity' } }]);

    await expect(activityQuery).rejects.toBeInstanceOf(RequestSupersededError);
    await expect(reportQuery).resolves.toEqual([{ data: { source: 'report' } }]);
    await expect(nextActivityQuery).resolves.toEqual([{ data: { source: 'latest-activity' } }]);
  });

  test('serves a cached response without issuing a second transport request', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const first = client.getInfo();
    transport.calls[0].resolve(serverInfo);
    await expect(first).resolves.toEqual(serverInfo);

    await expect(client.getInfo()).resolves.toEqual(serverInfo);
    expect(transport.calls).toHaveLength(1);
    expect(client.cacheSize).toBe(1);
  });

  test('clears cache and aborts pending work when the profile changes', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const pending = client.getInfo();
    client.setProfile('second-synthetic-profile');

    expect(transport.calls[0].request.signal.aborted).toBe(true);
    transport.calls[0].resolve(serverInfo);
    await expect(pending).rejects.toBeInstanceOf(RequestSupersededError);
    expect(client.cacheSize).toBe(0);
    expect(client.activeProfileId).toBe('second-synthetic-profile');
  });

  test('invalidates cached reads after a successful settings mutation', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const settings = client.getSettings();
    transport.calls[0].resolve({ theme: 'light' });
    await settings;

    const mutation = client.setSetting('theme', 'dark');
    await waitForCallCount(transport, 2);
    transport.calls[1].resolve(undefined);
    await mutation;
    expect(client.cacheSize).toBe(0);

    const refreshed = client.getSettings();
    expect(transport.calls).toHaveLength(3);
    transport.calls[2].resolve({ theme: 'dark' });
    await expect(refreshed).resolves.toEqual({ theme: 'dark' });
  });

  test('serializes writes to one bucket without aborting independent bucket writes', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const first = client.insertEvents('bucket-a', []);
    const queued = client.insertEvents('bucket-a', []);
    const independent = client.insertEvents('bucket-b', []);

    await waitForCallCount(transport, 2);
    expect(transport.calls).toHaveLength(2);
    expect(transport.calls.every((call) => !call.request.signal.aborted)).toBe(true);
    transport.calls[0].resolve(undefined);
    transport.calls[1].resolve(undefined);
    await Promise.all([first, independent]);
    await waitForCallCount(transport, 3);
    expect(transport.calls).toHaveLength(3);
    transport.calls[2].resolve(undefined);
    await queued;
  });

  test('invalidates relevant caches after an ambiguous mutation failure', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const settings = client.getSettings();
    transport.calls[0].resolve({ theme: 'light' });
    await settings;

    const mutation = client.setSetting('theme', 'dark');
    await waitForCallCount(transport, 2);
    transport.calls[1].reject(new Error('connection lost after request dispatch'));
    await expect(mutation).rejects.toThrow('connection lost');
    expect(client.cacheSize).toBe(0);

    const refreshed = client.getSettings();
    expect(transport.calls).toHaveLength(3);
    transport.calls[2].resolve({ theme: 'dark' });
    await expect(refreshed).resolves.toEqual({ theme: 'dark' });
  });

  test('a bucket write invalidates that bucket read without aborting another bucket', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const bucketARead = client.getEvents('bucket-a');
    const bucketBRead = client.getEvents('bucket-b');
    const write = client.insertEvents('bucket-a', []);

    await waitForCallCount(transport, 3);
    transport.calls[2].resolve(undefined);
    await write;
    expect(transport.calls[0].request.signal.aborted).toBe(true);
    expect(transport.calls[1].request.signal.aborted).toBe(false);

    transport.calls[0].resolve([]);
    transport.calls[1].resolve([]);
    await expect(bucketARead).rejects.toBeInstanceOf(RequestSupersededError);
    await expect(bucketBRead).resolves.toEqual([]);
  });

  test('a bucket write invalidates bucket metadata and the bucket list', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const buckets = client.getBuckets();
    const bucket = client.getBucket('bucket-a');
    transport.calls[0].resolve({});
    transport.calls[1].resolve({ id: 'bucket-a' });
    await Promise.all([buckets, bucket]);

    const write = client.insertEvents('bucket-a', []);
    await waitForCallCount(transport, 3);
    transport.calls[2].resolve(undefined);
    await write;
    expect(client.cacheSize).toBe(0);

    const refreshedBuckets = client.getBuckets();
    const refreshedBucket = client.getBucket('bucket-a');
    await waitForCallCount(transport, 5);
    transport.calls[3].resolve({ refreshed: true });
    transport.calls[4].resolve({ id: 'bucket-a', refreshed: true });
    await Promise.all([refreshedBuckets, refreshedBucket]);
  });

  test('does not abort an in-flight mutation when the cache profile changes', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const write = client.insertEvents('bucket-a', []);
    await waitForCallCount(transport, 1);
    client.setProfile('next-profile');

    expect(transport.calls[0].request.signal.aborted).toBe(false);
    transport.calls[0].resolve(undefined);
    await write;
  });

  test('a cancelled lane cannot publish a stale response after its replacement completes', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    const newest = [{ id: 2, timestamp: '2024-11-04T09:00:00Z', duration: 60, data: {} }];
    const older = client.getEvents('bucket-a');
    const replacement = client.getEvents('bucket-a');
    const stale = older.catch((error: unknown) => error);
    transport.calls[1].resolve(newest);
    await expect(replacement).resolves.toEqual(newest);
    transport.calls[0].resolve([{ ...newest[0], id: 1 }]);
    expect(await stale).toBeInstanceOf(RequestSupersededError);
    const cached = client.getEvents('bucket-a');
    expect(transport.calls).toHaveLength(2);
    await expect(cached).resolves.toEqual(newest);
  });

  test('does not serialize a mutation body to construct a cache key', async () => {
    const transport = new DeferredTransport();
    const client = new ActivityWatchApiClient(transport);
    let reads = 0;
    const value = {
      get payload() {
        reads += 1;
        return 'synthetic';
      },
    };
    const write = client.setSetting('fixture-setting', value);
    await waitForCallCount(transport, 1);
    expect(reads).toBe(0);
    expect(transport.calls[0].request.body).toBe(value);
    transport.calls[0].resolve(undefined);
    await write;
  });
});

describe('RequestCache', () => {
  test('expires entries and evicts the least recently used key at capacity', () => {
    let now = 100;
    const cache = new RequestCache(2, () => now);
    cache.set('a', { value: 'a' }, 50);
    cache.set('b', { value: 'b' }, 50);
    expect(cache.get('a')).toEqual({ value: 'a' });
    cache.set('c', { value: 'c' }, 50);

    expect(cache.get('b')).toBeUndefined();
    expect(cache.get('a')).toEqual({ value: 'a' });
    now = 151;
    expect(cache.get('a')).toBeUndefined();
    expect(cache.get('c')).toBeUndefined();
    expect(cache.size).toBe(0);
  });

  test('removes an existing entry when set is called with a zero TTL', () => {
    const cache = new RequestCache(2, () => 100);
    cache.set('settings', { theme: 'light' }, 1000);
    cache.set('settings', { theme: 'dark' }, 0);

    expect(cache.get('settings')).toBeUndefined();
    expect(cache.size).toBe(0);
  });

  test('purges expired entries even when the expired key is never accessed again', () => {
    let now = 100;
    const cache = new RequestCache(2, () => now);
    cache.set('long-lived', { value: 'keep' }, 1000);
    cache.set('short-lived', { value: 'expire' }, 50);
    now = 151;
    cache.set('fresh', { value: 'new' }, 1000);
    expect(cache.get('long-lived')).toEqual({ value: 'keep' });
    expect(cache.get('short-lived')).toBeUndefined();
    expect(cache.size).toBe(2);
    now = 1200;
    expect(cache.size).toBe(0);
  });
});
