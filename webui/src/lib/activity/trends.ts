import type { BucketMetadata } from '../api/types';
import type { M6Dataset } from './m6-dataset';
import { resolveOverlap } from './m6-model';
import { eventRows, parseDate, selectRows, type EventRow } from './model';

export const trendPeriods = [7, 30, 90] as const;
export type TrendPeriod = (typeof trendPeriods)[number];
export type TrendGrouping = 'day' | 'week';

interface TrendRange {
  start: string;
  end: string;
}

const dayMs = 86_400_000;

export function trendRanges(days: TrendPeriod, date: string) {
  const end = parseDate(date).getTime() + dayMs;
  const start = end - days * dayMs;
  const boundary = new Date(start).toISOString();
  return {
    current: { start: boundary, end: new Date(end).toISOString() },
    previous: { start: new Date(start - days * dayMs).toISOString(), end: boundary },
  };
}

export function trendDevices(buckets: Record<string, BucketMetadata>, requestedHost?: string) {
  const hosts = [
    ...new Set(
      Object.values(buckets)
        .filter((bucket) => bucket.type === 'currentwindow')
        .map((bucket) => bucket.hostname),
    ),
  ];
  const knownHost = requestedHost === '@all' || (requestedHost !== undefined && hosts.includes(requestedHost));
  return {
    hosts,
    host: knownHost ? requestedHost : hosts.at(0),
    unknownHost: requestedHost !== undefined && !knownHost,
  };
}

export function trendRows(
  dataset: Pick<M6Dataset, 'buckets' | 'events'> & Partial<Pick<M6Dataset, 'categories' | 'hostOrder'>>,
  range: TrendRange,
  host: string,
): EventRow[] {
  const rows = selectRows(eventRows(dataset.buckets, dataset.events, range, dataset.categories), {
    host: host === '@all' ? undefined : host, windowsOnly: true, excludeAfk: true,
  });
  const hosts = trendDevices(dataset.buckets).hosts.sort();
  return resolveOverlap(rows, [...new Set([...(dataset.hostOrder ?? []), ...hosts])]);
}

export function groupTrendRows(rows: EventRow[], range: TrendRange, grouping: TrendGrouping) {
  const start = Date.parse(range.start);
  const end = Date.parse(range.end);
  const weekOffset = (new Date(start).getUTCDay() + 6) % 7;
  const step = (grouping === 'week' ? 7 : 1) * dayMs;
  const first = grouping === 'week' ? start - weekOffset * dayMs : start;
  const groups = [];
  for (let boundary = first; boundary < end; boundary += step) {
    const from = Math.max(start, boundary);
    const to = Math.min(end, boundary + step);
    groups.push({ start: from, end: to, duration: 0 });
  }
  for (const row of rows) {
    const from = Math.max(start, row.start);
    const to = Math.min(end, row.end);
    if (from >= to) continue;
    const firstGroup = Math.floor((from - first) / step);
    for (let index = firstGroup; index < groups.length && groups[index].start < to; index++) {
      const group = groups[index];
      group.duration += (Math.min(to, group.end) - Math.max(from, group.start)) / 1000;
    }
  }
  return groups;
}
