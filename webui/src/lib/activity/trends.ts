import type { BucketMetadata } from '../api/types';
import type { Dataset } from './dataset';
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
  const knownHost = requestedHost !== undefined && hosts.includes(requestedHost);
  return {
    hosts,
    host: knownHost ? requestedHost : hosts.at(0),
    unknownHost: requestedHost !== undefined && !knownHost,
  };
}

export function trendRows(dataset: Dataset, range: TrendRange, host: string): EventRow[] {
  return selectRows(eventRows(dataset.buckets, dataset.events, range), {
    host,
    windowsOnly: true,
    excludeAfk: true,
  });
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
