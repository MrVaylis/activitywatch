import { describe, expect, test } from 'bun:test';
import { ApiError } from '../src/lib/api/errors';
import { NativeAppearanceClient, NativeNotificationClient } from '../src/lib/api/native-appearance';
import { HttpApiTransport } from '../src/lib/api/http-transport';
import type { ApiRequest, ApiTransport } from '../src/lib/api/types';

const profileId = '0123456789abcdef0123456789abcdef';
const envelope = { api_version: 'v1', mode: 'durable', profile_id: profileId };
const signal = new AbortController().signal;
const ack = (exists: boolean) => ({ ...envelope, durable: true, receipt: { request_id: 'stable', key: 'settings.webui.appearance', exists } });
function mock(...responses: unknown[]) {
  const calls: ApiRequest[] = [];
  const transport: ApiTransport = { async request<T>(request: ApiRequest): Promise<T> {
    calls.push(request);
    const result = responses.shift();
    if (result instanceof Error) throw result;
    return result as T;
  } };
  return { client: new NativeAppearanceClient(transport), calls };
}

describe('NativeAppearanceClient', () => {
  test('reads validated profile state and reports absence explicitly', async () => {
    const { client } = mock(envelope, { ...envelope, key: 'webui.appearance', value: 'dark' }, envelope, new ApiError(404, 'not found'));
    expect(await client.read(signal)).toEqual({ mode: 'durable', profileId, value: 'dark' });
    expect(await client.read(signal)).toEqual({ mode: 'durable', profileId, value: null });
  });

  test('uses the same request identity for retry and explicit delete', async () => {
    const { client, calls } = mock(new ApiError(503, 'unavailable'), ack(true), ack(false));
    const operation = { requestId: 'stable', profileId, value: 'dark' as const };
    await expect(client.write(operation, signal)).rejects.toThrow();
    await client.write(operation, signal);
    expect(calls[0]).toEqual(calls[1]);
    await client.write({ requestId: 'stable', profileId, value: null }, signal);
    expect(calls[2]).toMatchObject({ method: 'DELETE', profileId, body: { request_id: 'stable' } });
  });

  test('rejects mismatched modes and receipts', async () => {
    const { client } = mock(envelope, { ...envelope, mode: 'synthetic', key: 'webui.appearance', value: 'light' }, { ...ack(true), durable: false });
    await expect(client.read(signal)).rejects.toThrow();
    await expect(client.write({ requestId: 'stable', profileId, value: 'dark' }, signal)).rejects.toThrow();
  });

  test('requires a valid durable profile and pins every read and retry', async () => {
    const { client, calls } = mock(envelope, { ...envelope, key: 'webui.appearance', value: 'dark' }, new ApiError(409, 'changed'));
    await client.read(signal);
    expect(calls[1]?.profileId).toBe(profileId);
    await expect(client.write({ requestId: 'stable', profileId, value: 'dark' }, signal)).rejects.toThrow();
    expect(calls[2]?.profileId).toBe(profileId);
    const invalid = mock({ api_version: 'v1', mode: 'durable', profile_id: null });
    await expect(invalid.client.read(signal)).rejects.toThrow();
  });
});

test('notification setting is typed and bound to the same profile', async () => {
  const calls: ApiRequest[] = [];
  const responses = [envelope, { ...envelope, key: 'aw-notify.enabled', value: false }, { ...envelope, durable: true, receipt: { request_id: 'enable', key: 'settings.aw-notify.enabled', exists: true } }];
  const transport: ApiTransport = { async request<T>(request: ApiRequest) { calls.push(request); return responses.shift() as T; } };
  const client = new NativeNotificationClient(transport);
  expect(await client.read(signal)).toEqual({ mode: 'durable', profileId, value: false });
  await client.write({ requestId: 'enable', profileId, value: true }, signal);
  expect(calls[2]).toMatchObject({ method: 'POST', path: '/v1/profile-bound/settings/aw-notify.enabled', profileId, body: { request_id: 'enable', value: true } });
});

test('desktop attachment binds native reads and rejects conflicting or legacy requests', async () => {
  const version = '1.2.3-beta+build.9';
  const calls: Array<{ url: string; profile: string | null; version: string | null }> = [];
  const fetcher = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const headers = new Headers(init?.headers);
    calls.push({ url: String(input), profile: headers.get('X-AW-Profile-Id'), version: headers.get('X-AW-Product-Version') });
    return Response.json(envelope, { headers: { 'X-AW-Product-Version': version } });
  }) as typeof fetch;
  const transport = new HttpApiTransport('/api', undefined, fetcher, profileId, version);
  await transport.request({ method: 'GET', path: '/v1/buckets', signal });
  await transport.request({ method: 'GET', path: '/v1/profile-bound/info', profileId, signal });
  await expect(transport.request({ method: 'GET', path: '/v1/info', profileId: 'f'.repeat(32), signal })).rejects.toThrow();
  await expect(transport.request({ method: 'GET', path: '/0/info', signal })).rejects.toThrow();
  await expect(transport.request({ method: 'POST', path: '/v1/profile-bound/%2e%2e/profile-bound/settings/webui.appearance', signal })).rejects.toThrow();
  await expect(new HttpApiTransport('/api', undefined, fetcher, profileId).request({ method: 'GET', path: '/v1/info', signal })).rejects.toThrow();
  await expect(new HttpApiTransport('/api', undefined, fetcher, undefined, version).request({ method: 'GET', path: '/v1/info', signal })).rejects.toThrow();
  await expect(new HttpApiTransport('https://example.invalid/api', undefined, fetcher, profileId, version).request({ method: 'GET', path: '/v1/info', signal })).rejects.toThrow();
  expect(calls).toEqual([{ url: '/api/v1/version-bound/buckets', profile: profileId, version }, { url: '/api/v1/version-bound/info', profile: profileId, version }]);
});

test('desktop rejects missing or different product version acknowledgements before decoding data', async () => {
  for (const header of [undefined, '1.2.4', '1.2.3, 1.2.3']) {
    const fetcher = (async () => new Response('untrusted malformed body', {
      headers: header === undefined ? {} : { 'X-AW-Product-Version': header },
    })) as unknown as typeof fetch;
    const transport = new HttpApiTransport('/api', undefined, fetcher, profileId, '1.2.3');
    await expect(transport.request({ method: 'GET', path: '/v1/info', signal })).rejects.toMatchObject({ status: 409 });
  }
});

test('desktop mutations never fall back to a legacy profile-bound route and preserve verified transient failures', async () => {
  const calls: string[] = [];
  for (const status of [404, 503, 504]) {
    const fetcher = (async (input: RequestInfo | URL) => {
      calls.push(String(input));
      return Response.json({ api_version: 'v1', error: { code: 'server_busy' } }, {
        status,
        headers: status === 404 ? {} : { 'X-AW-Product-Version': '1.2.3' },
      });
    }) as typeof fetch;
    const transport = new HttpApiTransport('/api', undefined, fetcher, profileId, '1.2.3');
    await expect(transport.request({ method: 'POST', path: '/v1/profile-bound/settings/webui.appearance', profileId, body: {}, signal })).rejects.toMatchObject({ status: status === 404 ? 409 : status });
  }
  expect(calls).toEqual(Array(3).fill('/api/v1/version-bound/settings/webui.appearance'));
});
