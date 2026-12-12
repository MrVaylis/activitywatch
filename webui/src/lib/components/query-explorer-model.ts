import type { JsonValue } from '#lib/api/types.ts';
import { parseDate } from '#lib/activity/model.ts';

export const queryFunctions = [
  'categorize', 'chunk_events_by_key', 'concat', 'contains', 'exclude_keyvals',
  'filter_keyvals', 'filter_keyvals_regex', 'filter_period_intersect', 'find_bucket',
  'flood', 'limit_events', 'merge_events_by_keys', 'merge_subwatcher_fields', 'nop',
  'period_union', 'print', 'query_bucket', 'query_bucket_eventcount', 'query_bucket_names',
  'simplify_window_titles', 'sort_by_duration', 'sort_by_timestamp', 'split_url_events',
  'sum_durations', 'tag', 'union_no_overlap',
] as const;

const functionNames = new Set<string>(queryFunctions);
// ? обозначает необязательный аргумент, ... — произвольное число аргументов.
export const queryParameters: Record<typeof queryFunctions[number], string[]> = {
  categorize: ['events', 'rules'],
  chunk_events_by_key: ['events', 'key'],
  concat: ['...events'],
  contains: ['listOrDict', 'value'],
  exclude_keyvals: ['events', 'key', 'values'],
  filter_keyvals: ['events', 'key', 'values'],
  filter_keyvals_regex: ['events', 'key', 'regex'],
  filter_period_intersect: ['events', 'periods'],
  find_bucket: ['prefix', 'hostname?'],
  flood: ['events', 'pulsetime?'],
  limit_events: ['events', 'limit'],
  merge_events_by_keys: ['events', 'keys'],
  merge_subwatcher_fields: ['base', 'subwatcher', 'keys', 'conflict?'],
  nop: [],
  period_union: ['events', 'other'],
  print: ['...values'],
  query_bucket: ['bucketId'],
  query_bucket_eventcount: ['bucketId'],
  query_bucket_names: [],
  simplify_window_titles: ['events', 'key'],
  sort_by_duration: ['events'],
  sort_by_timestamp: ['events'],
  split_url_events: ['events'],
  sum_durations: ['events'],
  tag: ['events', 'rules'],
  union_no_overlap: ['events', 'other'],
};
export const MAX_QUERY_BYTES = 4096;
export const MAX_SAVED_QUERIES = 30;
export const CHART_ROW_LIMIT = 40;

export interface QueryEntry {
  id: string;
  name: string;
  query: string;
  from: string;
  to: string;
}

export function queryError(query: string): string {
  if (!query.trim()) return 'Введите Query DSL.';
  if (query.length > MAX_QUERY_BYTES || new TextEncoder().encode(query).length > MAX_QUERY_BYTES) {
    return `Запрос превышает лимит ${MAX_QUERY_BYTES} байт UTF-8.`;
  }
  return '';
}

export function queryTimeperiod(from: string, to: string): string {
  const start = parseDate(from);
  const end = parseDate(to);
  if (start > end) throw new Error('Начало диапазона позже окончания');
  // DSL использует включительную границу с наносекундной точностью.
  return `${start.toISOString()}/${to}T23:59:59.999999999Z`;
}

export function rangeError(from: string, to: string): string {
  try {
    queryTimeperiod(from, to);
    return '';
  } catch (error) {
    return error instanceof Error ? error.message : 'Некорректный диапазон.';
  }
}

type QueryToken = {
  text: string;
  kind: 'function' | 'keyword' | 'string' | 'comment' | 'number' | 'plain';
  start: number;
  end: number;
};

const keywords = new Set(['RETURN', 'return', 'if', 'elif', 'else', 'true', 'false', 'True', 'False',
  'TIMEINTERVAL', 'STARTTIME', 'ENDTIME']);

function lexQuery(query: string): QueryToken[] {
  // Незакрытые строки тоже считаем строками, пока пользователь редактирует DSL.
  return Array.from(query.matchAll(/#[^\n]*|"(?:\\"|\\(?!")|[^"\\])*(?:"|$)|[A-Za-z_][A-Za-z_0-9]*|\d+(?:\.\d*)?|\s+|./gs), (match) => {
    const text = match[0];
    const start = match.index ?? 0;
    const kind = functionNames.has(text) ? 'function' : keywords.has(text) ? 'keyword' :
      text.startsWith('"') ? 'string' : text.startsWith('#') ? 'comment' : /^\d/.test(text) ? 'number' : 'plain';
    return { text, kind, start, end: start + text.length };
  });
}

export function highlightQuery(query: string): { text: string; kind: string }[] {
  if (query.length > MAX_QUERY_BYTES) return [{ text: query, kind: 'plain' }];
  return lexQuery(query).map(({ text, kind }) => ({ text, kind }));
}

function isOpenString(text: string): boolean {
  return text.length === 1 || !text.endsWith('"') || text.endsWith('\\"');
}

export function querySignature(name: string): string {
  if (!functionNames.has(name)) return name;
  return `${name}(${queryParameters[name as keyof typeof queryParameters].join(', ')})`;
}

// Подсказки не блокируют запуск. Движок разрешает присваивать функции переменным.
export function queryDiagnostic(query: string): string {
  const error = queryError(query);
  if (error) return error;
  const tokens = lexQuery(query).filter(({ kind, text }) => kind !== 'comment' && text.trim());
  const closing = new Map([['(', ')'], ['[', ']'], ['{', '}']]);
  const stack: { token: QueryToken; close: string; caller?: QueryToken; commas: number }[] = [];
  const assigned = new Set<string>();
  const at = (token: QueryToken, message: string) => {
    const lines = query.slice(0, token.start).split('\n');
    return `Строка ${lines.length}, столбец ${Array.from(lines.at(-1) ?? '').length + 1}. ${message}`;
  };
  let previous: QueryToken | undefined;
  let hasReturn = false;
  for (const token of tokens) {
    const { text } = token;
    if (token.kind === 'string' && isOpenString(text)) return at(token, 'Незакрытая строка.');
    if (text === 'return' || text === 'RETURN') hasReturn = true;
    if (text === '=' && previous?.kind === 'function') assigned.add(previous.text);
    const close = closing.get(text);
    if (close) {
      const caller = text === '(' && previous?.kind === 'function' && !assigned.has(previous.text) ? previous : undefined;
      stack.push({ token, close, caller, commas: 0 });
    } else if (text === ',' && stack.length) {
      if (previous?.text === ',' || previous === stack.at(-1)?.token) return at(token, 'Пропущено значение перед запятой.');
      stack[stack.length - 1]!.commas++;
    } else if ([')', ']', '}'].includes(text)) {
      const frame = stack.pop();
      if (!frame) return at(token, `Лишняя скобка «${text}».`);
      if (frame.close !== text) return at(token, `Ожидается «${frame.close}» вместо «${text}».`);
      if (previous?.text === ',') return at(previous, 'Пропущено значение после запятой.');
      if (frame.caller) {
        const name = frame.caller.text as keyof typeof queryParameters;
        const params = queryParameters[name];
        const count = previous === frame.token ? 0 : frame.commas + 1;
        if (!params[0]?.startsWith('...') &&
            (count > params.length || count < params.filter((param) => !param.endsWith('?')).length)) {
          return at(frame.caller, `Проверьте число аргументов в ${querySignature(name)}. Передано ${count}.`);
        }
      }
    }
    previous = token;
  }
  const open = stack.at(-1);
  if (open) return at(open.token, `Не хватает закрывающей скобки «${open.close}».`);
  if (previous && ![';', '}'].includes(previous.text)) return at(previous, 'Завершите выражение знаком «;».');
  return hasReturn ? '' : 'Укажите результат через RETURN = выражение; или return выражение;';
}

function completionRange(query: string, start: number, end: number) {
  if (query.length > MAX_QUERY_BYTES || start < 0 || end < start || end > query.length) return null;
  const tokens = lexQuery(query);
  for (const token of tokens) {
    if (token.kind !== 'string' && token.kind !== 'comment') continue;
    const open = token.kind === 'comment' || isOpenString(token.text);
    const inside = start === end
      ? start > token.start && (start < token.end || (open && start === token.end))
      : start < token.end && end > token.start;
    if (inside) return null;
  }
  const identifiers = tokens.filter((token) => /^[A-Za-z_][A-Za-z_0-9]*$/.test(token.text));
  const left = identifiers.find((token) => token.start <= start && (start < token.end || (start === end && start === token.end)));
  const right = identifiers.find((token) => (token.start < end || (start === end && token.start === end)) && end < token.end);
  const replaceStart = left?.start ?? start;
  const replaceEnd = right?.end ?? end;
  return { start: replaceStart, end: replaceEnd, prefix: query.slice(replaceStart, start) };
}

export function queryCompletions(query: string, cursor: number, end = cursor): readonly string[] {
  const range = completionRange(query, cursor, end);
  if (!range) return [];
  return range.prefix ? queryFunctions.filter((name) => name.startsWith(range.prefix)) : queryFunctions;
}

export function completeQuery(query: string, start: number, end: number, name: string) {
  const range = completionRange(query, start, end);
  if (!range || !functionNames.has(name)) return { query, cursor: start };
  const beginning = query.slice(0, range.start);
  const rest = query.slice(range.end);
  const existingCall = /^[ \t\r\n]*\(/.exec(rest);
  const suffix = existingCall ? '' : '()';
  return {
    query: `${beginning}${name}${suffix}${rest}`,
    cursor: beginning.length + name.length + (existingCall?.[0].length ?? 1),
  };
}

export function readSavedQueries(raw: string | null): QueryEntry[] {
  if (!raw) return [];
  try {
    const records: unknown = JSON.parse(raw);
    if (!Array.isArray(records)) return [];
    const ids = new Set<string>();
    return records.slice(0, MAX_SAVED_QUERIES).filter((value): value is QueryEntry => {
      if (value === null || typeof value !== 'object' || typeof value.id !== 'string' ||
          !value.id || ids.has(value.id) || typeof value.name !== 'string' || !value.name.trim() ||
          value.name.length > 100 || typeof value.query !== 'string' || queryError(value.query) ||
          typeof value.from !== 'string' || typeof value.to !== 'string' || rangeError(value.from, value.to)) return false;
      ids.add(value.id);
      return true;
    });
  } catch {
    return [];
  }
}

type Row = Record<string, JsonValue>;

function isRow(value: JsonValue): value is Row {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

export function resultRows(result: JsonValue[]): Row[] {
  // Каждый результат соответствует одному запрошенному периоду. Explorer передаёт один период.
  const value = result.length === 1 ? result[0] : result;
  const values = Array.isArray(value) ? value : [value];
  return values.map((entry) => isRow(entry) ? entry : { value: entry });
}

export function resultColumns(rows: Row[]): string[] {
  return Array.from(new Set(rows.flatMap((row) => Object.keys(row))));
}

export function resultCell(row: Row, key: string): JsonValue | undefined {
  return Object.prototype.hasOwnProperty.call(row, key) ? row[key] : undefined;
}

export function displayValue(value: JsonValue | undefined): string {
  if (value === undefined) return '';
  return typeof value === 'string' ? value : (JSON.stringify(value) ?? '');
}

function isChartNumber(value: JsonValue | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

export function resultChartColumns(rows: Row[]): string[] {
  const sample = rows.slice(0, CHART_ROW_LIMIT);
  return resultColumns(sample).filter((key) => sample.some((row) => isChartNumber(resultCell(row, key))));
}

export function resultChartValues(rows: Row[], key: string | undefined): { label: string; value: number }[] {
  if (key === undefined) return [];
  return rows.slice(0, CHART_ROW_LIMIT).flatMap((row, index) => {
    const value = resultCell(row, key);
    if (!isChartNumber(value)) return [];
    const data = resultCell(row, 'data');
    const eventLabel = data !== undefined && isRow(data)
      ? resultCell(data, 'app') ?? resultCell(data, 'title') ?? resultCell(data, 'category') : undefined;
    const label = resultCell(row, 'name') ?? resultCell(row, 'app') ?? resultCell(row, 'category') ?? eventLabel ??
      resultCell(row, 'timestamp') ?? String(index + 1);
    return [{ label: displayValue(label), value }];
  });
}

function csvCell(value: JsonValue | undefined): string {
  let text = displayValue(value);
  // Локальный экспорт может быть открыт в spreadsheet. Строки не должны исполняться как формулы.
  if (typeof value === 'string' && /^\s*[=+@\-＝＋－＠\t\r\n]/u.test(text)) text = `'${text}`;
  return `"${text.replaceAll('"', '""')}"`;
}

export function resultCsv(rows: Row[], columns: string[]): string {
  return [columns.map(csvCell).join(','), ...rows.map((row) => columns.map((key) => csvCell(resultCell(row, key))).join(','))].join('\r\n');
}
