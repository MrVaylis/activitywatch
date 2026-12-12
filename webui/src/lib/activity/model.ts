import type { ActivityEvent, BucketMetadata, EventRange } from '../api/types';

export const fixtureDate = '2024-11-04';
export const periods = ['day', 'week', 'month', 'year', 'alltime'] as const;
export type Period = (typeof periods)[number];
const dayMs = 86_400_000;
const timestampFormat = new Intl.DateTimeFormat('ru-RU', {
  dateStyle: 'medium',
  timeStyle: 'medium',
  timeZone: 'UTC',
});

export interface EventRow {
  bucket: BucketMetadata;
  event: ActivityEvent;
  category?: string;
  duration: number;
  start: number;
  end: number;
}

export interface Filters {
  host?: string;
  client?: string;
  category?: string;
  search?: string;
  regex?: boolean;
  minDuration?: number;
  excludeAfk?: boolean;
  windowsOnly?: boolean;
}

export interface Group {
  name: string;
  duration: number;
  count: number;
}

export function parseDate(value: string): Date {
  const date = new Date(`${value}T00:00:00.000Z`);
  if (
    !/^\d{4}-\d{2}-\d{2}$/.test(value) ||
    !Number.isFinite(date.getTime()) ||
    date.toISOString().slice(0, 10) !== value
  ) {
    throw new Error('Некорректная дата (ожидается YYYY-MM-DD)');
  }
  return date;
}

export function periodRange(period: string, value: string): EventRange {
  const start = parseDate(value);
  const end = new Date(start);
  switch (period) {
    case 'day':
      end.setUTCDate(end.getUTCDate() + 1);
      break;
    case 'week':
      start.setUTCDate(start.getUTCDate() - ((start.getUTCDay() + 6) % 7));
      end.setTime(start.getTime() + 7 * dayMs);
      break;
    case 'month':
      start.setUTCDate(1);
      end.setTime(start.getTime());
      end.setUTCMonth(end.getUTCMonth() + 1);
      break;
    case 'year':
      start.setUTCMonth(0, 1);
      end.setTime(start.getTime());
      end.setUTCFullYear(end.getUTCFullYear() + 1);
      break;
    case 'alltime':
      return {};
    default:
      throw new Error('Неизвестный период');
  }
  return { start: start.toISOString(), end: end.toISOString() };
}

export function customRange(first: string, last: string): EventRange {
  const start = parseDate(first);
  const end = parseDate(last);
  if (start > end) throw new Error('Начало диапазона позже окончания');
  end.setUTCDate(end.getUTCDate() + 1);
  return { start: start.toISOString(), end: end.toISOString() };
}

export function shiftPeriod(period: string, date: string, direction: -1 | 1): string {
  const range = periodRange(period, date);
  if (!range.start || !range.end) return date;
  const next = direction === 1 ? new Date(range.end) : new Date(Date.parse(range.start) - dayMs);
  return next.toISOString().slice(0, 10);
}

export function bounds(range: EventRange): [number, number] {
  const start = range.start === undefined ? -Infinity : Date.parse(range.start);
  const end = range.end === undefined ? Infinity : Date.parse(range.end);
  if (Number.isNaN(start) || Number.isNaN(end) || start >= end)
    throw new Error('Некорректный диапазон времени');
  return [start, end];
}

export function clipEvent(event: ActivityEvent, range: EventRange): [number, number] | null {
  return clipEventToBounds(event, bounds(range));
}

export function clipEventToBounds(
  event: ActivityEvent,
  [from, to]: readonly [number, number],
): [number, number] | null {
  if (
    typeof event.timestamp !== 'string' ||
    typeof event.duration !== 'number' ||
    !Number.isFinite(event.duration)
  )
    return null;
  const start = Date.parse(event.timestamp);
  const end = start + event.duration * 1000;
  if (!Number.isFinite(start) || !Number.isFinite(end) || event.duration < 0) return null;
  if (event.duration === 0) return start >= from && start < to ? [start, start] : null;
  const clipped = [Math.max(start, from), Math.min(end, to)] as [number, number];
  return clipped[0] < clipped[1] ? clipped : null;
}

export function eventRows(
  buckets: Record<string, BucketMetadata>,
  events: Record<string, ActivityEvent[]>,
  range: EventRange = {},
  categories?: ReadonlyMap<ActivityEvent, string>,
): EventRow[] {
  const rows: EventRow[] = [];
  let intervalBounds: [number, number] | undefined;
  for (const bucket of Object.values(buckets)) {
    for (const event of events[bucket.id] ?? []) {
      const interval = clipEventToBounds(event, (intervalBounds ??= bounds(range)));
      if (!interval) continue;
      const [start, end] = interval;
      rows.push({
        bucket,
        event,
        start,
        end,
        duration: (end - start) / 1000,
        ...(categories?.has(event) ? { category: categories.get(event) } : {}),
      });
    }
  }
  return rows.sort((a, b) => a.start - b.start || a.bucket.id.localeCompare(b.bucket.id));
}

type Interval = [number, number];

function indexAfk(rows: EventRow[]): Map<string, Interval[]> {
  const byHost = new Map<string, Interval[]>();
  for (const row of rows) {
    if (row.bucket.type !== 'afkstatus' || row.event.data.status !== 'afk') continue;
    const intervals = byHost.get(row.bucket.hostname) ?? [];
    intervals.push([row.start, row.end]);
    byHost.set(row.bucket.hostname, intervals);
  }
  for (const [host, intervals] of byHost) {
    intervals.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    const merged: Interval[] = [];
    for (const interval of intervals) {
      const last = merged.at(-1);
      // Соприкасающиеся границы сохраняются: нулевое событие в общей точке не AFK.
      if (last && last[1] > interval[0]) last[1] = Math.max(last[1], interval[1]);
      else merged.push(interval);
    }
    byHost.set(host, merged);
  }
  return byHost;
}

function withoutAfk(row: EventRow, afk: Interval[]): EventRow[] {
  let low = 0;
  let high = afk.length;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (afk[middle][1] <= row.start) low = middle + 1;
    else high = middle;
  }
  if (low === afk.length || afk[low][0] >= row.end) return [row];

  const segments: EventRow[] = [];
  let cursor = row.start;
  for (let index = low; index < afk.length && afk[index][0] < row.end; index++) {
    const [start, end] = afk[index];
    if (cursor < start)
      segments.push({ ...row, start: cursor, end: start, duration: (start - cursor) / 1000 });
    cursor = Math.max(cursor, end);
    if (cursor >= row.end) break;
  }
  if (cursor < row.end)
    segments.push({ ...row, start: cursor, duration: (row.end - cursor) / 1000 });
  return segments;
}

export function selectRows(rows: EventRow[], filters: Filters = {}): EventRow[] {
  const text = filters.search?.trim() ?? '';
  if (text.length > 200) throw new Error('Слишком длинная строка поиска (максимум 200 символов)');
  if (
    filters.minDuration !== undefined &&
    (!Number.isFinite(filters.minDuration) || filters.minDuration < 0)
  )
    throw new Error('Минимальная длительность должна быть неотрицательным числом');
  const regex = filters.regex && text ? new RegExp(text, 'iu') : null;
  const afk = filters.excludeAfk ? indexAfk(rows) : undefined;
  const needle = text.toLowerCase();
  const minDuration = filters.minDuration ?? 0;
  const selected: EventRow[] = [];
  for (const row of rows) {
    if (filters.windowsOnly && row.bucket.type !== 'currentwindow') continue;
    if (filters.host && row.bucket.hostname !== filters.host) continue;
    if (filters.client && row.bucket.client !== filters.client) continue;
    if (filters.category && categoryName(row) !== filters.category) continue;
    if (text) {
      const haystack = JSON.stringify(row.event.data);
      if (regex ? !regex.test(haystack) : !haystack.toLowerCase().includes(needle)) continue;
    }
    if (afk && row.bucket.type === 'afkstatus') continue;
    const intervals = afk?.get(row.bucket.hostname);
    if (intervals) {
      for (const segment of withoutAfk(row, intervals)) {
        if (segment.duration >= minDuration) selected.push(segment);
      }
    } else if (row.duration >= minDuration) {
      selected.push(row);
    }
  }
  return selected.sort((a, b) => a.start - b.start || a.bucket.id.localeCompare(b.bucket.id));
}

export function categoryName(row: EventRow): string {
  if (row.category !== undefined) return row.category;
  const value = row.event.data.$category ?? row.event.data.category;
  if (
    value === 'Uncategorized' ||
    (Array.isArray(value) && value.length === 1 && value[0] === 'Uncategorized')
  )
    return 'Без категории';
  if (Array.isArray(value) && value.length > 0 && value.every((part) => typeof part === 'string'))
    return value.join(' / ');
  return typeof value === 'string' && value ? value : 'Без категории';
}

export function aggregateRows(rows: EventRow[], label: (row: EventRow) => string): Group[] {
  const groups = new Map<string, Group>();
  for (const row of rows) {
    const name = label(row);
    const group = groups.get(name) ?? { name, duration: 0, count: 0 };
    group.duration += row.duration;
    group.count++;
    groups.set(name, group);
  }
  return [...groups.values()].sort(
    (a, b) => b.duration - a.duration || a.name.localeCompare(b.name),
  );
}

export function formatDuration(seconds: number): string {
  const total = Math.round(seconds * 1000) / 1000;
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remainder = Math.round((total % 60) * 1000) / 1000;
  return [
    hours ? `${hours} ч` : '',
    minutes ? `${minutes} мин` : '',
    remainder || !total ? `${remainder} с` : '',
  ]
    .filter(Boolean)
    .join(' ');
}

export function formatTimestamp(timestamp: string | number): string {
  return timestampFormat.format(new Date(timestamp));
}

export function csv(rows: (string | number)[][]): string {
  return (
    rows
      .map((row) =>
        row
          .map((value) => {
            // Не интерпретировать пользовательские строки как формулы таблиц.
            const text = String(value);
            const safe =
              typeof value === 'string' && /^[\s]*[=+@-]|^[\t\r\n]/u.test(text) ? `'${text}` : text;
            return `"${safe.replaceAll('"', '""')}"`;
          })
          .join(','),
      )
      .join('\r\n') + '\r\n'
  );
}

export function eventCsv(rows: EventRow[]): string {
  return csv([
    ['bucket_id', 'event_id', 'timestamp', 'duration_seconds', 'data'],
    ...rows.map((row) => [
      row.bucket.id,
      row.event.id ?? '',
      new Date(row.start).toISOString(),
      row.duration,
      JSON.stringify(row.event.data),
    ]),
  ]);
}

export function bucketExport(
  buckets: Record<string, BucketMetadata>,
  events: Record<string, ActivityEvent[]>,
) {
  return {
    buckets: Object.fromEntries(
      (Object.values(buckets) as (BucketMetadata & { profile_id?: unknown })[]).map(({ profile_id: _sourceProfile, ...bucket }) => [
        bucket.id,
        {
          ...bucket,
          events: (events[bucket.id] ?? []).map(({ id: _id, id_str: _idStr, profile_id: _profileId, ...event }) => event),
        },
      ]),
    ),
  };
}
