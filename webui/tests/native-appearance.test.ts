import { describe, expect, test } from 'bun:test';
import { ApiError } from '../src/lib/api/errors';
import { NativeAppearanceClient } from '../src/lib/api/native-appearance';
import type { ApiRequest, ApiTransport } from '../src/lib/api/types';

const envelope = { api_version: 'v1', mode: 'durable' };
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
    expect(await client.read(signal)).toEqual({ mode: 'durable', value: 'dark' });
    expect(await client.read(signal)).toEqual({ mode: 'durable', value: null });
  });

  test('uses the same request identity for retry and explicit delete', async () => {
    const { client, calls } = mock(new ApiError(503, 'unavailable'), ack(true), ack(false));
    const operation = { requestId: 'stable', value: 'dark' as const };
    await expect(client.write(operation, signal)).rejects.toThrow();
    await client.write(operation, signal);
    expect(calls[0]).toEqual(calls[1]);
    await client.write({ requestId: 'stable', value: null }, signal);
    expect(calls[2]).toMatchObject({ method: 'DELETE', body: { request_id: 'stable' } });
  });

  test('rejects mismatched modes and receipts', async () => {
    const { client } = mock(envelope, { ...envelope, mode: 'synthetic', key: 'webui.appearance', value: 'light' }, { ...ack(true), durable: false });
    await expect(client.read(signal)).rejects.toThrow();
    await expect(client.write({ requestId: 'stable', value: 'dark' }, signal)).rejects.toThrow();
  });
});
