import { ApiError } from './errors';
import { fixtureBuckets, fixtureEvents, fixtureInfo, fixtureSettings } from './fixtures';
import type { ActivityEvent, ApiRequest, ApiTransport, BucketMetadata, JsonValue } from './types';

export class FixtureTransport implements ApiTransport {
  private readonly buckets = structuredClone(fixtureBuckets);
  private readonly events = structuredClone(fixtureEvents);
  private readonly settings = structuredClone(fixtureSettings);
  private nextEventId = Math.max(...this.events.map((event) => Number(event.id ?? 0))) + 1;

  async request<T>(request: ApiRequest): Promise<T> {
    if (request.signal.aborted) throw new DOMException('Request aborted', 'AbortError');
    const url = new URL(request.path, 'http://fixture.invalid');

    if (request.method === 'GET' && url.pathname === '/0/info') {
      return structuredClone(fixtureInfo) as T;
    }
    if (request.method === 'GET' && url.pathname === '/0/buckets/') {
      return structuredClone(this.buckets) as T;
    }
    if (request.method === 'GET' && url.pathname === '/0/settings') {
      return structuredClone(this.settings) as T;
    }
    if (request.method === 'POST' && url.pathname.startsWith('/0/settings/')) {
      const key = decodeURIComponent(url.pathname.slice('/0/settings/'.length));
      this.settings[key] = structuredClone(request.body) as JsonValue;
      return structuredClone(this.settings[key]) as T;
    }
    if (request.method === 'POST' && url.pathname === '/0/query/') {
      return [
        {
          duration: 9000,
          data: {
            categories: [
              { name: 'Development', duration: 5400 },
              { name: 'Research', duration: 3600 },
            ],
            fixture: true,
          },
        },
      ] as T;
    }

    const eventMatch = url.pathname.match(/^\/0\/buckets\/([^/]+)\/events$/);
    if (request.method === 'GET' && eventMatch) {
      const bucketId = decodeURIComponent(eventMatch[1]);
      if (!this.buckets[bucketId]) throw new ApiError(404, `Unknown fixture bucket: ${bucketId}`);
      const start = url.searchParams.get('start');
      const end = url.searchParams.get('end');
      const startTime = start ? Date.parse(start) : Number.NEGATIVE_INFINITY;
      const endTime = end ? Date.parse(end) : Number.POSITIVE_INFINITY;
      const filtered = this.events.filter((event) => {
        const timestamp = Date.parse(event.timestamp);
        return timestamp >= startTime && timestamp <= endTime;
      });
      const limit = Number(url.searchParams.get('limit'));
      return structuredClone(
        Number.isFinite(limit) && limit > 0 ? filtered.slice(0, limit) : filtered,
      ) as T;
    }

    if (request.method === 'POST' && eventMatch) {
      const bucketId = decodeURIComponent(eventMatch[1]);
      const bucket = this.buckets[bucketId];
      if (!bucket) throw new ApiError(404, `Unknown fixture bucket: ${bucketId}`);
      if (!Array.isArray(request.body))
        throw new ApiError(400, 'Expected an array of synthetic events');

      const inserted = (request.body as ActivityEvent[]).map((event) => ({
        ...structuredClone(event),
        id: event.id ?? this.nextEventId++,
      }));
      this.events.push(...inserted);
      const latestTimestamp = inserted.reduce(
        (latest, event) => (event.timestamp > latest ? event.timestamp : latest),
        bucket.last_updated ?? bucket.created,
      );
      bucket.last_updated = latestTimestamp;
      bucket.data = { ...bucket.data, event_count: this.events.length };
      return structuredClone(inserted) as T;
    }

    const bucketMatch = url.pathname.match(/^\/0\/buckets\/([^/]+)$/);
    if (request.method === 'GET' && bucketMatch) {
      const bucketId = decodeURIComponent(bucketMatch[1]);
      const bucket: BucketMetadata | undefined = this.buckets[bucketId];
      if (!bucket) throw new ApiError(404, `Unknown fixture bucket: ${bucketId}`);
      return structuredClone(bucket) as T;
    }

    throw new ApiError(404, `No synthetic fixture for ${request.method} ${url.pathname}`);
  }
}
