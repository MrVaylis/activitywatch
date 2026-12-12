import { describe, expect, test } from 'bun:test';
import {
  CHART_ROW_LIMIT, completeQuery, displayValue, highlightQuery, queryCompletions, queryDiagnostic, queryError, queryFunctions,
  queryParameters, querySignature,
  queryTimeperiod, rangeError, readSavedQueries, resultCell, resultChartColumns, resultChartValues, resultColumns, resultCsv, resultRows,
} from '../src/lib/components/query-explorer-model';

describe('Query Explorer source model', () => {
  test('registers all 26 function completions without duplicates', () => {
    expect(new Set(queryFunctions).size).toBe(26);
    expect(Object.keys(queryParameters).sort()).toEqual([...queryFunctions].sort());
    expect(queryCompletions('RETURN = query_b', 16)).toEqual([
      'query_bucket', 'query_bucket_eventcount', 'query_bucket_names',
    ]);
    expect(completeQuery('RETURN = query_b;', 16, 16, 'query_bucket').query).toBe('RETURN = query_bucket();');
    expect(completeQuery('RETURN = [];', 9, 11, 'nop')).toEqual({ query: 'RETURN = nop();', cursor: 13 });
  });

  test('locates incomplete strings, mismatched brackets and invalid calls while typing', () => {
    expect(queryDiagnostic('# пример\nRETURN = nop(1);')).toContain('Строка 2, столбец 10.');
    expect(queryDiagnostic('RETURN = "😀" + (];')).toContain('столбец 17.');
    expect(queryDiagnostic('RETURN = "текст')).toContain('Незакрытая строка');
    expect(queryDiagnostic('RETURN = [nop();')).toContain('«]»');
    expect(queryDiagnostic('RETURN = [nop(),];')).toContain('после запятой');
    expect(queryDiagnostic('RETURN = nop()')).toContain('Завершите');
    expect(queryDiagnostic('x = nop();')).toContain('RETURN');
    expect(querySignature('query_bucket_eventcount')).toBe('query_bucket_eventcount(bucketId)');
    expect(queryDiagnostic('RETURN = query_bucket_eventcount();')).toContain('query_bucket_eventcount(bucketId)');
    expect(queryDiagnostic('RETURN = simplify_window_titles([]);')).toContain('simplify_window_titles(events, key)');
  });

  test('handles nested calls, comments, optional and variadic arguments and function aliases', () => {
    for (const source of [
      'RETURN = simplify_window_titles(query_bucket(find_bucket("test", "host")), "title");',
      'return contains({"key": [1, 2]}, "key");',
      'print("# \\" )", 1, 2); # ]\nRETURN = concat([], [], []);',
      'if True { RETURN = flood([]); } else { RETURN = flood([], 5); }',
      'return merge_subwatcher_fields([], [], ["key"], "base_wins");',
      'nop = query_bucket; RETURN = nop("bucket");',
      'count = query_bucket_eventcount; RETURN = count("bucket");',
    ]) expect(queryDiagnostic(source)).toBe('');
  });

  test('keeps highlighted text intact and enforces the UTF-8 byte limit', () => {
    const source = 'RETURN = query_bucket("окно");';
    expect(highlightQuery(source).map((token) => token.text).join('')).toBe(source);
    expect(queryError('я'.repeat(2048))).toBe('');
    expect(queryError('я'.repeat(2049))).not.toBe('');
  });

  test('does not complete inside strings, escaped quotes, or comments', () => {
    const inputs = [
      'RETURN = "query_b";',
      'RETURN = "escaped \\" query_b";',
      'RETURN = "query_b',
      '# query_b',
      'RETURN = []; # query_b\nRETURN = [];',
    ];
    for (const source of inputs) {
      const position = source.indexOf('query_b') + 'query_b'.length;
      expect(queryCompletions(source, position)).toEqual([]);
      expect(completeQuery(source, position, position, 'query_bucket')).toEqual({ query: source, cursor: position });
      expect(highlightQuery(source).map((token) => token.text).join('')).toBe(source);
    }
    const source = '# query_b\nRETURN = query_b';
    expect(queryCompletions(source, source.length)).toContain('query_bucket');
    expect(highlightQuery(source)[0]?.kind).toBe('comment');
  });

  test('replaces an identifier and preserves existing whitespace, arguments, and selection boundaries', () => {
    const source = 'RETURN = query_buck   ("bucket");';
    const position = source.indexOf('query_buck') + 7;
    const completed = completeQuery(source, position, position, 'query_bucket');
    expect(completed.query).toBe('RETURN = query_bucket   ("bucket");');
    expect(completed.cursor).toBe(completed.query.indexOf('(') + 1);
    const selection = 'RETURN = query_b;';
    const start = selection.indexOf('query_b');
    expect(completeQuery(selection, start, start + 7, 'query_bucket').query).toBe('RETURN = query_bucket();');
    const separated = 'alpha beta';
    expect(completeQuery(separated, 5, 6, 'nop').query).toBe('alphanop()beta');
    const protectedSelection = 'RETURN = "query_b";';
    expect(completeQuery(protectedSelection, 9, 18, 'query_bucket').query).toBe(protectedSelection);
  });

  test('rejects malformed or oversized saved queries', () => {
    const valid = { id: 'one', name: 'Query', query: 'RETURN = [];', from: '2025-01-01', to: '2025-01-02' };
    expect(readSavedQueries(JSON.stringify([valid, { ...valid, id: 'two', query: 'я'.repeat(2050) }, {}]))).toEqual([valid]);
    expect(readSavedQueries('invalid')).toEqual([]);
  });

  test('checks real calendar dates, ordering, and unique saved entry IDs', () => {
    const valid = { id: 'one', name: 'Query', query: 'RETURN = [];', from: '2024-02-29', to: '2024-02-29' };
    expect(rangeError(valid.from, valid.to)).toBe('');
    for (const [from, to] of [
      ['', '2024-02-29'], ['2025-02-29', '2025-03-01'],
      ['2024-03-01', '2024-02-29'], ['2024-02-30', '2024-03-01'],
    ]) expect(rangeError(from, to)).not.toBe('');
    expect(readSavedQueries(JSON.stringify([
      valid, { ...valid, name: 'duplicate' }, { ...valid, id: 'two', name: ' ' },
      { ...valid, id: 'three', from: '2025-02-29', to: '2025-03-01' },
      { ...valid, id: 'four', from: '2024-03-01' }, { ...valid, id: 'five', name: 'Other' },
    ]))).toEqual([valid, { ...valid, id: 'five', name: 'Other' }]);
  });

  test('uses the last nanosecond of the inclusive UTC day, excluding the next midnight', () => {
    const period = queryTimeperiod('2025-01-01', '2025-01-01');
    expect(period).toBe('2025-01-01T00:00:00.000Z/2025-01-01T23:59:59.999999999Z');
    const [, end] = period.split('/');
    expect(end).toBe('2025-01-01T23:59:59.999999999Z');
    expect(end! < '2025-01-02T00:00:00.000000000Z').toBe(true);
    expect(queryTimeperiod('2024-02-28', '2024-02-29')).toBe('2024-02-28T00:00:00.000Z/2024-02-29T23:59:59.999999999Z');
    expect(queryTimeperiod('2024-12-31', '2025-01-01')).toBe('2024-12-31T00:00:00.000Z/2025-01-01T23:59:59.999999999Z');
    expect(() => queryTimeperiod('2025-02-29', '2025-03-01')).toThrow();
    expect(() => queryTimeperiod('2025-01-02', '2025-01-01')).toThrow();
  });

  test('retains all JSON values and quotes spreadsheet formula strings', () => {
    const rows = resultRows([[{ app: '=SUM(1,2)', duration: -5 }, { app: 'a,"b"', data: { x: 1 } }]]);
    const columns = resultColumns(rows);
    expect(columns).toEqual(['app', 'duration', 'data']);
    const csv = resultCsv(rows, columns);
    expect(csv).toContain('"\'=SUM(1,2)","-5",""');
    expect(csv).toContain('"a,""b"""');
    expect(csv).toContain('"{""x"":1}"');
  });

  test('only reads own cells and preserves missing versus explicit null values', () => {
    const rows = resultRows([[JSON.parse('{"constructor":7,"toString":"value","__proto__":8,"other":null}'), {}]]);
    expect(resultCell(rows[0]!, 'constructor')).toBe(7);
    expect(resultCell(rows[0]!, '__proto__')).toBe(8);
    expect(resultCell(rows[1]!, 'constructor')).toBeUndefined();
    expect(resultCell(rows[1]!, 'toString')).toBeUndefined();
    expect(resultCell(rows[1]!, '__proto__')).toBeUndefined();
    expect(displayValue(resultCell(rows[0]!, 'other'))).toBe('null');
    expect(displayValue(resultCell(rows[1]!, 'other'))).toBe('');
    expect(resultCsv(rows, resultColumns(rows))).toBe(
      '"constructor","toString","__proto__","other"\r\n"7","value","8","null"\r\n"","","",""',
    );
  });

  test('protects formula-like CSV headers and strings, preserving numeric negatives', () => {
    const columns = ['=header', 'value'];
    const values = ['=1', '+1', '-1', '@name', ' \t=1', '\nplain', '＝1', '＋1', '－1', '＠name'];
    const rows = values.map((value) => ({ '=header': value, value: -1 }));
    const csv = resultCsv(rows, columns);
    expect(csv.startsWith('"\'=header","value"\r\n')).toBe(true);
    for (const value of values) expect(csv).toContain(`"'${value}","-1"`);
  });

  test('charts only finite own numeric cells in the same first-40-row sample', () => {
    const rows = resultRows([[
      { app: 'Editor', '': 3, amount: -2 },
      { name: 'Other', amount: 'not numeric' },
      { amount: Infinity },
      ...Array.from({ length: CHART_ROW_LIMIT - 3 }, () => ({})),
      { late: 5 },
    ]]);
    expect(resultChartColumns(rows)).toEqual(['', 'amount']);
    expect(resultChartValues(rows, '')).toEqual([{ label: 'Editor', value: 3 }]);
    expect(resultChartValues(rows, 'amount')).toEqual([{ label: 'Editor', value: -2 }]);
    expect(resultChartValues(rows, 'late')).toEqual([]);
    expect(resultChartValues(rows, undefined)).toEqual([]);
  });

  test('labels native query_bucket rows with event data before falling back to timestamps', () => {
    const rows = resultRows([[
      { id: 21, data: { app: 'Editor' }, timestamp: 'first', duration: 12 },
      { id: 22, data: { title: 'Page' }, timestamp: 'second', duration: 4 },
      { id: 23, data: {}, timestamp: 'third', duration: 0 },
    ]]);
    expect(resultChartValues(rows, 'duration')).toEqual([
      { label: 'Editor', value: 12 }, { label: 'Page', value: 4 }, { label: 'third', value: 0 },
    ]);
  });
});
