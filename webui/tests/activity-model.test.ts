import { describe, expect, test } from 'bun:test';
import { ActivityWatchApiClient } from '../src/lib/api/client';
import { FixtureTransport } from '../src/lib/api/fixture-transport';
import { fixtureBuckets, fixtureEventsByBucket } from '../src/lib/api/fixtures';
import { loadDataset } from '../src/lib/activity/dataset';
import { parseImport, shouldResetSavedViewFilters, stopwatchDuration } from '../src/lib/activity/m6-model';
import type { ActivityEvent } from '../src/lib/api/types';
import {
  aggregateRows,
  bucketExport,
  categoryName,
  clipEvent,
  csv,
  customRange,
  eventCsv,
  eventRows,
  periodRange,
  selectRows,
  shiftPeriod,
} from '../src/lib/activity/model';

const day = periodRange('day', '2024-11-04');
const rows = eventRows(fixtureBuckets, fixtureEventsByBucket, day);

describe('M6 exact data contracts', () => {
  const timestamp = '2024-01-01T00:00:00.123456789Z';
  const event = { timestamp, duration: 0, duration_ns: '0', data: {} };

  test('saved view keeps manual filters through unconfirmed reload and resets on confirmed removal or identity change', () => {
    const applied = { profileId: 'a', viewId: 'custom' };
    expect(shouldResetSavedViewFilters(applied, 'a', 'custom', false)).toBe(false);
    expect(shouldResetSavedViewFilters(applied, 'a', 'custom', true)).toBe(true);
    expect(shouldResetSavedViewFilters(applied, 'b', 'custom', false)).toBe(true);
    expect(shouldResetSavedViewFilters(applied, 'a', 'summary', false)).toBe(true);
    expect(shouldResetSavedViewFilters(null, 'a', 'custom', true)).toBe(false);
  });
  function importText(events: unknown[]) {
    return JSON.stringify({ buckets: { sample: { id: 'sample', type: 'currentwindow', client: 'fixture', hostname: 'fixture', data: {}, events } } });
  }

  test('normalizes exact import IDs and rejects conflicting or duplicate IDs', () => {
    const parsed = parseImport(importText([{ ...event, id_str: '9007199254740993' }]));
    expect(parsed.buckets.sample.events[0].id).toBe('9007199254740993');
    expect(() => parseImport(importText([{ ...event, id: 1, id_str: '2' }]))).toThrow();
    expect(() => parseImport(importText([{ ...event, id_str: '01' }]))).toThrow();
    expect(() => parseImport(importText([{ ...event, id_str: '4' }, { ...event, id: 4 }]))).toThrow();
  });

  test('legacy copy export omits both source ID representations and local profile identity', () => {
    const source = { ...fixtureBuckets['fixture-window'], profile_id: 'a'.repeat(32) };
    const exported = bucketExport({ [source.id]: source }, {
      [source.id]: [{ ...event, id: '9007199254740993', id_str: '9007199254740993', profile_id: 'a'.repeat(32) }],
    });
    expect(exported.buckets[source.id].events[0]).toEqual(event);
    expect(exported.buckets[source.id]).not.toHaveProperty('profile_id');
    expect(parseImport(JSON.stringify(exported)).buckets[source.id].events[0]).toEqual(event);
  });

  test('stopwatch preserves exact elapsed and previously persisted nanoseconds for long intervals', () => {
    const now = Date.parse('2024-02-01T00:00:00.000Z');
    const expected = '2678399876543211';
    expect(stopwatchDuration(event, now)).toEqual({ duration: Number(expected) / 1e9, duration_ns: expected });
    expect(stopwatchDuration({ ...event, duration_ns: '2678399876543212' }, now).duration_ns).toBe('2678399876543212');
    expect(() => stopwatchDuration({ ...event, duration_ns: '9223372036854775808' }, now)).toThrow();
    expect(stopwatchDuration(event, Date.parse('2023-12-31T23:59:59Z')).duration_ns).toBe('0');
  });
});

describe('M6 fixture activity model', () => {
  test('UTC day, Monday week, month, year and all-time ranges are deterministic', () => {
    expect(day).toEqual({ start: '2024-11-04T00:00:00.000Z', end: '2024-11-05T00:00:00.000Z' });
    expect(periodRange('week', '2024-11-10')).toEqual({
      start: '2024-11-04T00:00:00.000Z',
      end: '2024-11-11T00:00:00.000Z',
    });
    expect(periodRange('month', '2024-12-31').end).toBe('2025-01-01T00:00:00.000Z');
    expect(periodRange('year', '2024-02-29').end).toBe('2025-01-01T00:00:00.000Z');
    expect(periodRange('alltime', '2024-11-04')).toEqual({});
    expect(shiftPeriod('month', '2024-12-31', 1)).toBe('2025-01-01');
    expect(shiftPeriod('week', '2024-11-04', -1)).toBe('2024-11-03');
  });

  test('rejects invalid dates, reversed custom ranges and unknown periods', () => {
    expect(() => periodRange('day', '2024-02-30')).toThrow();
    expect(() => periodRange('unknown', '2024-11-04')).toThrow();
    expect(() => customRange('2024-11-05', '2024-11-04')).toThrow();
    expect(customRange('2024-11-04', '2024-11-05').end).toBe('2024-11-06T00:00:00.000Z');
  });

  test('clips overlapping intervals and keeps zero-duration events on the left boundary only', () => {
    const event = { timestamp: '2024-11-04T09:00:00Z', duration: 3600, data: {} };
    const range = { start: '2024-11-04T09:30:00Z', end: '2024-11-04T10:00:00Z' };
    expect(clipEvent(event, range)).toEqual([Date.parse(range.start), Date.parse(range.end)]);
    expect(clipEvent({ ...event, timestamp: range.end }, range)).toBeNull();
    expect(clipEvent({ ...event, timestamp: range.start, duration: 0 }, range)).toEqual([
      Date.parse(range.start),
      Date.parse(range.start),
    ]);
    expect(clipEvent({ ...event, timestamp: range.end, duration: 0 }, range)).toBeNull();
  });

  test('host, app, category and AFK selections share exact group totals', () => {
    const filtered = selectRows(rows, { host: 'fixture-host', windowsOnly: true });
    expect(filtered.reduce((sum, row) => sum + row.duration, 0)).toBe(9000);
    const active = selectRows(rows, { host: 'fixture-host', windowsOnly: true, excludeAfk: true });
    expect(active.reduce((sum, row) => sum + row.duration, 0)).toBe(8400);
    expect(aggregateRows(active, categoryName)).toEqual([
      { name: 'Development', duration: 5400, count: 2 },
      { name: 'Research', duration: 3000, count: 3 },
    ]);
    expect(
      selectRows(rows, { host: 'fixture-b', windowsOnly: true, excludeAfk: true })[0].duration,
    ).toBe(1800);
    expect(selectRows(rows, { host: 'fixture-empty' })).toEqual([]);
    expect(
      selectRows(rows, { client: 'aw-watcher-web', search: 'тест', regex: true }),
    ).toHaveLength(1);
    expect(
      selectRows(rows, { windowsOnly: true, category: 'Research', minDuration: 1800 }),
    ).toHaveLength(2);
    expect(() => selectRows(rows, { search: '[', regex: true })).toThrow();
    expect(() => selectRows(rows, { minDuration: -1 })).toThrow();
  });

  test('indexed AFK selection preserves segments, touching boundaries and host isolation', () => {
    const window = fixtureBuckets['fixture-window'];
    const idle = fixtureBuckets['fixture-afk'];
    const otherIdle = { ...idle, id: 'other-afk', hostname: 'other' };
    const base = Date.parse('2024-11-04T00:00:00Z');
    const event = (id: number, start: number, duration: number, status?: string): ActivityEvent => ({
      id,
      timestamp: new Date(base + start * 1000).toISOString(),
      duration,
      data: status ? { status } : {},
    });
    const source = eventRows(
      { [window.id]: window, [idle.id]: idle, [otherIdle.id]: otherIdle },
      {
        [window.id]: [event(1, 0, 40), event(2, 20, 0), event(3, 10, 0)],
        [idle.id]: [
          event(4, 5, 10, 'afk'),
          event(5, 12, 8, 'afk'),
          event(6, 20, 5, 'afk'),
          event(7, 30, 0, 'afk'),
        ],
        [otherIdle.id]: [event(8, 0, 40, 'afk')],
      },
    );
    const selected = selectRows(source, { windowsOnly: true, excludeAfk: true });
    expect(selected.map((row) => [row.event.id, (row.start - base) / 1000, row.duration])).toEqual([
      [1, 0, 5],
      [2, 20, 0],
      [1, 25, 5],
      [1, 30, 10],
    ]);
    expect(
      selectRows(source, { windowsOnly: true, excludeAfk: true, minDuration: 6 }).map(
        (row) => row.duration,
      ),
    ).toEqual([10]);
    expect(selectRows(source, { windowsOnly: true }).map((row) => row.duration)).toEqual([40, 0, 0]);
  });

  test('export preserves UTF-8/quotes, exact selection and bucket ownership', () => {
    expect(csv([['Тест, "reference"', 'a\nb']])).toBe('"Тест, ""reference""","a\nb"\r\n');
    expect(csv([['=1+1', '  @synthetic', '\ttext', -2]])).toBe(
      '"\'=1+1","\'  @synthetic","\'\ttext","-2"\r\n',
    );
    const browser = rows.filter((row) => row.bucket.id === 'fixture-web');
    expect(eventCsv(browser)).toContain('fixture-web');
    expect(eventCsv(browser)).toContain('Тест');
    expect(eventCsv(browser)).not.toContain('fixture-window');
    const exported = bucketExport(fixtureBuckets, fixtureEventsByBucket);
    expect(exported.buckets['fixture-afk'].events).toHaveLength(2);
    expect(exported.buckets['fixture-empty'].events).toEqual([]);
    expect(exported.buckets['fixture-window'].events[0]).not.toHaveProperty('id');
    expect(exported.buckets['fixture-web'].events[0].data.title).toBe('Тест, "reference"');
  });
});

describe('M6 fixture transport and dataset', () => {
  test('isolates bucket events, counts and writes; invalid batch has no partial effect', async () => {
    const client = new ActivityWatchApiClient(new FixtureTransport());
    const signal = new AbortController().signal;
    const data = await loadDataset(client, {}, signal);
    expect(data.events['fixture-window']).toHaveLength(4);
    expect(data.events['fixture-afk']).toHaveLength(2);
    expect(data.events['fixture-empty']).toEqual([]);
    expect(data.buckets['fixture-web'].data.event_count).toBe(1);
    const event = { timestamp: '2024-11-05T00:00:00Z', duration: 1, data: { app: 'synthetic' } };
    await client.insertEvents('fixture-empty', [event]);
    expect(await client.getEvents('fixture-empty')).toHaveLength(1);
    expect(await client.getEvents('fixture-window')).toHaveLength(4);
    await expect(
      client.insertEvents('fixture-empty', [event, { ...event, duration: -1 }]),
    ).rejects.toThrow();
    expect(await client.getEvents('fixture-empty')).toHaveLength(1);
    await expect(loadDataset(client, {}, signal, 'missing')).rejects.toThrow('Источник не найден');
    await expect(client.getEvents('__proto__')).rejects.toThrow();
  });

  test('range overlap and query totals follow real fixture selection, not constants', async () => {
    const client = new ActivityWatchApiClient(new FixtureTransport());
    const range = { start: '2024-11-04T09:30:00Z', end: '2024-11-04T10:00:00Z' };
    const data = await loadDataset(client, range, new AbortController().signal, 'fixture-window');
    expect(data.events['fixture-window']).toHaveLength(1);
    expect(eventRows(data.buckets, data.events, range)[0].duration).toBe(1800);
    const [result, empty] = await client.query({
      query: 'fixture:activity',
      timeperiods: [`${range.start}/${range.end}`, '2024-11-05T00:00:00Z/2024-11-06T00:00:00Z'],
      options: { host: 'fixture-host' },
    });
    expect(result.duration).toBe(1800);
    expect(empty.duration).toBe(0);
    await expect(client.query({ query: 'arbitrary-dsl', timeperiods: ['day'] })).rejects.toThrow();
  });
});
