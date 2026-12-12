import { expect, test } from 'bun:test';
import { HttpApiTransport } from '../src/lib/api/http-transport';
import { NativeReadClient } from '../src/lib/api/native-data';
import { inspectArchive } from '../src/lib/api/native-archive';

const profile = 'a'.repeat(32);
const version = '1.2.3';
const csvHeader = 'id,timestamp,duration\r\n';
const signal = new AbortController().signal;
const csvHeaders = {
  'content-type': 'text/csv; charset=utf-8',
  'content-disposition': 'attachment; filename="aw-bucket-export.csv"',
  'x-aw-product-version': version,
};
function client(fetcher: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>) {
  return new NativeReadClient(new HttpApiTransport('/api', undefined, fetcher as typeof fetch, profile, version),
    { mode: 'durable', profileId: profile });
}

test('C067 — CSV всего источника сохраняет неизвестные поля, UTF-8, кавычки и переносы', async () => {
  const csv = 'id,timestamp,duration,extra\r\n1,2026-01-01T00:00:00Z,0.000000001,"Тест, ""世界""\r\nокно"\r\n';
  const reader = client(async (input, init) => {
    expect(String(input)).toBe('/api/v1/version-bound/buckets/%D1%8F%20%23%25/export/csv');
    expect(new Headers(init?.headers).get('x-aw-profile-id')).toBe(profile);
    expect(new Headers(init?.headers).get('x-aw-product-version')).toBe(version);
    return new Response(csv, { headers: csvHeaders });
  });
  expect(await reader.exportCsv(signal, 'я #%')).toBe(csv);
});

test('C067 — пустой, неполный, ошибочный или чужой ответ не даёт файл', async () => {
  const csv = csvHeader + '1,t,0\r\n';
  for (const response of [
    new Response(csvHeader, { headers: csvHeaders }),
    new Response(csv, { headers: csvHeaders, status: 206 }),
    new Response(csv, { headers: { ...csvHeaders, 'content-type': 'application/json' } }),
    new Response(csv, { headers: { ...csvHeaders, 'x-aw-product-version': '2' } }),
    new Response(csv, { headers: csvHeaders, status: 422 }),
    new Response(csv, { headers: csvHeaders, status: 403 }),
    new Response(csv.slice(0, -2), { headers: csvHeaders }),
  ]) await expect(client(async () => response).exportCsv(signal, 'id')).rejects.toThrow();
  const cancel = new AbortController();
  await expect(client(async () => {
    cancel.abort();
    return new Response(csv, { headers: csvHeaders });
  }).exportCsv(cancel.signal, 'id')).rejects.toThrow();
});

test('C065/C066/C068 — автоматический переход на архив и проверка квитанции', async () => {
  const data = '{"buckets":{"a":{"events":[]}}}';
  const sha = async (value: string) => Array.from(new Uint8Array(
    await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value))),
    n => n.toString(16).padStart(2, '0')).join('');
  const manifest = JSON.stringify({ format: 'awarchive-1', parts: [
    { bytes: data.length, sha256: await sha(data), events: 0 },
  ] });
  const session = { id: 'b'.repeat(32), manifest, research: false };
  const headers = { 'x-aw-product-version': version };
  let commits = 0;
  let tamper = false;
  const reader = client(async (input, init) => {
    const path = String(input).replace('/api/v1/version-bound/', '');
    expect(new Headers(init?.headers).get('x-aw-profile-id')).toBe(profile);
    if (path === 'export') return Response.json({ error: { code: 'export_limit_exceeded' } }, { status: 422, headers });
    if (path === 'archives/export' || path === 'archives/import') return Response.json(session, { headers });
    if (path.includes('/receipts/')) return new Response(null, { status: 404, headers });
    if (path.endsWith('/commit')) {
      commits++;
      return Response.json({ durable: true, receipt: commits === 1 ? 'wrong' : await sha(manifest) }, { headers });
    }
    if (init?.method === 'DELETE') return new Response(null, { status: 204, headers });
    expect(path).toBe('archives/' + session.id + '/parts/0');
    if (init?.method === 'PUT') {
      expect(init.body).toBe(data);
      return new Response(null, { status: 204, headers });
    }
    return new Response(tamper ? data.replace('a', 'z') : data, { headers: {
      ...headers, 'content-type': 'application/json', 'content-disposition': 'attachment; filename="aw-part.json"',
    } });
  });
  const noop = () => {};
  const output = await reader.exportFile(signal, false, noop);
  expect(output).toBeInstanceOf(Blob);
  const archive = await inspectArchive(new File([output], 'test.awarchive'));
  await expect(reader.importArchive(signal, false, noop, archive, noop)).rejects.toThrow('не подтверждена');
  await reader.importArchive(signal, false, noop, archive, noop);
  const corrupted = await inspectArchive(new File([manifest, '\n', data.replace('a', 'z')], 'bad.awarchive'));
  await expect(reader.importArchive(signal, false, noop, corrupted, noop)).rejects.toThrow('Повреждена часть');
  expect(commits).toBe(2);
  tamper = true;
  await expect(reader.exportFile(signal, false, noop)).rejects.toThrow('Повреждена часть');
  await expect(reader.exportFile(signal, true, noop)).rejects.toThrow('режим архива');
});
