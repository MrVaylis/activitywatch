import { describe, expect, test } from 'bun:test';
import { resolveLegacyRoute } from '../src/lib/navigation/legacy-routes';

describe('legacy route inventory', () => {
  test('recognizes the preserved top-level route families', () => {
    const cases = [
      ['/home', 'home'],
      ['/activity/fixture-host/day/2024-11-04/view/summary', 'activity'],
      ['/buckets', 'buckets'],
      ['/buckets/fixture-window', 'bucket'],
      ['/timeline', 'timeline'],
      ['/trends', 'trends'],
      ['/trends/fixture-host', 'trends'],
      ['/report', 'report'],
      ['/query', 'query'],
      ['/alerts', 'alerts'],
      ['/timespiral', 'timespiral'],
      ['/settings', 'settings'],
      ['/category-builder', 'category-builder'],
      ['/stopwatch', 'stopwatch'],
      ['/work-report', 'work-report'],
      ['/billing', 'billing'],
      ['/analysis/activity', 'analysis'],
      ['/search', 'search'],
      ['/graph', 'graph'],
      ['/dev', 'dev'],
    ] as const;

    for (const [pathname, expectedKind] of cases) {
      expect(resolveLegacyRoute(pathname).kind).toBe(expectedKind);
      expect(resolveLegacyRoute(pathname).implemented).toBe(true);
    }
  });

  test('keeps settings deep links, legacy redirect, and trailing slashes', () => {
    const groups = [
      'general',
      'appearance',
      'categorization',
      'privacy',
      'developer',
      'notifications',
    ];

    for (const group of groups) {
      expect(resolveLegacyRoute(`/settings/${group}`).kind).toBe('settings');
      expect(resolveLegacyRoute(`/settings/${group}`).implemented).toBe(true);
    }

    const legacyBuilder = resolveLegacyRoute('/settings/category-builder');
    expect(legacyBuilder.kind).toBe('category-builder');
    expect(legacyBuilder.implemented).toBe(true);
    expect(legacyBuilder.redirectTo).toBe('/category-builder');
    expect(resolveLegacyRoute('/home/').kind).toBe('home');
  });

  test('exposes the initial native Query Explorer route', () => {
    expect(resolveLegacyRoute('/query').implemented).toBe(true);
  });

  test('limits the SPA fallback to paths present in its inventory', () => {
    for (const path of [
      '/api/v1/query',
      '/_app/immutable/missing.js',
      '/settings/unknown',
      '/settings/general/extra',
      '/buckets/fixture-window/extra',
      '/buckets/a%2Fb',
    ]) {
      expect(resolveLegacyRoute(path).kind).toBe('not-found');
    }
  });

  test('redirects an activity parent to its view while keeping explicit views and implemented fixture routes', () => {
    expect(resolveLegacyRoute('/activity/view/week/2024-11-04/view/work').params).toEqual({
      host: 'view', periodLength: 'week', date: '2024-11-04', viewId: 'work',
    });
    expect(resolveLegacyRoute('/activity/fixture-host/day/2024-11-04').redirectTo).toBe(
      '/activity/fixture-host/day/2024-11-04/view',
    );
    expect(
      resolveLegacyRoute('/activity/fixture-host/day/2024-11-04/view/summary').redirectTo,
    ).toBeUndefined();
    for (const path of [
      '/timeline',
      '/search',
      '/report',
      '/work-report',
      '/buckets/fixture-window',
    ]) {
      expect(resolveLegacyRoute(path).implemented).toBe(true);
    }
  });
});
