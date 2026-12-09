import { ApiError, RequestSupersededError } from './errors';
import { HttpApiTransport } from './http-transport';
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

function decodeEvent(value: unknown): ActivityEvent {
  if (!validObject(value) || typeof value.timestamp !== 'string' ||
      !Number.isFinite(Date.parse(value.timestamp)) || typeof value.duration !== 'number' ||
      !Number.isFinite(value.duration) || value.duration < 0 || !validObject(value.data) ||
      !(typeof value.id === 'string' || (typeof value.id === 'number' && Number.isSafeInteger(value.id)))) {
    throw invalidResponse();
  }
  return value as unknown as ActivityEvent;
}

/** Read-only доступ к явно выбранному engine через тот же origin. */
export class NativeReadClient {
  constructor(private readonly transport: ApiTransport = new HttpApiTransport()) {}

  private async get(path: string, signal: AbortSignal, mode?: NativeMode) {
    abortIfNeeded(signal);
    const result = await this.transport.request<unknown>({ method: 'GET', path, signal });
    abortIfNeeded(signal);
    return requireNativeEnvelope(result, mode);
  }

  async getInfo(signal = new AbortController().signal): Promise<ServerInfo> {
    const result = await this.get('/v1/info', signal);
    if (!validObject(result.server) || typeof result.server.version !== 'string' ||
        typeof result.server.hostname !== 'string' || typeof result.server.testing !== 'boolean') {
      throw invalidResponse();
    }
    return result.server as unknown as ServerInfo;
  }

  async getBuckets(signal = new AbortController().signal): Promise<Record<string, BucketMetadata>> {
    const result = await this.get('/v1/buckets', signal);
    if (!validObject(result.buckets)) throw invalidResponse();
    return Object.fromEntries(Object.entries(result.buckets).map(([id, value]) => [id, decodeBucket(id, value)]));
  }

  async getEvents(bucketId: string, range: EventRange = {}, signal = new AbortController().signal): Promise<ActivityEvent[]> {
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
      const page = result.events.map(decodeEvent);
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
