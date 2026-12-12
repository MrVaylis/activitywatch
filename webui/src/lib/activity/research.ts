import { isCategories, isRecord, type CategoryConfig, type CategorySet } from './m6-model';

declare const AW_RESEARCH_EDITION: boolean;
declare const AW_PRESET_CATEGORY_SETS: string;

export const researchEdition =
  typeof AW_RESEARCH_EDITION !== 'undefined' && AW_RESEARCH_EDITION === true;

function parseSet(raw: unknown): CategorySet | undefined {
  if (!isRecord(raw) || !Array.isArray(raw.categories) || raw.categories.length > 1000)
    return undefined;

  const { id, name = id } = raw;
  if (typeof id !== 'string' || typeof name !== 'string') return undefined;
  const categories: CategorySet['categories'] = [];
  for (const entry of raw.categories) {
    if (!isRecord(entry) || !isRecord(entry.rule) || !Array.isArray(entry.name)) continue;
    if (entry.name.length > 10) continue;
    const { type, regex, ignore_case } = entry.rule;
    if (type !== 'regex' && type !== 'none') continue;
    // У M6 нет выбора полей. Не расширяем ограниченное правило до всех полей события.
    if (entry.rule.select_keys !== undefined) continue;
    if (type === 'regex') {
      if (typeof regex !== 'string' || regex.length > 500) continue;
      // Сервер M6 не принимает lookaround, именованные группы и обратные ссылки JS.
      const pattern = regex.replace(/^\(\?i\)/, '');
      if (!pattern || /\(\?(?!:)|\\[1-9]|\p{Cc}/u.test(pattern)) continue;
    }

    // Генератор хранит цвет в data.color. Сервер отклоняет лишние поля при сохранении.
    const color = isRecord(entry.data) ? entry.data.color : entry.color;
    if (
      color !== undefined &&
      (typeof color !== 'string' || !/^#(?:[\da-f]{3}|[\da-f]{6})$/i.test(color))
    )
      continue;
    const rule =
      type === 'none'
        ? { type }
        : { type, regex, ...(ignore_case === undefined ? {} : { ignore_case }) };
    const category = { name: [...entry.name], rule, ...(color === undefined ? {} : { color }) };
    const candidate: unknown = {
      sets: [{ id, name, categories: [category] }],
      active_set_ids: [],
    };
    if (isCategories(candidate)) categories.push(candidate.sets[0].categories[0]);
  }
  if (categories.length) return { id, name, categories };
}

export function parsePresetCategorySets(input: unknown): CategorySet[] {
  try {
    if (!input) return [];
    const value: unknown = typeof input === 'string' ? JSON.parse(input) : input;
    const items = Array.isArray(value) ? value : [value];
    if (items.length > 100) return [];
    const sets = new Map<string, CategorySet>();
    for (const item of items) {
      const set = parseSet(item);
      if (set && !sets.has(set.id)) sets.set(set.id, set);
    }
    return [...sets.values()];
  } catch {
    // Ошибка внешнего JSON не должна блокировать чтение категорий профиля.
    return [];
  }
}

export function presetCategoryConfig(): CategoryConfig | undefined {
  const runtime = (globalThis as Record<string, unknown>).__AW_PRESET_CATEGORY_SETS__;
  const builtIn =
    typeof AW_PRESET_CATEGORY_SETS === 'undefined' ? undefined : AW_PRESET_CATEGORY_SETS;
  const sets = parsePresetCategorySets(runtime ?? builtIn);
  if (sets.length) return { sets, active_set_ids: [sets[0].id] };
}
