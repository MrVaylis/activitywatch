import { ActivityWatchApiClient } from './client';
import { FixtureTransport } from './fixture-transport';
import { NativeReadClient } from './native-data';

// По умолчанию используется только локальный синтетический набор.
export const api = new ActivityWatchApiClient(new FixtureTransport(), {
  cacheMaxEntries: 64,
  cacheTtlMs: 30_000,
});

// Встроенная сборка всегда обращается к engine. Standalone/dev остаются
// демонстрационными, никакого silent fallback при сбое native API.
export const nativeMode = import.meta.env.MODE === 'embedded';
export const activityApi: Pick<ActivityWatchApiClient, 'getInfo' | 'getBuckets' | 'getEvents' | 'invalidateData'> =
  nativeMode ? new NativeReadClient() : api;
export const activityDate = nativeMode ? new Date().toISOString().slice(0, 10) : '2024-11-04';
export const activityPath = `/activity/${nativeMode ? '@all' : 'fixture-host'}/day/${activityDate}/view/summary`;

export { ActivityWatchApiClient } from './client';
export { RequestCache } from './cache';
export { ApiError, RequestSupersededError } from './errors';
export { HttpApiTransport } from './http-transport';
export { FixtureTransport } from './fixture-transport';
export type * from './types';
