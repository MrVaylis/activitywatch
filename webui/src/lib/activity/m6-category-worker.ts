import type { CategoryRule } from './m6-model';

export interface CategoryJob {
  rules: CategoryRule[];
  values: string[][];
}

// Изолированный worker: регулярные выражения не блокируют UI. Порядок соответствует
// legacy classify: более глубокий путь, при одинаковой глубине последнее правило.
self.addEventListener('message', (message: MessageEvent<CategoryJob>) => {
  try {
    const rules = message.data.rules
      .flatMap((rule, index) => {
        if (rule.rule.type !== 'regex' || !rule.rule.regex) return [];
        const inline = rule.rule.regex.startsWith('(?i)');
        const pattern = inline ? rule.rule.regex.slice(4) : rule.rule.regex;
        if (!pattern) return [];
        return [
          {
            name: rule.name.join(' / '),
            depth: rule.name.length,
            index,
            regex: new RegExp(pattern, inline || rule.rule.ignore_case ? 'iu' : 'u'),
          },
        ];
      })
      .sort((a, b) => b.depth - a.depth || b.index - a.index);
    const cache = new Map<string, string>();
    const categories = message.data.values.map((values) => {
      const key = JSON.stringify(values);
      const cached = cache.get(key);
      if (cached !== undefined) return cached;
      const category =
        rules.find((rule) => values.some((value) => rule.regex.test(value)))?.name ??
        'Без категории';
      cache.set(key, category);
      return category;
    });
    self.postMessage({ categories });
  } catch {
    self.postMessage({ error: true });
  }
});
