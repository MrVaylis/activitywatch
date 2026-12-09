import { ApiError } from './errors';
import { fixtureBuckets, fixtureEventsByBucket, fixtureInfo, fixtureSettings } from './fixtures';
import {
  aggregateRows,
  bounds,
  categoryName,
  clipEvent,
  clipEventToBounds,
  eventRows,
  fixtureDate,
  periodRange,
  selectRows,
} from '../activity/model';
import type { ActivityEvent, ApiRequest, ApiTransport, BucketMetadata, JsonValue } from './types';

export class FixtureTransport implements ApiTransport {
  private readonly buckets = structuredClone(fixtureBuckets);
  private readonly events = structuredClone(fixtureEventsByBucket);
  private readonly settings = structuredClone(fixtureSettings);

  async request<T>(request: ApiRequest): Promise<T> {
    if (request.signal.aborted) throw new DOMException('Request aborted', 'AbortError');
    const url = new URL(request.path, 'http://fixture.invalid');

    if (request.method === 'GET' && url.pathname === '/0/info') {
      return structuredClone(fixtureInfo) as T;
    }
    if (request.method === 'GET' && url.pathname === '/0/buckets/') {
      return structuredClone(this.bucketsWithCounts()) as T;
    }
    if (request.method === 'GET' && url.pathname === '/0/settings') {
      return structuredClone(this.settings) as T;
    }
    if (request.method === 'POST' && url.pathname.startsWith('/0/settings/')) {
      const key = decodeURIComponent(url.pathname.slice('/0/settings/'.length));
      Object.defineProperty(this.settings, key, {
        value: structuredClone(request.body) as JsonValue,
        writable: true,
        enumerable: true,
        configurable: true,
      });
      return structuredClone(this.settings[key]) as T;
    }
    if (request.method === 'POST' && url.pathname === '/0/query/') {
      const body = request.body as import('./types').QueryRequest | undefined;
      if (
        body?.query !== 'fixture:activity' ||
        !Array.isArray(body.timeperiods) ||
        body.timeperiods.length === 0
      ) {
        throw new ApiError(400, 'Only fixture:activity with explicit timeperiods is supported');
      }
      try {
        return body.timeperiods.map((period) => {
          const parts = period.split('/');
          const range =
            parts.length === 2
              ? { start: parts[0], end: parts[1] }
              : periodRange(period === 'today' ? 'day' : period, fixtureDate);
          bounds(range);
          const rows = selectRows(eventRows(this.buckets, this.events, range), {
            windowsOnly: true,
            host: typeof body.options?.host === 'string' ? body.options.host : undefined,
            search: typeof body.options?.search === 'string' ? body.options.search : undefined,
            excludeAfk: body.options?.excludeAfk === true,
          });
          return {
            duration: rows.reduce((total, row) => total + row.duration, 0),
            data: { categories: aggregateRows(rows, categoryName), fixture: true },
          };
        }) as T;
      } catch (error) {
        throw new ApiError(400, error instanceof Error ? error.message : 'Invalid fixture query');
      }
    }

    const eventMatch = url.pathname.match(/^\/0\/buckets\/([^/]+)\/events$/);
    if (request.method === 'GET' && eventMatch) {
      const bucketId = decodeURIComponent(eventMatch[1]);
      if (!Object.hasOwn(this.buckets, bucketId))
        throw new ApiError(404, `Unknown fixture bucket: ${bucketId}`);
      const range = {
        start: url.searchParams.get('start') ?? undefined,
        end: url.searchParams.get('end') ?? undefined,
      };
      let intervalBounds: [number, number];
      try {
        intervalBounds = bounds(range);
      } catch {
        throw new ApiError(400, 'Invalid fixture event range');
      }
      const filtered = this.events[bucketId].filter(
        (event) => clipEventToBounds(event, intervalBounds) !== null,
      );
      const limit = Number(url.searchParams.get('limit'));
      return structuredClone(
        Number.isFinite(limit) && limit > 0 ? filtered.slice(0, limit) : filtered,
      ) as T;
    }

    if (request.method === 'POST' && eventMatch) {
      const bucketId = decodeURIComponent(eventMatch[1]);
      if (!Object.hasOwn(this.buckets, bucketId))
        throw new ApiError(404, `Unknown fixture bucket: ${bucketId}`);
      const bucket = this.buckets[bucketId];
      if (!Array.isArray(request.body))
        throw new ApiError(400, 'Expected an array of synthetic events');

      const existing = this.events[bucketId];
      const ids = new Set(existing.map((event) => String(event.id)));
      let nextId = 1;
      const inserted = (request.body as ActivityEvent[]).map((event) => {
        if (
          !event ||
          !clipEvent(event, {}) ||
          !event.data ||
          typeof event.data !== 'object' ||
          Array.isArray(event.data)
        ) {
          throw new ApiError(400, 'Invalid synthetic event');
        }
        while (ids.has(String(nextId))) nextId++;
        const id = event.id ?? nextId++;
        if (ids.has(String(id))) throw new ApiError(409, 'Duplicate synthetic event ID');
        ids.add(String(id));
        return { ...structuredClone(event), id };
      });
      existing.push(...inserted);
      const latestTimestamp = inserted.reduce(
        (latest, event) => (event.timestamp > latest ? event.timestamp : latest),
        bucket.last_updated ?? bucket.created ?? '',
      );
      bucket.last_updated = latestTimestamp;
      bucket.data = { ...bucket.data, event_count: existing.length };
      return structuredClone(inserted) as T;
    }

    const bucketMatch = url.pathname.match(/^\/0\/buckets\/([^/]+)$/);
    if (request.method === 'GET' && bucketMatch) {
      const bucketId = decodeURIComponent(bucketMatch[1]);
      if (!Object.hasOwn(this.buckets, bucketId))
        throw new ApiError(404, `Unknown fixture bucket: ${bucketId}`);
      const bucket: BucketMetadata = this.bucketsWithCounts()[bucketId];
      return structuredClone(bucket) as T;
    }

    throw new ApiError(404, `No synthetic fixture for ${request.method} ${url.pathname}`);
  }

  private bucketsWithCounts(): Record<string, BucketMetadata> {
    return Object.fromEntries(
      Object.values(this.buckets).map((bucket) => [
        bucket.id,
        {
          ...bucket,
          data: { ...bucket.data, event_count: this.events[bucket.id].length },
        },
      ]),
    );
  }
}
