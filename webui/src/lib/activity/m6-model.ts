import type { ActivityEvent, BucketMetadata } from '../api/types';
import { aggregateRows, categoryName, type EventRow, type Group } from './model';

export function shouldResetSavedViewFilters(
  applied: { profileId: string; viewId: string } | null,
  profileId: string | undefined,
  viewId: string | undefined,
  confirmedMissing: boolean,
): boolean {
  return applied !== null && (applied.profileId !== profileId || applied.viewId !== viewId || confirmedMissing);
}

/** Приоритет задаётся явно: первый источник получает пересекающееся время. */
export function resolveOverlap(rows: EventRow[], hostOrder: string[]): EventRow[] {
  const rank = new Map(hostOrder.map((host, index) => [host, index]));
  const ordered = rows
    .map((row, index) => ({ row, index }))
    .sort(
      (a, b) =>
        (rank.get(a.row.bucket.hostname) ?? hostOrder.length) -
          (rank.get(b.row.bucket.hostname) ?? hostOrder.length) ||
        a.row.start - b.row.start ||
        a.row.bucket.id.localeCompare(b.row.bucket.id) ||
        a.index - b.index,
    );
  const boundaries = ordered.flatMap(({ row }, index) =>
    row.start < row.end
      ? [
          { at: row.start, index, begin: true },
          { at: row.end, index, begin: false },
        ]
      : [],
  );
  boundaries.sort((a, b) => a.at - b.at);
  const heap: number[] = [];
  const active = new Set<number>();
  function push(value: number) {
    let child = heap.length;
    heap.push(value);
    while (child > 0) {
      const parent = Math.floor((child - 1) / 2);
      if (heap[parent] <= value) break;
      heap[child] = heap[parent];
      child = parent;
    }
    heap[child] = value;
  }
  function pop() {
    const tail = heap.pop();
    if (tail === undefined || !heap.length) return;
    let parent = 0;
    while (parent * 2 + 1 < heap.length) {
      let child = parent * 2 + 1;
      if (child + 1 < heap.length && heap[child + 1] < heap[child]) child++;
      if (heap[child] >= tail) break;
      heap[parent] = heap[child];
      parent = child;
    }
    heap[parent] = tail;
  }
  const result: EventRow[] = [];
  let cursor = 0;
  let previousWinner = -1;
  while (cursor < boundaries.length) {
    const at = boundaries[cursor].at;
    while (cursor < boundaries.length && boundaries[cursor].at === at) {
      const boundary = boundaries[cursor++];
      if (boundary.begin) {
        active.add(boundary.index);
        push(boundary.index);
      } else active.delete(boundary.index);
    }
    while (heap.length && !active.has(heap[0])) pop();
    const end = boundaries[cursor]?.at;
    if (end === undefined || !heap.length) {
      previousWinner = -1;
      continue;
    }
    const winner = heap[0];
    const last = result.at(-1);
    if (previousWinner === winner && last?.end === at) {
      last.end = end;
      last.duration = (end - last.start) / 1000;
    } else result.push({ ...ordered[winner].row, start: at, end, duration: (end - at) / 1000 });
    previousWinner = winner;
  }
  // Нулевые lifecycle events не влияют на сумму, но остаются доступны.
  return [...result, ...rows.filter((row) => row.start === row.end)].sort(
    (a, b) => a.start - b.start,
  );
}

export function hostSelection(param: string, known: string[]): string[] {
  if (param === '@all') return known;
  if (known.includes(param)) return [param];
  if (!param.startsWith('@devices:')) return [param];
  const decode = (value: string) => {
    try {
      return decodeURIComponent(value);
    } catch {
      return value;
    }
  };
  return [...new Set(param.slice('@devices:'.length).split(',').map(decode))];
}

export function categoryPath(row: EventRow): string {
  return categoryName(row);
}

export function categoryGraph(
  rows: EventRow[],
  depth: number,
  excludeUncategorized: boolean,
): Group[] {
  return aggregateRows(
    rows.filter((row) => !excludeUncategorized || categoryPath(row) !== 'Без категории'),
    (row) => categoryPath(row).split(' / ').slice(0, depth).join(' / '),
  );
}

export interface CategoryEdge {
  from: string;
  to: string;
  count: number;
}
export function categoryTransitions(
  rows: EventRow[],
  depth: number,
  excludeUncategorized: boolean,
): CategoryEdge[] {
  const edges = new Map<string, CategoryEdge>();
  let previous: string | null = null;
  for (const row of rows) {
    if (row.duration <= 0) continue;
    const category = categoryPath(row);
    if (excludeUncategorized && category === 'Без категории') {
      previous = null;
      continue;
    }
    const next = category.split(' / ').slice(0, depth).join(' / ');
    if (previous !== null && previous !== next) {
      const key = JSON.stringify([previous, next]);
      const edge = edges.get(key) ?? { from: previous, to: next, count: 0 };
      edge.count++;
      edges.set(key, edge);
    }
    previous = next;
  }
  return [...edges.values()].sort(
    (a, b) => b.count - a.count || a.from.localeCompare(b.from) || a.to.localeCompare(b.to),
  );
}

export interface HourStatus {
  start: number;
  active: number;
  afk: number;
}
export function afkHours(rows: EventRow[], start: number, hours: number): HourStatus[] {
  const hourMs = 3_600_000;
  const result = Array.from({ length: hours }, (_, index) => ({
    start: start + index * hourMs,
    active: 0,
    afk: 0,
  }));
  for (const row of rows) {
    const status = row.event.data.status;
    if (status !== 'afk' && status !== 'not-afk') continue;
    const first = Math.max(0, Math.floor((row.start - start) / hourMs));
    const last = Math.min(hours, Math.ceil((row.end - start) / hourMs));
    for (let index = first; index < last; index++) {
      const item = result[index];
      const seconds =
        Math.max(0, Math.min(row.end, item.start + hourMs) - Math.max(row.start, item.start)) /
        1000;
      if (status === 'afk') item.afk += seconds;
      else item.active += seconds;
    }
  }
  return result;
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

export function isEvent(value: unknown): value is ActivityEvent {
  return (
    isRecord(value) &&
    typeof value.timestamp === 'string' &&
    Number.isFinite(Date.parse(value.timestamp)) &&
    typeof value.duration === 'number' &&
    Number.isFinite(value.duration) &&
    value.duration >= 0 &&
    Number.isFinite(Date.parse(value.timestamp) + value.duration * 1000) &&
    isRecord(value.data) &&
    (value.id === undefined ||
      typeof value.id === 'string' ||
      (typeof value.id === 'number' && Number.isSafeInteger(value.id)))
  );
}

export interface ImportBucket extends Pick<
  BucketMetadata,
  'id' | 'type' | 'client' | 'hostname' | 'data'
> {
  created?: string | null;
  metadata?: { start?: string | null; end?: string | null };
  events: (ActivityEvent & { duration_ns?: string })[];
}

export interface ImportData {
  buckets: Record<string, ImportBucket>;
}

/** Не теряем дубли ключей и целые числа вне безопасного диапазона JS при импорте. */
export function parseStrictJson(text: string): unknown {
  const parsed: unknown = JSON.parse(text);
  const tokens = /"(?:[^"\\]|\\.)*"|[{}\[\]]|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  const stack: (Set<string> | null)[] = [];
  for (const match of text.matchAll(tokens)) {
    const token = match[0];
    if (token === '{') stack.push(new Set());
    else if (token === '[') stack.push(null);
    else if (token === '}' || token === ']') stack.pop();
    else if (token.startsWith('"')) {
      let end = match.index! + token.length;
      while (end < text.length && /\s/.test(text[end])) end++;
      if (text[end] === ':') {
        const keys = stack.at(-1);
        const key: string = JSON.parse(token);
        if (keys?.has(key)) throw new Error('В JSON есть повторяющиеся ключи.');
        keys?.add(key);
      }
    } else {
      const number = Number(token);
      if (!Number.isFinite(number) || (Number.isInteger(number) && !Number.isSafeInteger(number)))
        throw new Error('JSON содержит число вне безопасного диапазона JavaScript.');
    }
  }
  return parsed;
}

// Date.parse округляет дробную часть до миллисекунд и нормализует 31 февраля.
// Для сравнения с границами бакета нужны исходная дата и все девять цифр.
function timestampNs(value: unknown): bigint {
  const match = typeof value === 'string' &&
    /^(\d{4}-\d\d-\d\d)[Tt ]([01]\d|2[0-3]):([0-5]\d):([0-5]\d)(?:\.(\d{1,9}))?([Zz]|[+-]\d\d:\d\d)$/.exec(value);
  if (!match) throw new Error('Ожидается дата и время с часовым поясом.');
  const [, date, hour, minute, second, fraction = '', zone] = match;
  const day = Date.parse(date);
  const ms = Date.parse(date + 'T' + hour + ':' + minute + ':' + second + zone);
  if (!Number.isFinite(day) || !Number.isFinite(ms) || new Date(day).toISOString().slice(0, 10) !== date)
    throw new Error('Недопустимая дата события или источника.');
  return BigInt(ms) * 1_000_000n + BigInt(fraction.padEnd(9, '0'));
}

function importBounds(event: ActivityEvent): [bigint, bigint] {
  const start = timestampNs(event.timestamp);
  const max = 9223372036854775807n;
  const rounded = Math.round(event.duration * 1e9);
  if (event.duration_ns === undefined && rounded > Number(max))
    throw new Error('Длительность события превышает допустимый диапазон.');
  const nanos = event.duration_ns !== undefined ? BigInt(event.duration_ns) :
    rounded === Number(max) ? max : BigInt(rounded);
  const end = start + nanos;
  if (start < -max - 1n || end > max) throw new Error('Событие за пределами диапазона хранилища.');
  return [start, end];
}

function importEvent(value: unknown): ImportBucket['events'][number] {
  if (!isRecord(value)) throw new Error('Некорректное событие.');
  const exactId = value.id_str;
  if (
    exactId !== undefined &&
    (typeof exactId !== 'string' || !/^[1-9]\d{0,18}$/.test(exactId) || BigInt(exactId) > 9223372036854771711n)
  )
    throw new Error('Недопустимый точный ID события.');
  if (typeof exactId === 'string' && value.id != null && String(value.id) !== exactId)
    throw new Error('Поля id и id_str не совпадают.');
  const id = exactId ?? value.id;
  if (
    id != null &&
    !(
      (typeof id === 'number' && Number.isSafeInteger(id) && id > 0) ||
      (typeof id === 'string' && /^[1-9]\d{0,18}$/.test(id) && BigInt(id) <= 9223372036854771711n)
    )
  )
    throw new Error('Недопустимый ID события.');
  const exact = value.duration_ns;
  if (
    exact !== undefined &&
    (typeof exact !== 'string' ||
      !/^(?:0|[1-9]\d{0,18})$/.test(exact) ||
      BigInt(exact) > 9223372036854775807n)
  )
    throw new Error('Некорректная точная длительность события.');
  const duration =
    value.duration === undefined
      ? Number(exact ?? 0) / 1e9
      : value.duration;
  const event = {
    ...(id == null ? {} : { id }),
    timestamp: value.timestamp,
    duration,
    data: value.data,
  };
  if (!isEvent(event)) throw new Error('Некорректное событие.');
  if (typeof exact === 'string') {
    const seconds = Number(exact) / 1e9;
    if (Math.abs(event.duration - seconds) > Math.max(1, Math.abs(seconds)) * Number.EPSILON)
      throw new Error('Поля duration и duration_ns не совпадают.');
    return { ...event, duration_ns: exact };
  }
  return event;
}

/** Wall-clock stopwatch duration: preserve exact stored nanoseconds and timestamp fractions. */
export function stopwatchDuration(event: Pick<ActivityEvent, 'timestamp' | 'duration_ns'>, nowMs: number): { duration: number; duration_ns: string } {
  const timestampMs = Date.parse(event.timestamp);
  const fraction = event.timestamp.match(/\.(\d{1,9})(?:Z|[+-]\d{2}:\d{2})$/i)?.[1] ?? '';
  if (!Number.isSafeInteger(timestampMs) || !Number.isSafeInteger(nowMs) ||
      typeof event.duration_ns !== 'string' || !/^(?:0|[1-9]\d{0,18})$/.test(event.duration_ns))
    throw new Error('Не удалось определить точную длительность секундомера.');
  const subMs = BigInt(fraction.padEnd(9, '0').slice(3) || '0');
  const elapsed = (BigInt(nowMs) - BigInt(timestampMs)) * 1000000n - subMs;
  const previous = BigInt(event.duration_ns);
  const durationNs = elapsed > previous ? elapsed : previous;
  if (durationNs > 9223372036854775807n) throw new Error('Длительность секундомера превышает допустимый диапазон.');
  return { duration: Number(durationNs) / 1e9, duration_ns: durationNs.toString() };
}

export function parseImport(text: string): ImportData {
  if (new TextEncoder().encode(text).length > 4 * 1024 * 1024)
    throw new Error('Файл превышает лимит 4 МиБ.');
  let data: unknown;
  try {
    data = parseStrictJson(text);
  } catch (error) {
    throw error instanceof SyntaxError ? new Error('Некорректный JSON.') : error;
  }
  if (!isRecord(data) || !isRecord(data.buckets)) throw new Error('Ожидается объект buckets.');
  let count = 0;
  const entries = Object.entries(data.buckets);
  if (!entries.length || entries.length > 128) throw new Error('Допустимо от 1 до 128 источников.');
  const normalized: [string, ImportBucket][] = [];
  const explicitIds = new Set<string>();
  const key = /^[a-zA-Z0-9._-]+$/;
  for (const [id, bucket] of entries) {
    if (
      !key.test(id) ||
      id.length > 512 ||
      !isRecord(bucket) ||
      bucket.id !== id ||
      typeof bucket.type !== 'string' ||
      !key.test(bucket.type) ||
      bucket.type.length > 128 ||
      typeof bucket.client !== 'string' ||
      !key.test(bucket.client) ||
      bucket.client.length > 128 ||
      typeof bucket.hostname !== 'string' ||
      !bucket.hostname.length ||
      new TextEncoder().encode(bucket.hostname).length > 512 ||
      /\p{Cc}/u.test(bucket.hostname) ||
      (bucket.data !== undefined && !isRecord(bucket.data)) ||
      !Array.isArray(bucket.events)
    )
      throw new Error('Некорректные метаданные источника или события.');
    count += bucket.events.length;
    if (count > 4096) throw new Error('Слишком много событий (максимум 4096).');
    if (bucket.created != null) timestampNs(bucket.created);
    const events = bucket.events.map(importEvent);
    let first: bigint | undefined;
    let last: bigint | undefined;
    for (const event of events) {
      const [start, end] = importBounds(event);
      if (first === undefined || start < first) first = start;
      if (last === undefined || end > last) last = end;
      if (event.id === undefined) continue;
      const eventId = String(event.id);
      if (explicitIds.has(eventId)) throw new Error('В импорте повторяется ID события.');
      explicitIds.add(eventId);
    }
    let metadata: ImportBucket['metadata'];
    if (bucket.metadata != null) {
      if (!isRecord(bucket.metadata) ||
          (bucket.metadata.start != null && timestampNs(bucket.metadata.start) !== first) ||
          (bucket.metadata.end != null && timestampNs(bucket.metadata.end) !== last))
        throw new Error('Границы источника не совпадают с событиями.');
      metadata = {
        start: bucket.metadata.start as string | null | undefined,
        end: bucket.metadata.end as string | null | undefined,
      };
    }
    normalized.push([
      id,
      {
        id,
        type: bucket.type,
        client: bucket.client,
        hostname: bucket.hostname,
        created: bucket.created as string | null | undefined,
        data: (bucket.data ?? {}) as ImportBucket['data'],
        metadata,
        events,
      },
    ]);
  }
  const result = { buckets: Object.fromEntries(normalized) };
  if (
    new TextEncoder().encode(JSON.stringify({ request_id: '0'.repeat(36), ...result })).length >
    4 * 1024 * 1024
  )
    throw new Error('Запрос превышает лимит 4 МиБ.');
  return result;
}

export function parseEventDraft(text: string): Pick<ActivityEvent, 'timestamp' | 'duration' | 'duration_ns' | 'data'> {
  let value: unknown;
  try {
    value = parseStrictJson(text);
  } catch (error) {
    throw error instanceof SyntaxError ? new Error('Некорректный JSON события.') : error;
  }
  if (!isEvent(value))
    throw new Error('Ожидаются timestamp, неотрицательная duration и объект data.');
  const exact = importEvent(value);
  importBounds(exact);
  if (exact.duration_ns === undefined && Math.round(exact.duration * 1e9) >= 2 ** 50)
    throw new Error('Для длинного события укажите точное поле duration_ns.');
  return { timestamp: exact.timestamp, duration: exact.duration, ...(exact.duration_ns !== undefined ? { duration_ns: exact.duration_ns } : {}), data: exact.data };
}

export type CategoryRule = {
  name: string[];
  rule: { type: 'none' } | { type: 'regex'; regex: string; ignore_case?: boolean };
  color?: string;
};
export interface CategorySet {
  id: string;
  name: string;
  categories: CategoryRule[];
}

// Сопоставляем компоненты пути, чтобы Work не затрагивал Workshop.
export function updateCategoryBranch(
  rules: CategoryRule[], index: number, replacement: CategoryRule | null,
): CategoryRule[] {
  const root = rules[index]?.name;
  if (!root) throw new Error('Категория уже удалена.');
  const underRoot = (path: string[]) => root.every((part, i) => path[i] === part);
  if (replacement && replacement.name.length > root.length && underRoot(replacement.name))
    throw new Error('Нельзя перенести категорию внутрь её ветки.');
  const next = rules.flatMap((rule, position) => {
    if (index === position) return replacement ? [replacement] : [];
    if (rule.name.length <= root.length || !underRoot(rule.name)) return [rule];
    if (!replacement) return [];
    return [{ ...rule, name: [...replacement.name, ...rule.name.slice(root.length)] }];
  });
  if (new Set(next.map((rule) => JSON.stringify(rule.name))).size !== next.length)
    throw new Error('При переносе совпадут пути категорий.');
  return next;
}

export interface CategoryConfig {
  sets: CategorySet[];
  active_set_ids: string[];
}

export function appendCategoryWord(pattern: string, word: string): string {
  const literal = word.replace(/[.*+?^$(){}|[\]\\]/g, '\\$&');
  return pattern.trim() ? pattern + '|' + literal : literal;
}

export function categoryWords(events: ActivityEvent[]) {
  const counts = new Map<string, number>();
  for (const { data } of events) {
    const words = new Set<string>();
    for (const value of [data.app, data.title]) {
      if (typeof value !== 'string') continue;
      for (const [word] of value.matchAll(/[\p{L}\p{N}][\p{L}\p{N}._+-]*/gu)) {
        if (word.length >= 2 && word.length <= 64 && (counts.size + words.size < 10000 || counts.has(word)))
          words.add(word);
      }
    }
    for (const word of words) counts.set(word, (counts.get(word) ?? 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 50);
}

export const viewWidgets = ['categories', 'apps', 'titles', 'events'] as const;
export type ViewWidget = (typeof viewWidgets)[number];
export interface SavedView {
  id: string;
  name: string;
  widgets: ViewWidget[];
  filters: { search: string; category: string; excludeAfk: boolean };
}
export interface AlertGoal {
  id: string;
  name: string;
  category: string;
  seconds: number;
}
export interface PrivacyRule {
  enabled: boolean;
  action: 'drop' | 'redact';
  pattern: string;
  field: string;
  bucket_prefix?: string;
  replacement?: string;
}
export interface ProfilePreferences {
  locale: string;
  startOfDay: string;
  startOfWeek: number;
  hostOrder: string[];
  categoryBuilderIgnoredWords?: string[];
}

export const maxIgnoredWords = 1000;

export type IgnoredWordChange = { hide: string } | { restore: string } | 'reset';

export function changeIgnoredWords(words: string[], change: IgnoredWordChange): string[] {
  if (change === 'reset') return [];
  if ('restore' in change) return words.filter((word) => word !== change.restore);
  return words.includes(change.hide) ? words : [...words, change.hide];
}

function isIgnoredWords(value: unknown): value is string[] {
  return Array.isArray(value) && value.length <= maxIgnoredWords &&
    value.every((word) => typeof word === 'string' && word.length >= 2 &&
      word.length <= 64 && !/[\s\p{Cc}\p{Cs}]/u.test(word)) &&
    new Set(value).size === value.length;
}

function shortString(value: unknown, max = 200): value is string {
  return typeof value === 'string' && value.trim().length > 0 && value.length <= max;
}
function uniqueIds(items: { id: string }[]): boolean {
  return new Set(items.map((item) => item.id)).size === items.length;
}
function onlyFields(value: Record<string, unknown>, fields: string[]) {
  return Object.keys(value).every((key) => fields.includes(key));
}
function validPattern(value: unknown): value is string {
  if (!shortString(value, 500) || /\p{Cc}/u.test(value)) return false;
  const pattern = value.replace(/^\(\?i\)/, '');
  if (!pattern) return false;
  try {
    new RegExp(pattern, 'u');
    // В API v1 допустимы только обычные и незахватывающие группы.
    const syntax = pattern.replace(/\\./gu, (escape) =>
      'dDsSwWnrtfvbB^$\\.*+?()[]{}|/-'.includes(escape[1]) ? '_' : '\\');
    if (syntax.includes('\\')) return false;
    const outside = syntax.replace(/\[[^\]]*\]/gu, '_');
    if (/\(\?(?!:)/u.test(outside)) return false;
    for (const repeat of outside.matchAll(/\{(\d+)(?:,(\d*))?\}/gu))
      if (Number(repeat[1]) > 10000 || Number(repeat[2]) > 10000) return false;
    return true;
  } catch {
    return false;
  }
}
export function isCategories(value: unknown): value is CategoryConfig {
  if (
    !isRecord(value) ||
    !onlyFields(value, ['sets', 'active_set_ids']) ||
    !Array.isArray(value.sets) ||
    value.sets.length > 100 ||
    !Array.isArray(value.active_set_ids)
  )
    return false;
  const sets = value.sets;
  if (
    !sets.every(
      (set) =>
        isRecord(set) &&
        onlyFields(set, ['id', 'name', 'categories']) &&
        shortString(set.id) &&
        shortString(set.name) &&
        Array.isArray(set.categories) &&
        set.categories.length <= 1000 &&
        set.categories.every(
          (category: unknown) =>
            isRecord(category) &&
            onlyFields(category, ['name', 'rule', 'color']) &&
            (category.color === undefined || shortString(category.color)) &&
            Array.isArray(category.name) &&
            category.name.length > 0 &&
            category.name.length <= 10 &&
            category.name.every((part: unknown) => shortString(part)) &&
            isRecord(category.rule) &&
            ((category.rule.type === 'none' && onlyFields(category.rule, ['type'])) ||
              (category.rule.type === 'regex' &&
                onlyFields(category.rule, ['type', 'regex', 'ignore_case']) &&
                validPattern(category.rule.regex) &&
                (category.rule.ignore_case === undefined ||
                  typeof category.rule.ignore_case === 'boolean'))),
        ),
    )
  )
    return false;
  return (
    uniqueIds(sets) &&
    value.active_set_ids.every((id) => sets.some((set) => set.id === id)) &&
    new Set(value.active_set_ids).size === value.active_set_ids.length
  );
}
export function isViews(value: unknown): value is SavedView[] {
  return (
    Array.isArray(value) &&
    value.length <= 100 &&
    value.every(
      (view) =>
        isRecord(view) &&
        onlyFields(view, ['id', 'name', 'widgets', 'filters']) &&
        shortString(view.id) &&
        /^[a-zA-Z0-9_-]+$/.test(view.id) &&
        !['default', 'summary'].includes(view.id) &&
        shortString(view.name) &&
        Array.isArray(view.widgets) &&
        view.widgets.length > 0 &&
        view.widgets.every((widget) => viewWidgets.some((item) => item === widget)) &&
        new Set(view.widgets).size === view.widgets.length &&
        isRecord(view.filters) &&
        onlyFields(view.filters, ['search', 'category', 'excludeAfk']) &&
        typeof view.filters.search === 'string' &&
        view.filters.search.length <= 200 &&
        typeof view.filters.category === 'string' &&
        view.filters.category.length <= 200 &&
        typeof view.filters.excludeAfk === 'boolean',
    ) &&
    uniqueIds(value)
  );
}
export function isGoals(value: unknown): value is AlertGoal[] {
  return (
    Array.isArray(value) &&
    value.length <= 100 &&
    value.every(
      (goal) =>
        isRecord(goal) &&
        onlyFields(goal, ['id', 'name', 'category', 'seconds']) &&
        shortString(goal.id) &&
        shortString(goal.name) &&
        shortString(goal.category) &&
        typeof goal.seconds === 'number' &&
        Number.isFinite(goal.seconds) &&
        goal.seconds > 0 &&
        goal.seconds <= 86400 * 31,
    ) &&
    uniqueIds(value)
  );
}
export function isPrivacy(value: unknown): value is PrivacyRule[] {
  return (
    Array.isArray(value) &&
    value.length <= 100 &&
    value.every(
      (rule) =>
        isRecord(rule) &&
        Object.keys(rule).every((key) => ['enabled', 'action', 'pattern', 'field', 'bucket_prefix', 'replacement'].includes(key)) &&
        typeof rule.enabled === 'boolean' &&
        (rule.action === 'drop' || rule.action === 'redact') &&
        validPattern(rule.pattern) &&
        !/\p{Cc}/u.test(rule.pattern) &&
        shortString(rule.field) &&
        /^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){0,7}$/.test(rule.field) &&
        (rule.bucket_prefix === undefined || (shortString(rule.bucket_prefix, 256) && /^[A-Za-z0-9_.-]+$/.test(rule.bucket_prefix))) &&
        (rule.replacement === undefined ||
          (typeof rule.replacement === 'string' && rule.replacement.length <= 500 && !/\p{Cc}/u.test(rule.replacement))) &&
        (rule.action !== 'redact' || (typeof rule.replacement === 'string' && rule.replacement.length > 0)),
    )
  );
}
export function isPreferences(value: unknown): value is ProfilePreferences {
  return (
    isRecord(value) &&
    onlyFields(value, ['locale', 'startOfDay', 'startOfWeek', 'hostOrder', 'categoryBuilderIgnoredWords']) &&
    (value.categoryBuilderIgnoredWords === undefined || isIgnoredWords(value.categoryBuilderIgnoredWords)) &&
    shortString(value.locale, 32) &&
    typeof value.startOfDay === 'string' &&
    /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value.startOfDay) &&
    typeof value.startOfWeek === 'number' &&
    Number.isInteger(value.startOfWeek) &&
    value.startOfWeek >= 0 &&
    value.startOfWeek <= 6 &&
    Array.isArray(value.hostOrder) &&
    value.hostOrder.length <= 100 &&
    value.hostOrder.every((host) => shortString(host, 256)) &&
    new Set(value.hostOrder).size === value.hostOrder.length
  );
}
