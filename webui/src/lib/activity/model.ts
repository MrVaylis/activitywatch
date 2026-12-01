import type { ActivityEvent, BucketMetadata, EventRange } from '../api/types';

export const fixtureDate = '2024-11-04';
export const periods = ['day', 'week', 'month', 'year', 'alltime'] as const;
export type Period = (typeof periods)[number];
const dayMs = 86_400_000;

export interface EventRow {
  bucket: BucketMetadata;
  event: ActivityEvent;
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
  const [from, to] = bounds(range);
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
): EventRow[] {
  const rows: EventRow[] = [];
  for (const bucket of Object.values(buckets)) {
    for (const event of events[bucket.id] ?? []) {
      const interval = clipEvent(event, range);
      if (!interval) continue;
      const [start, end] = interval;
      rows.push({ bucket, event, start, end, duration: (end - start) / 1000 });
    }
  }
  return rows.sort((a, b) => a.start - b.start || a.bucket.id.localeCompare(b.bucket.id));
}

function withoutAfk(row: EventRow, afk: EventRow[]): EventRow[] {
  let intervals: [number, number][] = [[row.start, row.end]];
  for (const idle of afk) {
    if (idle.bucket.hostname !== row.bucket.hostname) continue;
    intervals = intervals.flatMap(([start, end]) => {
      if (idle.end <= start || idle.start >= end) return [[start, end]];
      const remaining: [number, number][] = [];
      if (start < idle.start) remaining.push([start, idle.start]);
      if (idle.end < end) remaining.push([idle.end, end]);
      return remaining;
    });
  }
  return intervals.map(([start, end]) => ({ ...row, start, end, duration: (end - start) / 1000 }));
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
  const afk = rows.filter(
    (row) => row.bucket.type === 'afkstatus' && row.event.data.status === 'afk',
  );
  return rows
    .flatMap((row) => {
      if (filters.windowsOnly && row.bucket.type !== 'currentwindow') return [];
      if (filters.host && row.bucket.hostname !== filters.host) return [];
      if (filters.client && row.bucket.client !== filters.client) return [];
      if (filters.category && categoryName(row) !== filters.category) return [];
      if (text) {
        const haystack = JSON.stringify(row.event.data);
        if (regex ? !regex.test(haystack) : !haystack.toLowerCase().includes(text.toLowerCase()))
          return [];
      }
      if (filters.excludeAfk && row.bucket.type === 'afkstatus') return [];
      const segments = filters.excludeAfk ? withoutAfk(row, afk) : [row];
      return segments.filter((segment) => segment.duration >= (filters.minDuration ?? 0));
    })
    .sort((a, b) => a.start - b.start || a.bucket.id.localeCompare(b.bucket.id));
}

export function categoryName(row: EventRow): string {
  return typeof row.event.data.category === 'string' && row.event.data.category
    ? row.event.data.category
    : 'Без категории';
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
  return new Intl.DateTimeFormat('ru-RU', {
    dateStyle: 'medium',
    timeStyle: 'medium',
    timeZone: 'UTC',
  }).format(new Date(timestamp));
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
      Object.values(buckets).map((bucket) => [
        bucket.id,
        {
          ...bucket,
          events: (events[bucket.id] ?? []).map(({ id: _id, ...event }) => event),
        },
      ]),
    ),
  };
}
