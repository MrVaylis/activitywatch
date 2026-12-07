import { ApiError, RequestSupersededError } from './errors';
import { HttpApiTransport } from './http-transport';
import type { ApiTransport, JsonValue } from './types';

export interface NativeQueryRequest {
  timeperiods: string[];
  query: string[];
}

function requireSyntheticEnvelope(value: unknown): void {
  if (
    typeof value !== 'object' ||
    value === null ||
    !('api_version' in value) ||
    value.api_version !== 'v1'
  ) {
    throw new ApiError(502, 'Несовместимый ответ native API v1');
  }
  if (!('mode' in value) || value.mode !== 'synthetic') {
    throw new ApiError(409, 'Этот срез Query Explorer доступен только на синтетическом backend');
  }
}

/** Первый read-only срез; запросы выполняются только по явному действию пользователя. */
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
    requireSyntheticEnvelope(info);

    const result = await this.transport.request<unknown>({
      method: 'POST',
      path: '/v1/query',
      body: request,
      signal,
    });
    if (signal.aborted) throw new RequestSupersededError();
    requireSyntheticEnvelope(result);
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
