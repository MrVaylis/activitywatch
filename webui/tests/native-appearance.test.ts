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
  const calls: Array<{ url: string; profile: string | null }> = [];
  const fetcher = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), profile: new Headers(init?.headers).get('X-AW-Profile-Id') });
    return Response.json(envelope);
  }) as typeof fetch;
  const transport = new HttpApiTransport('/api', undefined, fetcher, profileId);
  await transport.request({ method: 'GET', path: '/v1/buckets', signal });
  await transport.request({ method: 'GET', path: '/v1/profile-bound/info', profileId, signal });
  await expect(transport.request({ method: 'GET', path: '/v1/info', profileId: 'f'.repeat(32), signal })).rejects.toThrow();
  await expect(transport.request({ method: 'GET', path: '/0/info', signal })).rejects.toThrow();
  expect(calls).toEqual([{ url: '/api/v1/profile-bound/buckets', profile: profileId }, { url: '/api/v1/profile-bound/info', profile: profileId }]);
});
