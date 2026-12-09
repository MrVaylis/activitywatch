import { ApiError } from './errors';
import type { ApiRequest, ApiTransport } from './types';

export class HttpApiTransport implements ApiTransport {
  constructor(
    private readonly baseUrl = '/api',
    private readonly bearerToken?: string,
    private readonly fetcher: typeof fetch = fetch.bind(globalThis),
    private readonly attachedProfile: unknown = (globalThis as { __AW_NATIVE_PROFILE_ID?: unknown }).__AW_NATIVE_PROFILE_ID,
  ) {}

  async request<T>(request: ApiRequest): Promise<T> {
    const headers = new Headers();
    let path = request.path;
    let profileId = request.profileId;
    if (this.attachedProfile !== undefined) {
      if (typeof this.attachedProfile !== 'string' || !/^[a-f0-9]{32}$/.test(this.attachedProfile) ||
          (profileId !== undefined && profileId !== this.attachedProfile) || !path.startsWith('/v1/')) {
        throw new ApiError(409, 'Запрос не соответствует выбранному native профилю.');
      }
      profileId = this.attachedProfile;
      if (!path.startsWith('/v1/profile-bound/')) path = `/v1/profile-bound/${path.slice(4)}`;
    }
    if (request.body !== undefined) headers.set('Content-Type', 'application/json');
    if (profileId !== undefined) headers.set('X-AW-Profile-Id', profileId);
    if (this.bearerToken) headers.set('Authorization', `Bearer ${this.bearerToken}`);

    const response = await this.fetcher(`${this.baseUrl.replace(/\/$/, '')}${path}`, {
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
