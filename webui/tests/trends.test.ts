import { describe, expect, test } from 'bun:test';
import { loadDataset } from '../src/lib/activity/dataset';
import { selectRows } from '../src/lib/activity/model';
import { groupTrendRows, trendDevices, trendRanges, trendRows } from '../src/lib/activity/trends';
import { ActivityWatchApiClient } from '../src/lib/api/client';
import { FixtureTransport } from '../src/lib/api/fixture-transport';
import { fixtureBuckets } from '../src/lib/api/fixtures';
import { resolveLegacyRoute } from '../src/lib/navigation/legacy-routes';

describe('M6 fixture trends', () => {
  test('resolves both routes, uses explicit devices and handles stale or empty host lists', () => {
    const root = resolveLegacyRoute('/trends');
    const device = resolveLegacyRoute('/trends/fixture%2Db/');
    const stale = resolveLegacyRoute('/trends/missing');
    expect(root.implemented).toBe(true);
    expect(device.implemented).toBe(true);
    expect(device.params?.host).toBe('fixture-b');
    expect(trendDevices(fixtureBuckets, root.params?.host).host).toBe('fixture-host');
    expect(trendDevices(fixtureBuckets, device.params?.host).host).toBe('fixture-b');
    expect(trendDevices(fixtureBuckets, stale.params?.host)).toMatchObject({
      host: 'fixture-host',
      unknownHost: true,
    });
    expect(trendDevices({}, stale.params?.host)).toEqual({
      hosts: [],
      host: undefined,
      unknownHost: true,
    });
  });

  test('anchors both windows on the selected UTC date and moves fixture data between them', async () => {
    const seven = trendRanges(7, '2024-11-11');
    const thirty = trendRanges(30, '2024-11-11');
    const ninety = trendRanges(90, '2024-11-11');
    expect(seven).toEqual({
      current: { start: '2024-11-05T00:00:00.000Z', end: '2024-11-12T00:00:00.000Z' },
      previous: { start: '2024-10-29T00:00:00.000Z', end: '2024-11-05T00:00:00.000Z' },
    });
    expect(thirty.current.start).toBe('2024-10-13T00:00:00.000Z');
    expect(ninety.current.start).toBe('2024-08-14T00:00:00.000Z');

    const client = new ActivityWatchApiClient(new FixtureTransport());
    const dataset = await loadDataset(
      client,
      { start: ninety.previous.start, end: ninety.current.end },
      new AbortController().signal,
    );
    expect(trendRows(dataset, seven.current, 'fixture-host')).toEqual([]);
    expect(trendRows(dataset, seven.previous, 'fixture-host')).toHaveLength(5);
    expect(trendRows(dataset, thirty.current, 'fixture-host')).toHaveLength(5);
    expect(trendRows(dataset, thirty.current, 'fixture-empty')).toEqual([]);
    expect(trendRows(dataset, thirty.current, 'fixture-b').map((row) => row.duration)).toEqual([
      1800,
    ]);

    const research = selectRows(trendRows(dataset, thirty.current, 'fixture-host'), {
      category: 'Research',
    });
    const total = research.reduce((sum, row) => sum + row.duration, 0);
    expect(total).toBe(3000);
    for (const grouping of ['day', 'week'] as const) {
      const groups = groupTrendRows(research, thirty.current, grouping);
      expect(groups.reduce((sum, group) => sum + group.duration, 0)).toBe(total);
      expect(groups.filter((group) => group.duration > 0)).toHaveLength(1);
    }
  });

  test('splits crossing intervals at comparison, midnight and Monday boundaries', () => {
    const { current, previous } = trendRanges(7, '2024-11-04');
    const id = 'fixture-window';
    const dataset = {
      buckets: { [id]: fixtureBuckets[id] },
      events: {
        [id]: [
          { timestamp: '2024-10-28T23:30:00Z', duration: 7200, data: {} },
          { timestamp: '2024-11-03T23:30:00Z', duration: 7200, data: {} },
          { timestamp: '2024-11-05T00:00:00Z', duration: 60, data: {} },
        ],
      },
    };
    const rows = trendRows(dataset, current, 'fixture-host');
    expect(trendRows(dataset, previous, 'fixture-host').map((row) => row.duration)).toEqual([1800]);
    expect(groupTrendRows(rows, current, 'day').map((group) => group.duration)).toEqual([
      5400, 0, 0, 0, 0, 1800, 5400,
    ]);
    expect(groupTrendRows(rows, current, 'week')).toEqual([
      {
        start: Date.parse(current.start),
        end: Date.parse('2024-11-04T00:00:00Z'),
        duration: 7200,
      },
      {
        start: Date.parse('2024-11-04T00:00:00Z'),
        end: Date.parse(current.end),
        duration: 5400,
      },
    ]);
  });
});
