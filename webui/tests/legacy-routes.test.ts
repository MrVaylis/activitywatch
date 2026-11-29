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
    }

    const legacyBuilder = resolveLegacyRoute('/settings/category-builder');
    expect(legacyBuilder.kind).toBe('category-builder');
    expect(legacyBuilder.redirectTo).toBe('/category-builder');
    expect(resolveLegacyRoute('/home/').kind).toBe('home');
  });
});
