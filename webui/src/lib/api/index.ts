import { ActivityWatchApiClient } from './client';
import { FixtureTransport } from './fixture-transport';

// По умолчанию используется только локальный синтетический набор.
export const api = new ActivityWatchApiClient(new FixtureTransport(), {
  cacheMaxEntries: 64,
  cacheTtlMs: 30_000,
});

export { ActivityWatchApiClient } from './client';
export { RequestCache } from './cache';
export { ApiError, RequestSupersededError } from './errors';
export { HttpApiTransport } from './http-transport';
export { FixtureTransport } from './fixture-transport';
export type * from './types';
