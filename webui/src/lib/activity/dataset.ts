import type { ActivityWatchApiClient } from '../api/client';
import { ApiError } from '../api/errors';
import type { ActivityEvent, BucketMetadata, EventRange } from '../api/types';

export interface Dataset {
  buckets: Record<string, BucketMetadata>;
  events: Record<string, ActivityEvent[]>;
}

export async function loadDataset(
  client: ActivityWatchApiClient,
  range: EventRange,
  signal: AbortSignal,
  bucketId?: string,
): Promise<Dataset> {
  const all = await client.getBuckets(signal);
  if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
  if (bucketId && !Object.hasOwn(all, bucketId)) throw new ApiError(404, 'Источник не найден');
  const buckets = bucketId ? { [bucketId]: all[bucketId] } : all;
  const entries = await Promise.all(
    Object.keys(buckets).map(
      async (id) => [id, await client.getEvents(id, range, signal, 'dataset')] as const,
    ),
  );
  return { buckets, events: Object.fromEntries(entries) };
}
