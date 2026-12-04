import assert from 'node:assert/strict';

const server = Bun.spawn([process.execPath, './build-bun'], {
  env: { ...process.env, HOST: '127.0.0.1', PORT: '0' },
  stdout: 'pipe',
  stderr: 'inherit',
});

async function waitForOrigin(): Promise<string> {
  const reader = server.stdout.getReader();
  const decoder = new TextDecoder();
  let output = '';
  let timer: ReturnType<typeof setTimeout> | undefined;

  try {
    return await Promise.race([
      (async () => {
        while (true) {
          const { value, done } = await reader.read();
          if (done) throw new Error('Bun server exited before listening');
          output += decoder.decode(value, { stream: true });
          const origin = output.match(/Listening on (http:\/\/127\.0\.0\.1:\d+)/)?.[1];
          if (origin) return origin;
        }
      })(),
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error('Bun server startup timed out')), 10_000);
      }),
    ]);
  } finally {
    clearTimeout(timer);
    await reader.cancel();
    reader.releaseLock();
  }
}

try {
  const origin = await waitForOrigin();
  const request = (path: string, init?: RequestInit) =>
    fetch(`${origin}${path}`, { redirect: 'manual', signal: AbortSignal.timeout(5_000), ...init });

  const routes = [
    '/',
    '/home',
    '/activity/fixture-host/day/2024-11-04/view/summary',
    '/buckets',
    '/buckets/fixture-window',
    '/timeline',
    '/trends',
    '/trends/fixture-host',
    '/report',
    '/query',
    '/alerts',
    '/timespiral',
    '/settings',
    '/settings/general',
    '/settings/appearance',
    '/settings/categorization',
    '/settings/privacy',
    '/settings/developer',
    '/settings/notifications',
    '/settings/category-builder',
    '/category-builder',
    '/stopwatch',
    '/work-report',
    '/billing',
    '/analysis/activity',
    '/search',
    '/graph',
    '/dev',
  ];

  for (const route of routes) {
    const response = await request(route);
    assert.equal(response.status, 200, route);
    assert.match(response.headers.get('content-type') ?? '', /text\/html/, route);
    const html = await response.text();
    assert.match(html, /<html lang="ru">/, route);
    assert.doesNotMatch(html, /%sveltekit\./, route);
  }

  const icon = await request('/favicon.svg');
  assert.equal(icon.status, 200);
  assert.match(icon.headers.get('content-type') ?? '', /image\/svg\+xml/);
  assert.match(await icon.text(), /<svg/);
  const etag = icon.headers.get('etag');
  assert.ok(etag);
  const cachedIcon = await request('/favicon.svg', { headers: { 'If-None-Match': etag } });
  assert.equal(cachedIcon.status, 304);
  assert.equal(await cachedIcon.text(), '');
  const head = await request('/favicon.svg', { method: 'HEAD' });
  assert.equal(head.status, 200);
  assert.equal(await head.text(), '');

  const version = await request('/_app/version.json');
  assert.equal(version.status, 200);
  assert.equal(typeof (await version.json()).version, 'string');

  for (const path of [
    '/api/0/missing',
    '/missing.svg',
    '/_app/immutable/absent.js',
    '/not-a-route',
  ]) {
    const response = await request(path);
    assert.equal(response.status, 404, path);
    assert.doesNotMatch(response.headers.get('content-type') ?? '', /text\/html/, path);
    await response.arrayBuffer();
  }

  const post = await request('/home', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  });
  assert.equal(post.status, 405);
  await post.arrayBuffer();

  for (const path of ['build/index.html', 'build/200.html']) {
    const html = await Bun.file(path).text();
    assert.match(html, /<html lang="ru">/, path);
    assert.doesNotMatch(html, /%sveltekit\./, path);
  }
  assert.match(await Bun.file('build/favicon.svg').text(), /<svg/);
  assert.equal(typeof (await Bun.file('build/_app/version.json').json()).version, 'string');
  console.log(
    `Production smoke passed: ${routes.length} UI routes, assets, HTTP errors and embedded output`,
  );
} finally {
  server.kill();
  const stop = setTimeout(() => server.kill('SIGKILL'), 5_000);
  try {
    await server.exited;
  } finally {
    clearTimeout(stop);
  }
}
