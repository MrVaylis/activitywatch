import { describe, expect, test } from 'bun:test';
import { fixtureBuckets, fixtureEventsByBucket } from '../src/lib/api/fixtures';
import { loadDataset } from '../src/lib/activity/dataset';
import {
  appendCategoryWord,
  categoryWords,
  hostSelection,
  isCategories,
  isPreferences,
  isViews,
  parseImport,
  parseStrictJson,
  updateCategoryBranch,
  type CategoryRule,
} from '../src/lib/activity/m6-model';
import { trendDevices, trendRanges, trendRows } from '../src/lib/activity/trends';

describe('M6 — категории и представления', () => {
  test('C165–C167: старые параметры и ограничения скрытых слов совпадают с Engine', () => {
    const old = { locale: 'ru-RU', startOfDay: '00:00', startOfWeek: 1, hostOrder: [] };
    const valid = (categoryBuilderIgnoredWords: unknown) =>
      isPreferences({ ...old, categoryBuilderIgnoredWords });
    expect(isPreferences(old)).toBe(true);
    expect(valid([])).toBe(true);
    expect(valid(['Код', 'код', 'C++', '𐐀'.repeat(32)])).toBe(true);
    const limit = Array.from({ length: 1000 }, (_, i) => 'w' + i);
    expect(valid(limit)).toBe(true);
    for (const invalid of [null, 'Код', [42], ['Код', 'Код'], ['a'], ['два слова'],
      ['a\0b'], ['𐐀'.repeat(33)], [...limit, 'extra']]) expect(valid(invalid)).toBe(false);
  });

  const rule = (name: string[]): CategoryRule => ({ name, rule: { type: 'none' } });
  const rules = [rule(['Work']), rule(['Work', 'Code']), rule(['Workshop']), rule(['Home', 'Code'])];
  test('слова считаются один раз на событие и добавляются как литералы', () => {
    const event = { timestamp: '2024-01-01T00:00:00Z', duration: 1, data: { app: 'C++', title: 'C++ Код' } };
    expect(categoryWords([event, { ...event, data: { title: 'Код' } }])).toEqual([['Код', 2], ['C++', 1]]);
    expect(appendCategoryWord('(?i)App', 'C++')).toBe('(?i)App|C\\+\\+');
    expect(appendCategoryWord('', 'a.b')).toBe('a\\.b');
  });

  test('перенос и удаление ветки затрагивают только дочерние пути', () => {
    const renamed = updateCategoryBranch(rules, 0, rule(['Office']));
    expect(renamed[1].name).toEqual(['Office', 'Code']);
    expect(renamed.slice(2)).toEqual(rules.slice(2));
    expect(updateCategoryBranch(rules, 0, null)).toEqual(rules.slice(2));
    expect(() => updateCategoryBranch(rules, 0, rule(['Home']))).toThrow();
    expect(() => updateCategoryBranch(rules, 0, rule(['Work', 'Sub']))).toThrow();
    expect(rules[1].name).toEqual(['Work', 'Code']);
  });

  test('проверяет формат правил до записи в профиль', () => {
    const config = (regex: string, color: unknown = '#aabbcc') => ({
      active_set_ids: ['s'],
      sets: [{ id: 's', name: 'S', categories: [
        { name: ['A'], color, rule: { type: 'regex', regex, ignore_case: true } },
      ] }],
    });
    expect(isCategories(config('(?i)(?:Work|App)\\s+[A-Z]{1,3}'))).toBe(true);
    for (const invalid of ['(?=a)', '(a)\\1', 'a{10001}', '[', 'a\nb'])
      expect(isCategories(config(invalid))).toBe(false);
    expect(isCategories(config('valid', null))).toBe(false);
    expect(isCategories({ ...config('valid'), unexpected: true })).toBe(false);
    expect(() => parseStrictJson('{"sets":[],"\\u0073ets":[]}')).toThrow();
  });

  test('сохраняет произвольный порядок виджетов и отклоняет неоднозначные конфигурации', () => {
    const view = {
      id: 'custom', name: 'Work', widgets: ['events', 'apps'],
      filters: { search: '', category: 'Work / Code', excludeAfk: true },
    };
    expect(isViews([view])).toBe(true);
    expect(isViews([view, view])).toBe(false);
    expect(isViews([{ ...view, id: 'summary' }])).toBe(false);
    expect(isViews([{ ...view, widgets: ['apps', 'apps'] }])).toBe(false);
    expect(isViews([{ ...view, filters: { ...view.filters, extra: true } }])).toBe(false);
  });
});

describe('M6 — выбор и приоритет устройств', () => {
  test('несколько устройств с запятыми и пробелами в именах', () => {
    expect(hostSelection('@devices:a%2Cb,c%20d,a%2Cb', ['a,b', 'c d'])).toEqual(['a,b', 'c d']);
  });

  test('сводка сохраняет список устройств без чтения посторонних событий', async () => {
    const reads: string[] = [];
    const dataset = await loadDataset({
      getBuckets: async () => fixtureBuckets,
      getEvents: async (id) => { reads.push(id); return fixtureEventsByBucket[id]; },
    }, {}, new AbortController().signal, undefined, undefined, undefined, undefined,
    (bucket) => bucket.type === 'currentwindow');
    expect(reads).not.toContain('fixture-web');
    expect(dataset.buckets['fixture-web']).toEqual(fixtureBuckets['fixture-web']);
    expect(dataset.events['fixture-web']).toEqual([]);
  });

  test('тренды учитывают профиль, AFK и приоритет до фильтрации категорий', () => {
    const { current } = trendRanges(7, '2024-11-04');
    const event = fixtureEventsByBucket['fixture-window-b'][0];
    const dataset = {
      buckets: fixtureBuckets, events: fixtureEventsByBucket,
      hostOrder: ['fixture-b', 'fixture-host'], categories: new Map([[event, 'B']]),
    };
    expect(trendDevices(fixtureBuckets, '@all').unknownHost).toBe(false);
    const selected = trendRows(dataset, current, '@all');
    expect(selected.reduce((total, row) => total + row.duration, 0)).toBe(8400);
    expect(selected.filter((row) => row.category === 'B').map((row) => row.duration)).toEqual([1800]);
    const reversed = trendRows({ ...dataset, hostOrder: ['fixture-host'] }, current, '@all');
    expect(reversed.some((row) => row.category === 'B')).toBe(false);
    expect(reversed.reduce((total, row) => total + row.duration, 0)).toBe(8400);
  });
});

describe('M6 — предпросмотр импорта', () => {
  const start = '2024-02-29T01:00:00.000000001+01:00';
  const event = { timestamp: start, data: {}, duration_ns: '2' };
  const bucket = { id: 'a', hostname: 'A', type: 'currentwindow', client: 'fixture', events: [event] };
  const file = (extra: object) => JSON.stringify({ buckets: { a: { ...bucket, ...extra } } });
  test('границы сравниваются с точностью до наносекунд с учётом часового пояса', () => {
    const metadata = { start, end: '2024-02-29T00:00:00.000000003Z' };
    expect(parseImport(file({ metadata })).buckets.a.events[0].duration_ns).toBe('2');
    expect(() => parseImport(file({ metadata: { end: start } }))).toThrow();
    expect(() => parseImport(file({ metadata, events: [] }))).toThrow();
    expect(parseImport(file({ events: [{ timestamp: start, data: {} }] })).buckets.a.events[0].duration).toBe(0);
  });
  test('не принимает невозможные даты, переполнение диапазона и слишком длинный hostname', () => {
    for (const timestamp of ['2024-02-31T00:00:00Z', '2024-01-01', '2262-04-11T23:47:16.854775807Z'])
      expect(() => parseImport(file({ events: [{ ...event, timestamp }] }))).toThrow();
    expect(() => parseImport(file({ hostname: 'я'.repeat(257) }))).toThrow();
  });
});
