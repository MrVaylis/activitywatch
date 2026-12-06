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
const frameButton = document.querySelector<HTMLButtonElement>('#run-frames')!;
const frameOutput = document.querySelector<HTMLPreElement>('#frame-result')!;

function measure(operation: () => number) {
  const durations: number[] = [];
  let checksum = 0;
  for (let iteration = 0; iteration <= samples; iteration++) {
    const before = performance.now();
    const result = operation();
    const elapsed = performance.now() - before;
    if (iteration === 0) checksum = result;
    else {
      if (result !== checksum) throw new Error('Unstable result');
      durations.push(elapsed);
    }
  }
  const median = [...durations].sort((a, b) => a - b)[Math.floor(samples / 2)];
  return { durations, median, checksum };
}

// Диагностика rAF выполняется отдельно, чтобы throttling не задерживал вычислительный benchmark.
function measureFrames(timeoutMs = 2000) {
  return new Promise<{ status: 'complete' | 'timeout'; frameGaps: number[]; visibility: DocumentVisibilityState }>((resolve) => {
    const frameGaps: number[] = [];
    let previous: number | undefined;
    let handle = 0;
    const visibility = document.visibilityState;
    const finish = (status: 'complete' | 'timeout') => {
      clearTimeout(timer);
      cancelAnimationFrame(handle);
      resolve({ status, frameGaps, visibility });
    };
    const timer = window.setTimeout(() => finish('timeout'), timeoutMs);
    function sample(timestamp: number): void {
      if (previous !== undefined) frameGaps.push(timestamp - previous);
      previous = timestamp;
      if (frameGaps.length === samples) finish('complete');
      else handle = requestAnimationFrame(sample);
    }
    handle = requestAnimationFrame(sample);
  });
}

button.addEventListener('click', () => {
  button.disabled = true;
  output.textContent = 'Running…';
  try {
    const denseRows = eventRows(buckets, denseEvents, range);
    const afkRows = eventRows(buckets, afkEvents, range);
    const clip = measure(() => eventRows(buckets, denseEvents, range).length);
    const afk = measure(() => {
      const selected = selectRows(afkRows, { windowsOnly: true, excludeAfk: true });
      return selected.length + selected.reduce((total, row) => total + row.duration, 0);
    });
    const trends = measure(() =>
      groupTrendRows(denseRows, range, 'day').reduce((total, group) => total + group.duration, 0),
    );
    const dates = measure(() => {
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

frameButton.addEventListener('click', async () => {
  button.disabled = true;
  frameButton.disabled = true;
  frameOutput.textContent = 'Running…';
  try {
    frameOutput.textContent = JSON.stringify(await measureFrames(), null, 2);
  } finally {
    button.disabled = false;
    frameButton.disabled = false;
  }
});
