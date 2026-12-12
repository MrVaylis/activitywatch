import { ApiError } from './errors';
import type { ApiRequest, ApiTransport } from './types';

function parseWithExactIntegers(text: string): unknown {
  // Сначала проверяем исходный JSON, чтобы замена не легализовала, например, ключ без кавычек.
  const parsed: unknown = JSON.parse(text);
  if (!/\d{16}/.test(text)) return parsed;

  // Пропускаем строки целиком, включая экранированные кавычки. Дроби и экспоненты
  // остаются числами. Берём цифры из ответа, пока они доступны без округления.
  const tokens = /"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  const exact = text.replace(tokens, (token) => {
    if (token[0] === '"' || token.length < 16 || /[.eE]/.test(token)) return token;
    return Number.isSafeInteger(Number(token)) ? token : '"' + token + '"';
  });
  return exact === text ? parsed : JSON.parse(exact);
}

export class HttpApiTransport implements ApiTransport {
  constructor(
    private readonly baseUrl = '/api',
    private readonly bearerToken?: string,
    private readonly fetcher: typeof fetch = fetch.bind(globalThis),
    private readonly attachedProfile: unknown = (globalThis as { __AW_NATIVE_PROFILE_ID?: unknown }).__AW_NATIVE_PROFILE_ID,
    private readonly attachedVersion: unknown = (globalThis as { __AW_NATIVE_PRODUCT_VERSION?: unknown }).__AW_NATIVE_PRODUCT_VERSION,
  ) {}

  async request<T>(request: ApiRequest): Promise<T> {
    const headers = new Headers();
    let path = request.path;
    let profileId = request.profileId;
    let version: string | undefined;
    if (this.attachedProfile !== undefined || this.attachedVersion !== undefined) {
      if (typeof this.attachedProfile !== 'string' || !/^[a-f0-9]{32}$/.test(this.attachedProfile) ||
          typeof this.attachedVersion !== 'string' || !/^[0-9A-Za-z.+-]{1,96}$/.test(this.attachedVersion) ||
          (profileId !== undefined && profileId !== this.attachedProfile) || !path.startsWith('/v1/') ||
          !['/api', '/api/'].includes(this.baseUrl)) {
        throw new ApiError(409, 'Запрос не соответствует выбранному native профилю.');
      }
      profileId = this.attachedProfile;
      version = this.attachedVersion;
      if (path.startsWith('/v1/profile-bound/')) path = `/v1/version-bound/${path.slice('/v1/profile-bound/'.length)}`;
      else if (!path.startsWith('/v1/version-bound/')) path = `/v1/version-bound/${path.slice(4)}`;
      // Fetch normalizes dot segments (including encoded dots) and backslashes.
      // Never let normalization turn a pinned request into a legacy route.
      const normalized = new URL(`/api${path}`, 'http://127.0.0.1');
      if (normalized.origin !== 'http://127.0.0.1' || !normalized.pathname.startsWith('/api/v1/version-bound/')) {
        throw new ApiError(409, 'Запрос не соответствует выбранному native профилю.');
      }
    }
    if (request.body !== undefined || request.rawJson !== undefined) headers.set('Content-Type', 'application/json');
    if (profileId !== undefined) headers.set('X-AW-Profile-Id', profileId);
    if (version !== undefined) headers.set('X-AW-Product-Version', version);
    if (this.bearerToken) headers.set('Authorization', `Bearer ${this.bearerToken}`);

    const response = await this.fetcher(`${this.baseUrl.replace(/\/$/, '')}${path}`, {
      method: request.method,
      headers,
      body: request.rawJson ?? (request.body === undefined ? undefined : JSON.stringify(request.body)),
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error',
      signal: request.signal,
    });

    if (version !== undefined && response.headers.get('X-AW-Product-Version') !== version) {
      if (response.status === 401) throw new ApiError(401, 'Native API требует отдельной авторизации.');
      throw new ApiError(409, 'Версия выбранного native Engine не подтверждена.');
    }
    if (response.status === 204 || response.status === 304) return undefined as T;
    const responseText = request.exportFormat && response.ok
      ? new TextDecoder('utf-8', { fatal: true }).decode(await response.arrayBuffer())
      : await response.text();
    if (!response.ok) {
      throw new ApiError(response.status, responseText || response.statusText);
    }
    if (!responseText) return undefined as T;

    const contentType = response.headers.get('content-type') ?? '';
    if (request.exportFormat) {
      if (response.status !== 200) throw new ApiError(502, 'Получен неполный файл.');
      if (request.exportFormat === 'native-csv') {
        if (!/^text\/csv;\s*charset=utf-8$/i.test(contentType) ||
            response.headers.get('content-disposition') !== 'attachment; filename="aw-bucket-export.csv"' ||
            response.headers.has('x-aw-export-policy')) throw new ApiError(502, 'Ожидался файл CSV в UTF-8.');
        return responseText as T;
      }
      if (!contentType.startsWith('application/json') ||
          !response.headers.get('content-disposition')?.startsWith('attachment;') ||
          (request.exportFormat === 'research-json' &&
            response.headers.get('x-aw-export-policy') !== 'research-v1')) {
        throw new ApiError(409, 'Политика экспорта выбранного профиля не подтверждена.');
      }
      // Не пересобираем JSON в JavaScript, чтобы сохранить точность ID и интервалов.
      return responseText as T;
    }
    if (contentType.includes('json')) {
      return (request.preserveLargeIntegers ? parseWithExactIntegers(responseText) : JSON.parse(responseText)) as T;
    }
    return responseText as T;
  }
}
