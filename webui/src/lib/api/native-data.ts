import { ApiError, RequestSupersededError } from './errors';
import { HttpApiTransport } from './http-transport';
import { downloadArchive, errorCode, uploadArchive, type Archive } from './native-archive';
import type { ActivityEvent, ApiTransport, BucketMetadata, EventRange, ServerInfo } from './types';

export type NativeMode = 'synthetic' | 'read_only' | 'durable';

export function requireNativeEnvelope(value: unknown, expected?: NativeMode): Record<string, unknown> & { mode: NativeMode } {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new ApiError(502, 'Несовместимый ответ native API v1');
  }
  const record = value as Record<string, unknown>;
  if (record.api_version !== 'v1' || typeof record.mode !== 'string' || !['synthetic', 'read_only', 'durable'].includes(record.mode)) {
    throw new ApiError(502, 'Несовместимый ответ native API v1');
  }
  if (expected !== undefined && expected !== record.mode) {
    throw new ApiError(409, 'Режим backend изменился во время запроса. Обновите страницу.');
  }
  return record as Record<string, unknown> & { mode: NativeMode };
}

const MAX_EVENTS = 20_000;
const MAX_DATA_CHARS = 16 * 1024 * 1024;
const MAX_I64 = 9223372036854775807n;

export function validNativeId(value: unknown): value is string {
  return typeof value === 'string' && /^[1-9]\d{0,18}$/.test(value) && BigInt(value) <= MAX_I64;
}
export function validNativeDuration(value: unknown): value is string {
  return typeof value === 'string' && /^(?:0|[1-9]\d{0,18})$/.test(value) && BigInt(value) <= MAX_I64;
}
export function validNativeProfile(value: unknown): value is string {
  return typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);
}

function abortIfNeeded(signal: AbortSignal): void {
  if (signal.aborted) throw new RequestSupersededError();
}

function invalidResponse(): ApiError {
  return new ApiError(502, 'Некорректные данные native API v1');
}

function validObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function decodeBucket(id: string, value: unknown): BucketMetadata {
  if (!validObject(value) || value.id !== id || typeof value.type !== 'string' ||
      typeof value.client !== 'string' || typeof value.hostname !== 'string' ||
      !validObject(value.data)) throw invalidResponse();
  return {
    ...value,
    id,
    name: typeof value.name === 'string' ? value.name : id,
    created: typeof value.created === 'string' ? value.created : null,
    last_updated: typeof value.last_updated === 'string' ? value.last_updated : undefined,
  } as BucketMetadata;
}

function decodeEvent(value: unknown, profileId?: string): ActivityEvent {
  if (!validObject(value) || typeof value.timestamp !== 'string' ||
      !Number.isFinite(Date.parse(value.timestamp)) || typeof value.duration !== 'number' ||
      !Number.isFinite(value.duration) || value.duration < 0 || !validObject(value.data) ||
      !validNativeId(value.id_str) || !validNativeDuration(value.duration_ns) ||
      !((typeof value.id === 'number' && Number.isInteger(value.id) && value.id === Number(value.id_str)) || value.id === value.id_str) ||
      Math.abs(value.duration - Number(value.duration_ns) / 1e9) > Math.max(1, value.duration) * Number.EPSILON) {
    throw invalidResponse();
  }
  return { ...value, id: value.id_str, profile_id: profileId } as unknown as ActivityEvent;
}

/** Read-only доступ к явно выбранному engine через тот же origin. */
export class NativeReadClient {
  constructor(private readonly transport: ApiTransport = new HttpApiTransport(), private readonly binding?: { mode: NativeMode; profileId?: string }) {}

  get profileId(): string | undefined { return this.binding?.profileId; }
  get mode(): NativeMode | undefined { return this.binding?.mode; }

  async exportFile(signal: AbortSignal, research: boolean, progress: (text: string) => void,
      bucket?: string, forceArchive = false): Promise<string | Blob> {
    if (!this.profileId || this.mode !== 'durable') throw invalidResponse();
    if (!forceArchive) {
      try {
        return await this.exportJson(signal, research, bucket);
      } catch (reason) {
        if (errorCode(reason) !== 'export_limit_exceeded') throw reason;
      }
    }
    abortIfNeeded(signal);
    return downloadArchive(this.transport, this.profileId, signal, research, progress, bucket);
  }

  async importArchive(signal: AbortSignal, research: boolean, progress: (text: string) => void,
      archive: Archive, committing: () => void): Promise<void> {
    if (!this.profileId || this.mode !== 'durable') throw invalidResponse();
    return uploadArchive(this.transport, this.profileId, signal, research, progress, archive, committing);
  }

  async exportCsv(signal: AbortSignal, bucket: string): Promise<string> {
    abortIfNeeded(signal);
    if (!this.profileId || this.mode !== 'durable' || !bucket || /[/\\]/.test(bucket) ||
        bucket === '.' || bucket === '..') throw invalidResponse();
    // Без limit Engine проверяет переполнение до выдачи файла.
    const result = await this.transport.request<unknown>({
      method: 'GET', path: '/v1/profile-bound/buckets/' + encodeURIComponent(bucket) + '/export/csv',
      profileId: this.profileId, signal, exportFormat: 'native-csv',
    });
    abortIfNeeded(signal);
    if (typeof result !== 'string' || !/^id,timestamp,duration(?:,|\r\n)/.test(result) ||
        !result.endsWith('\r\n')) throw invalidResponse();
    if (result === 'id,timestamp,duration\r\n') throw new ApiError(422, 'В источнике нет событий.');
    return result;
  }

  async exportJson(signal: AbortSignal, research: boolean, bucket?: string): Promise<string> {
    if (!this.profileId || this.mode !== 'durable') throw invalidResponse();
    if (bucket !== undefined && (!bucket || /[/\\]/.test(bucket) || bucket === '.' || bucket === '..'))
      throw invalidResponse();
    const prefix = bucket === undefined ? '' : `buckets/${encodeURIComponent(bucket)}/`;
    const result = await this.transport.request<unknown>({
      method: 'GET', path: `/v1/profile-bound/${prefix}export`, profileId: this.profileId,
      signal, exportFormat: research ? 'research-json' : 'native-json',
    });
    if (typeof result !== 'string' || !result.trim()) throw invalidResponse();
    return result;
  }

  private validateIdentity(result: Record<string, unknown> & { mode: NativeMode }) {
    if (result.mode === 'durable') {
      if (!validNativeProfile(result.profile_id) || result.durable_writes !== true) throw invalidResponse();
      return result.profile_id;
    }
    if (result.profile_id != null || result.durable_writes === true) throw invalidResponse();
    return undefined;
  }

  async bind(signal: AbortSignal, expectedProfile?: string, expectedMode?: NativeMode): Promise<NativeReadClient> {
    if (this.binding) {
      if (expectedProfile !== undefined && expectedProfile !== this.profileId) throw new ApiError(409, 'Профиль изменился.');
      if (expectedMode !== undefined && expectedMode !== this.mode) throw new ApiError(409, 'Режим источника изменился.');
      return this;
    }
    const info = await this.get('/v1/info', signal);
    const profileId = this.validateIdentity(info);
    if (expectedProfile !== undefined && expectedProfile !== profileId) throw new ApiError(409, 'Профиль изменился.');
    if (expectedMode !== undefined && expectedMode !== info.mode) throw new ApiError(409, 'Режим источника изменился.');
    return new NativeReadClient(this.transport, { mode: info.mode, profileId });
  }

  private async get(path: string, signal: AbortSignal, mode?: NativeMode) {
    abortIfNeeded(signal);
    const profileId = this.profileId;
    const boundPath = profileId ? `/v1/profile-bound/${path.slice('/v1/'.length)}` : path;
    const result = await this.transport.request<unknown>({ method: 'GET', path: boundPath, signal, profileId });
    abortIfNeeded(signal);
    const envelope = requireNativeEnvelope(result, this.binding?.mode ?? mode);
    if (profileId && envelope.profile_id !== undefined && envelope.profile_id !== profileId) throw invalidResponse();
    return envelope;
  }

  async getInfo(signal = new AbortController().signal): Promise<ServerInfo> {
    const result = await this.get('/v1/info', signal);
    this.validateIdentity(result);
    if (!validObject(result.server) || typeof result.server.version !== 'string' ||
        typeof result.server.hostname !== 'string' || typeof result.server.testing !== 'boolean') {
      throw invalidResponse();
    }
    return result.server as unknown as ServerInfo;
  }

  async getBuckets(signal = new AbortController().signal): Promise<Record<string, BucketMetadata>> {
    if (!this.binding) return (await this.bind(signal)).getBuckets(signal);
    const result = await this.get('/v1/buckets', signal);
    if (!validObject(result.buckets)) throw invalidResponse();
    return Object.fromEntries(Object.entries(result.buckets).map(([id, value]) => [id, decodeBucket(id, value)]));
  }

  async getEvents(bucketId: string, range: EventRange = {}, signal = new AbortController().signal): Promise<ActivityEvent[]> {
    if (!this.binding) return (await this.bind(signal)).getEvents(bucketId, range, signal);
    const path = `/v1/buckets/${encodeURIComponent(bucketId)}/events`;
    if (range.limit !== undefined && (!Number.isSafeInteger(range.limit) || range.limit < 0)) {
      throw new ApiError(400, 'Некорректный limit');
    }
    if (range.limit === 0) return [];
    const events: ActivityEvent[] = [];
    const seen = new Set<string>();
    const ids = new Set<string>();
    const max = range.limit ?? MAX_EVENTS;
    let mode: NativeMode | undefined;
    let cursor: string | null = null;
    let chars = 0;
    do {
      const limit = Math.min(100, max - events.length);
      const params = new URLSearchParams({ limit: String(limit) });
      if (range.start !== undefined) params.set('start', range.start);
      if (range.end !== undefined) params.set('end', range.end);
      if (cursor !== null) params.set('cursor', cursor);
      const result = await this.get(`${path}?${params}`, signal, mode);
      mode = result.mode;
      if (!Array.isArray(result.events) || result.events.length > limit ||
          !(result.next_cursor === null || typeof result.next_cursor === 'string')) throw invalidResponse();
      const page = result.events.map((event) => decodeEvent(event, this.profileId));
      for (const event of page) {
        const id = String(event.id);
        if (ids.has(id)) throw new ApiError(409, 'Данные изменились во время чтения. Повторите запрос.');
        ids.add(id);
      }
      events.push(...page);
      chars += JSON.stringify(page).length;
      cursor = result.next_cursor;
      if (chars > MAX_DATA_CHARS || events.length > MAX_EVENTS ||
          (cursor !== null && events.length === MAX_EVENTS && range.limit === undefined)) {
        throw new ApiError(422, 'Слишком большой диапазон событий. Уменьшите период.');
      }
      if (cursor !== null && (!page.length || !cursor || seen.has(cursor))) throw invalidResponse();
      if (cursor !== null) seen.add(cursor);
    } while (cursor !== null && events.length < max);
    return events;
  }

  invalidateData(): void {
    // Native ответы не кешируются; текущий запрос отменяет его владелец.
  }
}
