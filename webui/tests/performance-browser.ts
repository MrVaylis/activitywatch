import { eventRows, formatTimestamp, selectRows } from '../src/lib/activity/model';
import { groupTrendRows, trendRanges } from '../src/lib/activity/trends';
import { fixtureBuckets } from '../src/lib/api/fixtures';
import type { ActivityEvent, BucketMetadata } from '../src/lib/api/types';

// Этот тест собирается отдельно от production WebUI и запускается в реальном браузере.
const range = trendRanges(90, '2024-11-04').current;
const start = Date.parse(range.start);
const buckets: Record<string, BucketMetadata> = {
  windowA: { ...fixtureBuckets['fixture-window'], id: 'windowA', hostname: 'a' },
  windowB: { ...fixtureBuckets['fixture-window'], id: 'windowB', hostname: 'b' },
  idleA: { ...fixtureBuckets['fixture-afk'], id: 'idleA', hostname: 'a' },
  idleB: { ...fixtureBuckets['fixture-afk'], id: 'idleB', hostname: 'b' },
};

function makeEvents(count: number, stride: number, idle = false): ActivityEvent[] {
  return Array.from({ length: count }, (_, id): ActivityEvent => ({
    id,
    timestamp: new Date(start + id * stride * 1000 + (idle ? 15_000 : 0)).toISOString(),
    duration: idle ? 30 : 60,
    data: idle ? { status: 'afk' } : { app: 'synthetic', category: 'test' },
  }));
}

const denseEvents = { windowA: makeEvents(30_000, 240), windowB: makeEvents(30_000, 241) };
const afkEvents = {
  windowA: makeEvents(2_000, 60),
  windowB: makeEvents(2_000, 61),
  idleA: makeEvents(500, 240, true),
  idleB: makeEvents(500, 244, true),
};
const samples = 5;
const output = document.querySelector<HTMLPreElement>('#result')!;
const button = document.querySelector<HTMLButtonElement>('#run')!;

function frame(): Promise<number> {
  return new Promise((resolve) => requestAnimationFrame(resolve));
}

async function measure(operation: () => number) {
  const durations: number[] = [];
  const frameGaps: number[] = [];
  let checksum = 0;
  for (let iteration = 0; iteration <= samples; iteration++) {
    const previousFrame = await frame();
    const before = performance.now();
    const result = operation();
    const elapsed = performance.now() - before;
    const nextFrame = await frame();
    if (iteration === 0) checksum = result;
    else {
      if (result !== checksum) throw new Error('Unstable result');
      durations.push(elapsed);
      frameGaps.push(nextFrame - previousFrame);
    }
  }
  const median = [...durations].sort((a, b) => a - b)[Math.floor(samples / 2)];
  return { durations, median, frameGaps, checksum };
}

button.addEventListener('click', async () => {
  button.disabled = true;
  output.textContent = 'Running…';
  try {
    const denseRows = eventRows(buckets, denseEvents, range);
    const afkRows = eventRows(buckets, afkEvents, range);
    const clip = await measure(() => eventRows(buckets, denseEvents, range).length);
    const afk = await measure(() => {
      const selected = selectRows(afkRows, { windowsOnly: true, excludeAfk: true });
      return selected.length + selected.reduce((total, row) => total + row.duration, 0);
    });
    const trends = await measure(() =>
      groupTrendRows(denseRows, range, 'day').reduce((total, group) => total + group.duration, 0),
    );
    const dates = await measure(() => {
      let checksum = 0;
      for (let index = 0; index < 1200; index++) checksum += formatTimestamp(denseRows[index].start).length;
      return checksum;
    });
    output.textContent = JSON.stringify(
      { samples, denseRows: denseRows.length, afkRows: afkRows.length, clip, afk, trends, dates },
      null,
      2,
    );
  } catch (error) {
    output.textContent = `Error: ${String(error)}`;
  } finally {
    button.disabled = false;
  }
});
