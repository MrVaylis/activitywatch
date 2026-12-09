import type { ActivityWatchApiClient } from '../api/client';
import { ApiError } from '../api/errors';
import type { ActivityEvent, BucketMetadata, EventRange } from '../api/types';

export interface Dataset {
  buckets: Record<string, BucketMetadata>;
  events: Record<string, ActivityEvent[]>;
}

export async function loadDataset(
  client: Pick<ActivityWatchApiClient, 'getBuckets' | 'getEvents'>,
  range: EventRange,
  signal: AbortSignal,
  bucketId?: string,
): Promise<Dataset> {
  const all = await client.getBuckets(signal);
  if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
  if (bucketId && !Object.hasOwn(all, bucketId)) throw new ApiError(404, 'Источник не найден');
  const buckets = bucketId ? { [bucketId]: all[bucketId] } : all;
  // Не запускаем запросы для всех buckets одновременно: engine имеет
  // ограниченный пул datastore tasks. Общий предел защищает агрегаты UI.
  const entries: [string, ActivityEvent[]][] = [];
  let total = 0;
  let chars = 0;
  for (const id of Object.keys(buckets)) {
    if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
    const events = await client.getEvents(id, range, signal, 'dataset');
    total += events.length;
    chars += JSON.stringify(events).length;
    if (total > 20_000 || chars > 16 * 1024 * 1024) {
      throw new ApiError(422, 'Слишком большой диапазон событий. Уменьшите период.');
    }
    entries.push([id, events]);
  }
  return { buckets, events: Object.fromEntries(entries) };
}
