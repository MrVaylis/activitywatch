import { afterEach, describe, expect, test } from 'bun:test';
import {
  parsePresetCategorySets,
  presetCategoryConfig,
  researchEdition,
} from '../src/lib/activity/research';
import { NativeM6Client } from '../src/lib/api/native-m6';
import type { ApiRequest } from '../src/lib/api/types';

const globals = globalThis as Record<string, unknown>;
const runtimeKey = '__AW_PRESET_CATEGORY_SETS__';
const original = Object.getOwnPropertyDescriptor(globals, runtimeKey);
afterEach(() => {
  if (original) Object.defineProperty(globals, runtimeKey, original);
  else delete globals[runtimeKey];
});

const category = {
  name: ['Music & Audio'],
  rule: { type: 'regex' as const, regex: '^(?:Music & Audio|Spotify)$', ignore_case: true },
  data: { color: '#7CB342' },
};
const study = { id: 'research-study', name: 'Study', categories: [category] };
const optional = { id: 'research-default', name: 'Default', categories: [category] };
const empty = { sets: [], active_set_ids: [] };
const profileId = 'a'.repeat(32);

function reader(revision: string, value: unknown, calls: ApiRequest[] = []) {
  const envelope = { api_version: 'v1', mode: 'durable', profile_id: profileId };
  const responses: Record<string, unknown> = {
    '/v1/info': { ...envelope, durable_writes: true },
    '/v1/profile-bound/m6/capabilities': {
      ...envelope,
      contract_version: 1,
      capabilities: ['categories'],
    },
    '/v1/profile-bound/m6/settings/categories': {
      ...envelope,
      resource: 'categories',
      revision,
      value,
    },
  };
  return new NativeM6Client({
    async request<T>(request: ApiRequest): Promise<T> {
      calls.push(request);
      return responses[request.path] as T;
    },
  });
}

test('C189: без константы Vite бейдж отключён, в том числе при инъекции наборов', () => {
  globals[runtimeKey] = study;
  expect(researchEdition).toBe(false);
});

describe('C190: пресеты Research Edition', () => {
  test('JSON генератора преобразуется в поля M6, активен только первый набор', async () => {
    globals[runtimeKey] = JSON.stringify([study, optional]);
    const calls: ApiRequest[] = [];
    const snapshot = await reader('0', empty, calls).read(
      'categories',
      new AbortController().signal,
    );
    expect(snapshot.profileId).toBe(profileId);
    expect(snapshot.revision).toBe('0');
    expect(snapshot.value.active_set_ids).toEqual([study.id]);
    expect(snapshot.value.sets.map((set) => set.id)).toEqual([study.id, optional.id]);
    expect(snapshot.value.sets[0].categories).toEqual([
      { name: category.name, rule: category.rule, color: category.data.color },
    ]);
    expect(calls.map((request) => request.method)).toEqual(['GET', 'GET', 'GET']);
    expect(empty).toEqual({ sets: [], active_set_ids: [] });
  });

  test('объект из runtime копируется заново для каждого чтения', () => {
    globals[runtimeKey] = structuredClone(study);
    const first = presetCategoryConfig()!;
    first.sets[0].categories[0].name[0] = 'Изменено';
    first.sets[0].categories[0].rule.type = 'none';
    expect(presetCategoryConfig()!.sets[0].categories[0].name).toEqual(category.name);
    expect(presetCategoryConfig()!.sets[0].categories[0].rule).toEqual(category.rule);
  });

  test('некорректные данные пропускаются, первый валидный ID сохраняется', () => {
    expect(parsePresetCategorySets('{')).toEqual([]);
    expect(parsePresetCategorySets(Array(101).fill(study))).toEqual([]);
    const invalid = [
      null,
      { ...category, name: [' '] },
      { ...category, rule: { type: 'regex', regex: '[' } },
      { ...category, rule: { type: 'regex', regex: '(?=x)' } },
      { ...category, rule: { ...category.rule, ignore_case: 'true' } },
      { ...category, data: { color: 'bad' } },
    ];
    const sets = parsePresetCategorySets([
      { ...study, categories: invalid },
      { ...study, id: ' ' },
      { ...study, categories: [...invalid, category] },
      { ...study, name: 'Дубликат' },
    ]);
    expect(sets).toHaveLength(1);
    expect(sets[0].name).toBe(study.name);
    expect(sets[0].categories).toHaveLength(1);
  });

  test('сохранённые правки и явная очистка приоритетны', async () => {
    globals[runtimeKey] = study;
    const edited = { sets: [{ ...study, name: 'Мой набор', categories: [] }], active_set_ids: [] };
    const signal = new AbortController().signal;
    expect((await reader('1', edited).read('categories', signal)).value).toEqual(edited);
    expect((await reader('2', empty).read('categories', signal)).value).toEqual(empty);
    expect((await reader('0', edited).read('categories', signal)).value).toEqual(edited);
  });

  test('ошибка пресета не мешает чтению, ошибка ответа M6 не маскируется', async () => {
    const signal = new AbortController().signal;
    globals[runtimeKey] = '{';
    expect((await reader('0', empty).read('categories', signal)).value).toEqual(empty);
    globals[runtimeKey] = study;
    await expect(reader('0', { sets: [] }).read('categories', signal)).rejects.toThrow();
    await expect(reader('00', empty).read('categories', signal)).rejects.toThrow();
  });
});
