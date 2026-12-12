import type { ActivityWatchApiClient } from '../api/client';
import type { ActivityEvent, BucketMetadata, EventRange } from '../api/types';
import { NativeM6Client, safeM6Error } from '../api/native-m6';
import { loadDataset, type Dataset } from './dataset';
import type { CategoryConfig } from './m6-model';
import { hostSelection } from './m6-model';
import type { CategoryJob } from './m6-category-worker';

export interface M6Dataset extends Dataset {
  categories?: ReadonlyMap<ActivityEvent, string>;
  hostOrder: string[];
  warnings: string[];
  settingsComplete: boolean;
  privateMetadataAvailable: boolean;
}

export function classify(
  dataset: Dataset,
  config: CategoryConfig,
  signal: AbortSignal,
): Promise<ReadonlyMap<ActivityEvent, string> | undefined> {
  const rules = config.active_set_ids.flatMap(
    (id) => config.sets.find((set) => set.id === id)?.categories ?? [],
  );
  if (!rules.some((rule) => rule.rule.type === 'regex')) return Promise.resolve(undefined);
  const events = Object.values(dataset.buckets)
    .filter((bucket) => bucket.type === 'currentwindow')
    .flatMap((bucket) => dataset.events[bucket.id] ?? []);
  if (!events.length) return Promise.resolve(new Map());
  const values = events.map((event) =>
    Object.values(event.data).filter((value): value is string => typeof value === 'string'),
  );
  // Не обрезаем строки: это могло бы незаметно изменить результаты regex.
  if (
    values.some((entry) => entry.some((value) => value.length > 16384)) ||
    events.length * rules.length > 2_000_000
  )
    return Promise.reject(
      new Error('Превышен бюджет локальной категоризации. Уменьшите диапазон или число правил.'),
    );
  if (signal.aborted) return Promise.reject(new DOMException('Request aborted', 'AbortError'));
  return new Promise((resolve, reject) => {
    let worker: Worker;
    try {
      worker = new Worker(new URL('./m6-category-worker.ts', import.meta.url), { type: 'module' });
    } catch {
      reject(new Error('Локальная категоризация недоступна.'));
      return;
    }
    let finished = false;
    function finish(error?: Error, categories?: string[]) {
      if (finished) return;
      finished = true;
      clearTimeout(timeout);
      signal.removeEventListener('abort', abort);
      worker.terminate();
      if (error) reject(error);
      else resolve(new Map(events.map((event, index) => [event, categories![index]])));
    }
    const abort = () => finish(new DOMException('Request aborted', 'AbortError'));
    const timeout = setTimeout(
      () => finish(new Error('Локальная категоризация превысила лимит 3 с.')),
      3000,
    );
    signal.addEventListener('abort', abort, { once: true });
    worker.onmessage = (message: MessageEvent<unknown>) => {
      const result = message.data as { categories?: unknown } | null;
      const categories = result?.categories;
      if (
        !Array.isArray(categories) ||
        categories.length !== events.length ||
        !categories.every((item) => typeof item === 'string')
      )
        finish(new Error('Не удалось применить правила категорий.'));
      else finish(undefined, categories);
    };
    worker.onerror = () => finish(new Error('Локальная категоризация недоступна.'));
    try {
      worker.postMessage({ rules, values } satisfies CategoryJob);
    } catch {
      finish(new Error('Не удалось передать данные локальному worker.'));
    }
  });
}

export async function loadM6Dataset(
  api: Pick<ActivityWatchApiClient, 'getBuckets' | 'getEvents'>,
  range: EventRange,
  signal: AbortSignal,
  native: boolean,
  classifyWindows: boolean,
  bucketId?: string,
  include?: (bucket: BucketMetadata) => boolean,
  windowHost?: string,
): Promise<M6Dataset> {
  const selected = windowHost && windowHost !== '@all'
    ? new Set(hostSelection(windowHost, [])) : null;
  const dataset = await loadDataset(
    api, range, signal, bucketId, include, undefined, undefined,
    windowHost ? (bucket) => ['currentwindow', 'afkstatus'].includes(bucket.type) &&
      (!selected || selected.has(bucket.hostname) || windowHost === bucket.hostname) : undefined,
  );
  const result: M6Dataset = { ...dataset, hostOrder: [], warnings: [], settingsComplete: !native, privateMetadataAvailable: !native };
  if (!native) return result;
  if (!dataset.profileId) {
    result.warnings.push('Подтверждённый durable-профиль отсутствует. Итоговые агрегаты недоступны.');
    return result;
  }
  const client = new NativeM6Client();
  let preferencesLoaded = false;
  let categoriesLoaded = !classifyWindows;
  const preferences = client
    .read('preferences', signal, dataset.profileId)
    .then((snapshot) => {
      result.hostOrder = snapshot.value.hostOrder;
      preferencesLoaded = true;
    })
    .catch((error) => {
      if (!signal.aborted) result.warnings.push(`Приоритет профиля: ${safeM6Error(error).message}`);
    });
  const categories = classifyWindows
    ? client
        .read('categories', signal, dataset.profileId)
        .then(async (snapshot) => {
          try {
            result.categories = await classify(dataset, snapshot.value, signal);
            categoriesLoaded = true;
          } catch (error) {
            if (!signal.aborted)
              result.warnings.push(
                error instanceof Error ? error.message : 'Локальная категоризация недоступна.',
              );
          }
        })
        .catch((error) => {
          if (!signal.aborted)
            result.warnings.push(`Категории профиля: ${safeM6Error(error).message}`);
        })
    : Promise.resolve();
  await Promise.all([preferences, categories]);
  if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
  result.settingsComplete = preferencesLoaded && categoriesLoaded;
  return result;
}
