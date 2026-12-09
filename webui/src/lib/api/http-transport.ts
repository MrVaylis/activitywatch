import { ApiError } from './errors';
import type { ApiRequest, ApiTransport } from './types';

export class HttpApiTransport implements ApiTransport {
  constructor(
    private readonly baseUrl = '/api',
    private readonly bearerToken?: string,
    private readonly fetcher: typeof fetch = fetch.bind(globalThis),
  ) {}

  async request<T>(request: ApiRequest): Promise<T> {
    const headers = new Headers();
    if (request.body !== undefined) headers.set('Content-Type', 'application/json');
    if (request.profileId !== undefined) headers.set('X-AW-Profile-Id', request.profileId);
    if (this.bearerToken) headers.set('Authorization', `Bearer ${this.bearerToken}`);

    const response = await this.fetcher(`${this.baseUrl.replace(/\/$/, '')}${request.path}`, {
      method: request.method,
      headers,
      body: request.body === undefined ? undefined : JSON.stringify(request.body),
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error',
      signal: request.signal,
    });

    if (response.status === 204 || response.status === 304) return undefined as T;
    const responseText = await response.text();
    if (!response.ok) {
      throw new ApiError(response.status, responseText || response.statusText);
    }
    if (!responseText) return undefined as T;

    const contentType = response.headers.get('content-type') ?? '';
    if (contentType.includes('json')) return JSON.parse(responseText) as T;
    return responseText as T;
  }
}
