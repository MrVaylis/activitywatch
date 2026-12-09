import { ApiError, RequestSupersededError } from './errors';
import { HttpApiTransport } from './http-transport';
import type { ApiTransport, JsonValue } from './types';
import { requireNativeEnvelope } from './native-data';

export interface NativeQueryRequest {
  timeperiods: string[];
  query: string[];
}

/** Read-only запросы к выбранному локальному engine по явному действию пользователя. */
export class NativeQueryClient {
  constructor(private readonly transport: ApiTransport = new HttpApiTransport()) {}

  async run(request: NativeQueryRequest, signal: AbortSignal): Promise<JsonValue[]> {
    if (signal.aborted) throw new RequestSupersededError();
    const info = await this.transport.request<unknown>({
      method: 'GET',
      path: '/v1/info',
      signal,
    });
    if (signal.aborted) throw new RequestSupersededError();
    const { mode } = requireNativeEnvelope(info);

    const result = await this.transport.request<unknown>({
      method: 'POST',
      path: '/v1/query',
      body: request,
      signal,
    });
    if (signal.aborted) throw new RequestSupersededError();
    requireNativeEnvelope(result, mode);
    if (
      typeof result !== 'object' ||
      result === null ||
      !('results' in result) ||
      !Array.isArray(result.results) ||
      result.results.length !== request.timeperiods.length
    ) {
      throw new ApiError(502, 'Native API не вернул массив результатов запроса');
    }
    return result.results as JsonValue[];
  }
}
