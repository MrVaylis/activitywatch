import type { ActivityWatchApiClient } from '../api/client';
import { ApiError } from '../api/errors';
import { NativeReadClient, type NativeMode } from '../api/native-data';
import type { ActivityEvent, BucketMetadata, EventRange } from '../api/types';

export interface Dataset {
  buckets: Record<string, BucketMetadata>;
  events: Record<string, ActivityEvent[]>;
  profileId?: string;
  sourceMode?: NativeMode;
}

export async function loadDataset(
  client: Pick<ActivityWatchApiClient, 'getBuckets' | 'getEvents'>,
  range: EventRange,
  signal: AbortSignal,
  bucketId?: string,
  include?: (bucket: BucketMetadata) => boolean,
  expectedProfile?: string,
  expectedMode?: NativeMode,
  readEvents?: (bucket: BucketMetadata) => boolean,
): Promise<Dataset> {
  const bound = client instanceof NativeReadClient ? await client.bind(signal, expectedProfile, expectedMode) : null;
  if (bound) client = bound;
  const all = await client.getBuckets(signal);
  if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
  if (bucketId && !Object.hasOwn(all, bucketId)) throw new ApiError(404, 'Источник не найден');
  const selected = bucketId ? { [bucketId]: all[bucketId] } : all;
  const buckets = include
    ? Object.fromEntries(Object.entries(selected).filter(([, bucket]) => include(bucket)))
    : selected;
  // Не запускаем запросы для всех buckets одновременно: engine имеет
  // ограниченный пул datastore tasks. Общий предел защищает агрегаты UI.
  const entries: [string, ActivityEvent[]][] = [];
  let total = 0;
  let chars = 0;
  for (const id of Object.keys(buckets)) {
    if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
    if (readEvents && !readEvents(buckets[id])) {
      entries.push([id, []]);
      continue;
    }
    const events = await client.getEvents(id, range, signal, 'dataset');
    total += events.length;
    chars += JSON.stringify(events).length;
    if (total > 20_000 || chars > 16 * 1024 * 1024) {
      throw new ApiError(422, 'Слишком большой диапазон событий. Уменьшите период.');
    }
    entries.push([id, events]);
  }
  return { buckets, events: Object.fromEntries(entries), ...(bound?.profileId ? { profileId: bound.profileId } : {}), ...(bound?.mode ? { sourceMode: bound.mode } : {}) };
}
