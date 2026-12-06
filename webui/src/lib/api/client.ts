import { RequestCache } from './cache';
import { ApiError, RequestSupersededError } from './errors';
import type {
  ActivityEvent,
  ApiRequest,
  ApiTransport,
  BucketMetadata,
  EventRange,
  QueryRequest,
  QueryResult,
  ServerInfo,
  SettingsMap,
} from './types';

export interface ApiClientOptions {
  cacheMaxEntries?: number;
  cacheTtlMs?: number;
}

interface RequestOptions {
  lane?: string;
  cacheTtlMs?: number;
  signal?: AbortSignal;
}

function stableSerialize(value: unknown): string {
  if (value === undefined) return 'undefined';
  if (value === null || typeof value !== 'object') return JSON.stringify(value) ?? 'undefined';
  if (Array.isArray(value)) return `[${value.map(stableSerialize).join(',')}]`;

  const record = value as Record<string, unknown>;
  const fields = Object.keys(record)
    .sort()
    .map((key) => `${JSON.stringify(key)}:${stableSerialize(record[key])}`);
  return `{${fields.join(',')}}`;
}

export class ActivityWatchApiClient {
  private readonly cache: RequestCache;
  private readonly cacheTtlMs: number;
  private readonly controllers = new Map<string, AbortController>();
  private readonly mutationTails = new Map<string, Promise<void>>();
  private profileId = 'synthetic-profile';

  constructor(
    private readonly transport: ApiTransport,
    options: ApiClientOptions = {},
  ) {
    this.cacheTtlMs = options.cacheTtlMs ?? 30_000;
    this.cache = new RequestCache(options.cacheMaxEntries ?? 64);
  }

  get activeProfileId(): string {
    return this.profileId;
  }

  get cacheSize(): number {
    return this.cache.size;
  }

  getInfo(signal?: AbortSignal): Promise<ServerInfo> {
    return this.request('GET', '/0/info', undefined, { lane: 'info', signal });
  }

  getBuckets(signal?: AbortSignal): Promise<Record<string, BucketMetadata>> {
    return this.request('GET', '/0/buckets/', undefined, { lane: 'buckets', signal });
  }

  getBucket(bucketId: string, signal?: AbortSignal): Promise<BucketMetadata> {
    return this.request('GET', `/0/buckets/${encodeURIComponent(bucketId)}`, undefined, {
      lane: `bucket:${bucketId}`,
      signal,
    });
  }

  getEvents(
    bucketId: string,
    range: EventRange = {},
    signal?: AbortSignal,
    scope = 'default',
  ): Promise<ActivityEvent[]> {
    const params = new URLSearchParams();
    if (range.start) params.set('start', range.start);
    if (range.end) params.set('end', range.end);
    if (range.limit !== undefined) params.set('limit', String(range.limit));
    const suffix = params.size > 0 ? `?${params.toString()}` : '';
    return this.request(
      'GET',
      `/0/buckets/${encodeURIComponent(bucketId)}/events${suffix}`,
      undefined,
      { lane: `events:${bucketId}:${scope}`, signal },
    );
  }

  query(request: QueryRequest, scope = 'activity', signal?: AbortSignal): Promise<QueryResult[]> {
    return this.request('POST', '/0/query/', request, { lane: `activity-query:${scope}`, signal });
  }

  getSettings(signal?: AbortSignal): Promise<SettingsMap> {
    return this.request('GET', '/0/settings', undefined, { lane: 'settings', signal });
  }

  async setSetting(key: string, value: unknown): Promise<void> {
    const profileId = this.profileId;
    await this.withMutationLock(`setting:${profileId}:${key}`, async () => {
      try {
        await this.request<unknown>('POST', `/0/settings/${encodeURIComponent(key)}`, value, {
          cacheTtlMs: 0,
        });
      } finally {
        if (this.profileId === profileId) this.invalidateSettings();
        else this.invalidateData();
      }
    });
  }

  async insertEvents(bucketId: string, events: ActivityEvent[]): Promise<void> {
    const profileId = this.profileId;
    await this.withMutationLock(`events:${profileId}:${bucketId}`, async () => {
      try {
        await this.request<unknown>(
          'POST',
          `/0/buckets/${encodeURIComponent(bucketId)}/events`,
          events,
          { cacheTtlMs: 0 },
        );
      } finally {
        if (this.profileId === profileId) this.invalidateBucketEvents(bucketId);
        else this.invalidateData();
      }
    });
  }

  setProfile(profileId: string): void {
    if (profileId === this.profileId) return;
    this.profileId = profileId;
    this.invalidateData();
  }

  invalidateData(): void {
    for (const controller of this.controllers.values()) controller.abort();
    this.controllers.clear();
    this.cache.clear();
  }

  private invalidateSettings(): void {
    this.cancel('settings');
    this.cache.deleteWhere((key) => key.startsWith(`${this.profileId}|GET|/0/settings`));
  }

  private invalidateBucketEvents(bucketId: string): void {
    const encodedBucketId = encodeURIComponent(bucketId);
    this.cancel('buckets');
    this.cancel(`bucket:${bucketId}`);
    this.cancelPrefix(`events:${bucketId}:`);
    this.cancelPrefix('activity-query:');
    this.cache.deleteWhere(
      (key) =>
        key.startsWith(`${this.profileId}|GET|/0/buckets/|`) ||
        key.startsWith(`${this.profileId}|GET|/0/buckets/${encodedBucketId}|`) ||
        key.startsWith(`${this.profileId}|GET|/0/buckets/${encodedBucketId}/events`) ||
        key.startsWith(`${this.profileId}|POST|/0/query/`),
    );
  }

  cancel(lane: string): void {
    this.controllers.get(lane)?.abort();
    this.controllers.delete(lane);
  }

  private cancelPrefix(prefix: string): void {
    for (const lane of this.controllers.keys()) {
      if (lane.startsWith(prefix)) this.cancel(lane);
    }
  }

  private async withMutationLock<T>(key: string, operation: () => Promise<T>): Promise<T> {
    const previous = this.mutationTails.get(key);
    let release: () => void = () => undefined;
    const current = new Promise<void>((resolve) => {
      release = resolve;
    });
    this.mutationTails.set(key, current);
    if (previous) await previous;

    try {
      return await operation();
    } finally {
      release();
      if (this.mutationTails.get(key) === current) this.mutationTails.delete(key);
    }
  }

  private async request<T>(
    method: ApiRequest['method'],
    path: string,
    body?: unknown,
    options: RequestOptions = {},
  ): Promise<T> {
    const lane = options.lane;
    if (options.signal?.aborted) throw new RequestSupersededError();
    if (lane) this.cancel(lane);
    const controller = new AbortController();
    const abortFromCaller = (): void => controller.abort();
    options.signal?.addEventListener('abort', abortFromCaller, { once: true });
    if (lane) this.controllers.set(lane, controller);
    const ttlMs = options.cacheTtlMs ?? this.cacheTtlMs;

    try {
      // Тело некэшируемой мутации не сериализуется повторно для ключа кэша.
      const cacheKey = ttlMs > 0 ? `${this.profileId}|${method}|${path}|${stableSerialize(body)}` : undefined;
      if (cacheKey !== undefined) {
        const cached = this.cache.get<T>(cacheKey);
        if (cached !== undefined) return cached;
      }
      const request: ApiRequest = { method, path, body, signal: controller.signal };
      const result = await this.transport.request<T>(request);
      // Замена lane, явная отмена и смена профиля отменяют его контроллер.
      if (controller.signal.aborted) throw new RequestSupersededError();
      if (cacheKey !== undefined) this.cache.set(cacheKey, result, ttlMs);
      return structuredClone(result);
    } catch (error) {
      if (controller.signal.aborted) throw new RequestSupersededError();
      throw error;
    } finally {
      options.signal?.removeEventListener('abort', abortFromCaller);
      if (lane && this.controllers.get(lane) === controller) this.controllers.delete(lane);
    }
  }
}

export { ApiError, RequestSupersededError };
