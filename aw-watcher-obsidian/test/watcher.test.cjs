/* SPDX-License-Identifier: MPL-2.0 */
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const { setImmediate: nextTurn } = require('node:timers/promises');

const source = fs.readFileSync(path.join(__dirname, '../main.js'), 'utf8');
class Plugin {
  constructor(app) { this.app = app; }
  addStatusBarItem() { return { setText: text => { this.statusText = text; } }; }
  addSettingTab() {}
  addCommand() {}
  registerEvent() {}
  registerInterval() {}
}
class TFile { constructor(path, extension = 'md') { this.path = path; this.extension = extension; } }
class TFolder { constructor(path) { this.path = path; } }

function makeWindow() {
  const owner = new EventTarget();
  owner.document = Object.assign(new EventTarget(), {
    defaultView: owner, hidden: false, focused: true,
    hasFocus() { return this.focused; },
  });
  owner.setInterval = () => 1;
  return owner;
}

function load(owner = makeWindow(), DateClass = Date) {
  const mod = { exports: {} };
  const obsidian = { Plugin, TFile, TFolder, PluginSettingTab: class {}, Notice: class {}, MarkdownView: class {} };
  const evaluate = new Function('require', 'module', 'window', 'Date',
    `${source}\nreturn { ActivityWatchPlugin, LocalClient, parseSettings, parseExclusions, noteData, changeData, bucketIds, isVaultRelativePath };`);
  return evaluate(name => name === 'obsidian' ? obsidian : require(name), mod, owner, DateClass);
}

function harness(initial = null) {
  const owner = makeWindow();
  const clock = { now: 1_800_000_000_000 };
  class ClockDate extends Date {
    constructor(...args) { super(...(args.length ? args : [clock.now])); }
    static now() { return clock.now; }
  }
  const { ActivityWatchPlugin } = load(owner, ClockDate);
  const file = new TFile('private/secret.md');
  let view = { file, editor: {}, containerEl: { ownerDocument: owner.document, contains: () => true }, getMode: () => 'source' };
  let saved = initial;
  let member = file;
  const workspaceEvents = new Map();
  const app = {
    loadLocalStorage: () => saved,
    saveLocalStorage: (_key, value) => { saved = value; },
    workspace: {
      onLayoutReady: callback => callback(), getLeavesOfType: () => view ? [{ view }] : [],
      getActiveViewOfType: () => view, on: (name, callback) => workspaceEvents.set(name, callback),
    },
    vault: { getName: () => 'private-vault', getAbstractFileByPath: () => member, on() {} },
  };
  const plugin = new ActivityWatchPlugin(app);
  const events = [];
  const clients = [];
  const startClient = plugin.startClient.bind(plugin);
  plugin.startClient = function () {
    startClient();
    this.client.send = async (kind, event) => { events.push({ kind, event }); };
    clients.push(this.client);
  };
  plugin.onload();
  return { plugin, owner, clock, file, events, clients, workspaceEvents, get saved() { return saved; },
    setView: value => { view = value; }, setMember: value => { member = value; }, getView: () => view };
}

test('settings default to explicit opt-in and invalid input fails closed', () => {
  const { parseSettings } = load();
  const settings = parseSettings({ enabled: 'true', port: -1, idleSeconds: Infinity, detail: 'all', changes: 'true', instance: 'bad' });
  assert.equal(settings.enabled, false);
  assert.equal(settings.port, 5600);
  assert.equal(settings.idleSeconds, 120);
  assert.equal(settings.detail, 'none');
  assert.equal(settings.changes, false);
  assert.equal(parseSettings({ enabled: true, exclusions: null }).enabled, false);
  assert.match(settings.instance, /^[a-f0-9-]{36}$/);
});

test('privacy modes never read note content and default hides vault and file names', () => {
  const { noteData, changeData, parseSettings, bucketIds, isVaultRelativePath } = load();
  const settings = parseSettings(null);
  const hidden = noteData(settings, 'vault-secret', 'folder-secret/name-secret.md', 'preview', 'segment');
  assert.doesNotMatch(JSON.stringify(hidden), /secret/);
  assert.equal(hidden.file, 'Markdown note');
  assert.equal(noteData({ ...settings, detail: 'name' }, 'Vault', 'folder/note.md', 'source', 's').file, 'note.md');
  assert.equal(noteData({ ...settings, detail: 'path' }, 'Vault', 'folder/note.md', 'source', 's').file, 'folder/note.md');
  assert.deepEqual(changeData(settings, 'Vault', new TFile('secret.md'), 'rename', 'old.md'), { eventType: 'rename', objectType: 'file' });
  assert.deepEqual(changeData({ ...settings, detail: 'name' }, 'Vault', new TFolder('folder/new'), 'rename', 'folder/old'),
    { eventType: 'rename', objectType: 'folder', project: 'Vault', file: 'new', oldPath: 'old' });
  assert.notEqual(bucketIds('host', settings.instance).editor, bucketIds('host', settings.instance).changes);
  assert.notEqual(bucketIds('another', settings.instance).editor, bucketIds('host', settings.instance).editor);
  for (const outside of ['/secret.md', 'C:/secret.md', 'C:\\secret.md', '../secret.md', 'folder/../secret.md']) {
    assert.equal(isVaultRelativePath(outside), false);
  }
  assert.equal(isVaultRelativePath('папка/заметка.md'), true);
  assert.equal(changeData({ ...settings, detail: 'path' }, 'Vault', new TFile('note.md'), 'rename', 'C:/secret.md').oldPath, undefined);
});

test('disabled watcher never sends; enabling, focus, idle, resume and pause separate intervals', async () => {
  const h = harness();
  await h.plugin.tick();
  assert.equal(h.events.length, 0);
  h.plugin.setEnabled(true);
  await nextTurn();
  assert.equal(h.saved.enabled, true);
  assert.equal(h.events.length, 1);
  const first = h.events[0].event.data.segment;
  h.clock.now += 5000;
  await h.plugin.tick();
  assert.equal(h.events.length, 2);
  assert.equal(h.events[1].event.data.segment, first);
  h.owner.document.focused = false;
  h.owner.dispatchEvent(new Event('blur'));
  h.clock.now += 1000;
  await h.plugin.tick();
  assert.equal(h.events.length, 2);
  h.owner.document.focused = true;
  h.owner.dispatchEvent(new Event('focus'));
  await nextTurn();
  assert.notEqual(h.events[2].event.data.segment, first);
  h.clock.now += 120_000;
  await h.plugin.tick();
  assert.equal(h.events.length, 3);
  h.plugin.interact();
  await nextTurn();
  assert.notEqual(h.events[3].event.data.segment, h.events[2].event.data.segment);
  h.plugin.setEnabled(false);
  assert.equal(h.saved.enabled, false);
  assert.equal(h.clients.at(-1).closed, true);
  await h.plugin.tick();
  assert.equal(h.events.length, 4);
  h.plugin.onunload();
  assert.equal(h.plugin.windows.size, 0);
});

test('external files, hidden windows and inactive views are excluded; popout lifecycle works', async () => {
  const h = harness({ enabled: true });
  await nextTurn();
  assert.equal(h.events.length, 1);
  h.setMember(null);
  h.clock.now += 5000;
  h.plugin.interact();
  await h.plugin.tick();
  assert.equal(h.events.length, 1);
  h.setMember(h.file);
  h.owner.document.hidden = true;
  h.plugin.interact();
  assert.equal(h.events.length, 1);
  const popout = makeWindow();
  h.workspaceEvents.get('window-open')(null, popout);
  h.setView({ ...h.getView(), containerEl: { ownerDocument: popout.document } });
  popout.dispatchEvent(new Event('focus'));
  await nextTurn();
  assert.equal(h.events.length, 2);
  h.workspaceEvents.get('window-close')(null, popout);
  h.clock.now += 5000;
  await h.plugin.tick();
  assert.equal(h.events.length, 2);
  h.setView(null);
  h.plugin.interact();
  h.plugin.onunload();
});

test('note switch, mode switch and clock gap never merge distinct segments', async () => {
  const h = harness({ enabled: true });
  await nextTurn();
  const file = new TFile('other.md');
  h.setMember(file);
  h.setView({ ...h.getView(), file });
  h.plugin.interact();
  await nextTurn();
  h.setView({ ...h.getView(), getMode: () => 'preview' });
  h.plugin.interact();
  await nextTurn();
  h.clock.now += 15_000;
  await h.plugin.tick();
  assert.equal(new Set(h.events.map(e => e.event.data.segment)).size, 4);
  h.plugin.onunload();
});

test('active leaf registers an already existing popout that initially had no Markdown view', async () => {
  const h = harness({ enabled: true });
  await nextTurn();
  const popout = makeWindow();
  h.owner.document.focused = false;
  const view = { ...h.getView(), containerEl: { ownerDocument: popout.document } };
  h.setView(view);
  h.workspaceEvents.get('active-leaf-change')({ view });
  await nextTurn();
  assert.equal(h.plugin.windows.has(popout), true);
  assert.equal(h.events.length, 2);
  assert.notEqual(h.events[0].event.data.segment, h.events[1].event.data.segment);
  h.clock.now += 5000;
  await h.plugin.tick();
  assert.equal(h.events.length, 3);
  h.plugin.onunload();
});

test('file events require separate consent, are zero-duration, and bounded during bursts', async () => {
  const h = harness({ enabled: true });
  await nextTurn();
  h.plugin.recordChange('create', new TFile('secret.md'));
  assert.equal(h.events.length, 1);
  h.plugin.changeSettings({ changes: true });
  let release;
  h.plugin.client.send = async (kind, event) => {
    h.events.push({ kind, event });
    if (h.events.length === 2) await new Promise(resolve => { release = resolve; });
  };
  for (let i = 0; i < 90; i++) h.plugin.recordChange('rename', new TFile(`private-${i}.md`), 'old.md');
  assert.equal(h.plugin.pendingChanges.length, 64);
  assert.equal(h.plugin.inFlightChangeCount, 16);
  assert.equal(h.plugin.droppedChanges, 10);
  release();
  await nextTurn();
  for (let i = 0; i < 4; i++) await h.plugin.drainChanges();
  assert.equal(h.events.length, 6);
  assert.equal(h.plugin.sentChanges, 80);
  assert.equal(h.plugin.pendingChanges.length, 0);
  for (const { kind, event: batch } of h.events.slice(1)) {
    assert.equal(kind, 'changes');
    assert.equal(batch.length, 16);
    for (const event of batch) {
      assert.equal(event.duration, 0);
      assert.doesNotMatch(JSON.stringify(event), /private|old\.md/);
    }
  }
  h.plugin.onunload();
});

test('exclusions are local, match whole paths, and suppress both sides of rename', async () => {
  const { parseExclusions, parseSettings } = load();
  assert.deepEqual(parseExclusions(['private/', 'private', 'secret.md']), ['private', 'secret.md']);
  for (const bad of [['../outside'], ['/absolute'], ['C:/secret'], ['bad\npath'], [null], Array(129).fill('folder')]) {
    assert.equal(parseExclusions(bad), null);
    assert.equal(parseSettings({ enabled: true, exclusions: bad }).enabled, false);
  }
  const h = harness({ enabled: true, changes: true, detail: 'path', exclusions: ['private'] });
  await nextTurn();
  assert.equal(h.events.length, 0);
  h.plugin.recordChange('create', new TFile('private/secret.md'));
  h.plugin.recordChange('rename', new TFile('public.md'), 'private/secret.md');
  h.plugin.recordChange('rename', new TFile('private/new.md'), 'public.md');
  h.plugin.recordChange('create', new TFile('private-notes/public.md'));
  await h.plugin.drainChanges();
  assert.equal(h.events.length, 1);
  assert.equal(h.events[0].event.length, 1);
  assert.equal(h.events[0].event[0].data.file, 'private-notes/public.md');
  assert.equal(h.events[0].event[0].data.exclusions, undefined);
  h.plugin.changeSettings({ exclusions: ['other'] });
  h.plugin.interact();
  await nextTurn();
  assert.equal(h.events.at(-1).kind, 'editor');
  assert.equal(h.events.at(-1).event.data.file, 'private/secret.md');
  h.plugin.onunload();
});

test('registration failures retain unsent file batches while editor pulses remain independent', async () => {
  const h = harness({ enabled: true, changes: true });
  await nextTurn();
  let attempts = 0;
  h.plugin.client.send = async (kind, event) => {
    if (kind === 'changes' && ++attempts === 1) {
      throw Object.assign(new Error('HTTP 401'), { notSubmitted: true });
    }
    h.events.push({ kind, event });
  };
  h.plugin.recordChange('create', new TFile('first.md'));
  await h.plugin.drainChanges();
  assert.equal(h.plugin.pendingChanges.length, 1);
  assert.equal(h.plugin.delivery.changes.retryAt, h.clock.now + 15000);
  assert.equal(h.plugin.delivery.changes.status, 'authentication required');
  assert.equal(h.plugin.uncertainChanges, 0);
  h.clock.now += 5000;
  await h.plugin.tick();
  await h.plugin.drainChanges();
  assert.equal(h.events.at(-1).kind, 'editor');
  assert.equal(attempts, 1);
  h.plugin.recordChange('delete', new TFile('second.md'));
  h.clock.now += 10000;
  await h.plugin.drainChanges();
  assert.equal(h.events.at(-1).event.length, 2);
  assert.equal(h.plugin.sentChanges, 2);
  assert.equal(h.plugin.delivery.changes.failures, 0);
  h.plugin.onunload();
});

test('ambiguous writes are not replayed; pending records survive and expire', async () => {
  const h = harness({ enabled: true, changes: true });
  await nextTurn();
  let release;
  h.plugin.client.send = async (kind, event) => {
    h.events.push({ kind, event });
    if (kind === 'changes') await new Promise((_resolve, reject) => { release = reject; });
  };
  for (let i = 0; i < 20; i++) h.plugin.recordChange('create', new TFile(`${i}.md`));
  release(new Error('Response interrupted'));
  await nextTurn();
  assert.equal(h.plugin.uncertainChanges, 16);
  assert.equal(h.plugin.pendingChanges.length, 4);
  assert.equal(h.plugin.droppedChanges, 0);
  h.clock.now += 300001;
  await h.plugin.drainChanges();
  assert.equal(h.plugin.pendingChanges.length, 0);
  assert.equal(h.plugin.droppedChanges, 4);
  assert.equal(h.events.filter(item => item.kind === 'changes').length, 1);
  h.plugin.onunload();
});

test('exponential retry is bounded and changing consent cancels queued data', async () => {
  const h = harness({ enabled: true, changes: true });
  await nextTurn();
  h.plugin.client.send = async () => { throw Object.assign(new Error('Timeout'), { notSubmitted: true }); };
  h.plugin.recordChange('create', new TFile('note.md'));
  for (const delay of [15000, 30000, 60000, 120000, 120000]) {
    await h.plugin.drainChanges();
    assert.equal(h.plugin.delivery.changes.retryAt, h.clock.now + delay);
    assert.equal(h.plugin.pendingChanges.length, 1);
    h.clock.now += delay;
    // Keep the synthetic queued event fresh for this retry-boundary test.
    h.plugin.pendingChanges[0].timestamp = new Date(h.clock.now).toISOString();
  }
  const oldClient = h.plugin.client;
  h.plugin.changeSettings({ changes: true });
  assert.equal(h.plugin.client, oldClient);
  h.plugin.changeSettings({ changes: false });
  assert.equal(oldClient.closed, true);
  assert.equal(h.plugin.pendingChanges.length, 0);
  assert.equal(h.plugin.droppedChanges, 1);
  assert.equal(h.plugin.delivery.changes.retryAt, 0);
  h.plugin.onunload();
});

test('cancelling an in-flight batch records uncertainty and ignores late completion', async () => {
  const h = harness({ enabled: true, changes: true });
  await nextTurn();
  let complete;
  h.plugin.client.send = async () => { await new Promise(resolve => { complete = resolve; }); };
  h.plugin.recordChange('create', new TFile('note.md'));
  const pending = h.plugin.drainChanges();
  assert.equal(h.plugin.inFlightChangeCount, 1);
  h.plugin.setEnabled(false);
  assert.equal(h.plugin.uncertainChanges, 1);
  assert.equal(h.plugin.inFlightChangeCount, 0);
  complete();
  await pending;
  assert.equal(h.plugin.sentChanges, 0);
  assert.equal(h.plugin.uncertainChanges, 1);
  h.plugin.onunload();
});

test('wall clock rollback cannot turn a bounded retry delay into a long outage', async () => {
  const h = harness({ enabled: true, changes: true });
  await nextTurn();
  h.plugin.client.send = async () => { throw Object.assign(new Error('Timeout'), { notSubmitted: true }); };
  h.plugin.recordChange('create', new TFile('note.md'));
  await h.plugin.drainChanges();
  h.clock.now -= 3600000;
  h.plugin.recordChange('create', new TFile('new.md'));
  await h.plugin.drainChanges();
  assert.equal(h.plugin.droppedChanges, 1);
  assert.equal(h.plugin.pendingChanges.length, 1);
  assert.equal(h.plugin.delivery.changes.retryAt, h.clock.now + 15000);
  h.plugin.onunload();
});

test('HTTP wire uses local bucket create, accepts 304, posts heartbeat and lifecycle without redirects', async t => {
  const { LocalClient, bucketIds, parseSettings } = load();
  const seen = [];
  let redirect = false;
  let conflict = false;
  const metadata = new Map();
  const sockets = new Set();
  const server = http.createServer((req, res) => {
    sockets.add(req.socket);
    let data = '';
    req.on('data', chunk => { data += chunk; });
    req.on('end', () => {
      const body = data ? JSON.parse(data) : undefined;
      if (req.url === '/api/v1/info') return res.writeHead(404).end();
      if (req.url === '/api/0/info') return res.end(JSON.stringify({ version: 'test', hostname: 'synthetic' }));
      seen.push({ path: req.url, body, method: req.method, auth: req.headers.authorization });
      if (req.method === 'GET') {
        res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({
          ...metadata.get(req.url), id: req.url.split('/').at(-1), ...(conflict ? { client: 'other' } : {}),
        }));
        return;
      }
      if (redirect && req.url.includes('heartbeat')) {
        res.writeHead(307, { Location: 'http://127.0.0.1:1/should-not-follow' }).end();
      } else if (req.url.includes('heartbeat') || req.url.endsWith('/events')) {
        res.writeHead(200).end();
      } else {
        metadata.set(req.url, body);
        res.writeHead(304).end();
      }
    });
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const ids = bucketIds('test-host', parseSettings(null).instance);
  const client = new LocalClient(server.address().port, ids, 'synthetic-key');
  t.after(() => { client.close(); server.close(); });
  const event = { timestamp: '2026-12-01T10:00:00.000Z', duration: 0, data: { file: 'test.md' } };
  await client.send('editor', event);
  await client.send('editor', event);
  await client.send('changes', event);
  assert.equal(sockets.size, 1);
  assert.equal(seen.length, 7);
  assert.equal(seen[0].path, `/api/0/buckets/${ids.editor}`);
  assert.equal(seen[0].body.type, 'app.editor.activity');
  assert.equal(seen[0].body.hostname, '!local');
  assert.equal(seen[1].method, 'GET');
  assert.equal(seen[2].path, `/api/0/buckets/${ids.editor}/heartbeat?pulsetime=7`);
  assert.deepEqual(seen[2].body, event);
  assert.equal(seen[4].body.type, 'obsidian.file.lifecycle');
  assert.deepEqual(seen[6].body, [event]);
  assert.ok(seen.every(req => req.auth === 'Bearer synthetic-key'));
  redirect = true;
  await assert.rejects(client.send('editor', event), /HTTP 307/);
  assert.equal(seen.length, 8);
  redirect = false;
  conflict = true;
  await assert.rejects(client.send('editor', event), error => error.message === 'Bucket metadata conflict' && error.notSubmitted === true);
  assert.equal(seen.length, 10);
  conflict = false;
  await client.send('editor', event);
  assert.equal(seen.length, 13);
  client.close();
  await assert.rejects(client.send('editor', event), /Stopped/);
});

test('read-only connection probe identifies legacy and native Axum without emitting events', async t => {
  const { LocalClient, bucketIds, parseSettings } = load();
  const seen = [];
  let native = false;
  const server = http.createServer((req, res) => {
    seen.push([req.method, req.url]);
    if (!native && req.url === '/api/0/info') return res.end(JSON.stringify({ version: 'test', hostname: 'synthetic' }));
    if (native && req.url === '/api/v1/info') return res.end(JSON.stringify({ api_version: 'v1', mode: 'read_only' }));
    res.writeHead(404).end();
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const client = new LocalClient(server.address().port, bucketIds('host', parseSettings(null).instance));
  t.after(() => { client.close(); server.close(); });
  assert.equal(await client.probe(), 'legacy API reachable');
  native = true;
  assert.equal(await client.probe(), 'Axum v1: writing unsupported');
  assert.ok(seen.every(([method]) => method === 'GET'));
  await assert.rejects(client.send('editor', {}), error => error.message === 'Axum v1: writing unsupported' && error.notSubmitted === true);
  assert.equal(seen.filter(([method]) => method === 'POST').length, 0);
  assert.ok(seen.every(([, url]) => !url.includes('heartbeat')));
});

test('recorded count validates bucket ownership and reads only count metadata', async t => {
  const { LocalClient, bucketIds, parseSettings } = load();
  const ids = bucketIds('host', parseSettings(null).instance);
  const seen = [];
  let conflict = false;
  let count = 3;
  const server = http.createServer((req, res) => {
    seen.push([req.method, req.url]);
    const bucket = `/api/0/buckets/${ids.editor}`;
    if (req.url === '/api/0/info') return res.end(JSON.stringify({ version: 'test', hostname: 'synthetic' }));
    if (req.url === bucket) return res.end(JSON.stringify({ id: ids.editor,
      client: conflict ? 'unrelated' : 'aw-watcher-obsidian', type: 'app.editor.activity' }));
    if (req.url === `${bucket}/events/count`) return res.end(JSON.stringify(count));
    res.writeHead(404).end();
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const client = new LocalClient(server.address().port, ids);
  t.after(() => { client.close(); server.close(); });
  assert.equal(await client.recordedCount('editor'), '3 stored events');
  assert.equal(await client.recordedCount('changes'), 'bucket not found');
  count = -1;
  assert.equal(await client.recordedCount('editor'), 'unexpected count response');
  conflict = true;
  const before = seen.length;
  assert.equal(await client.recordedCount('editor'), 'bucket conflict');
  assert.equal(seen.length, before + 1);
  assert.ok(seen.every(([method, url]) => method === 'GET' && !url.endsWith('/events')));
});

test('session-only API key is never persisted and is cleared on endpoint change', () => {
  const h = harness();
  assert.equal(h.plugin.setToken('invalid\nkey'), false);
  assert.equal(h.plugin.setToken('synthetic-key'), true);
  assert.equal(h.plugin.token, 'synthetic-key');
  assert.doesNotMatch(JSON.stringify(h.saved), /synthetic-key/);
  h.plugin.changeSettings({ port: 5601 });
  assert.equal(h.plugin.token, '');
  h.plugin.onunload();
});

test('native retries preserve heartbeat and batch identity, then clear acknowledged work', async () => {
  const h = harness({ enabled: true, changes: true });
  await nextTurn();
  const calls = [];
  const failed = new Set();
  h.plugin.client.send = async (kind, events, id) => {
    calls.push({ kind, events, id });
    if (!failed.has(kind)) {
      failed.add(kind);
      throw Object.assign(new Error('Timeout'), { retryable: true });
    }
    return { durable: true, stored: kind === 'editor' ? 1 : events.length };
  };
  h.clock.now += 5000;
  h.plugin.interact();
  await nextTurn();
  h.plugin.recordChange('create', new TFile('test.md'));
  await h.plugin.drainChanges();
  assert.ok(h.plugin.retryPulse);
  assert.ok(h.plugin.retryBatch);
  h.clock.now += 15000;
  await h.plugin.tick();
  await h.plugin.drainChanges();
  assert.deepEqual(calls.filter(c => c.kind === 'editor')[0], calls.filter(c => c.kind === 'editor')[1]);
  assert.deepEqual(calls.filter(c => c.kind === 'changes')[0], calls.filter(c => c.kind === 'changes')[1]);
  assert.equal(h.plugin.durablePulses, 1);
  assert.equal(h.plugin.durableChanges, 1);
  assert.equal(h.plugin.retryPulse, null);
  assert.equal(h.plugin.retryBatch, null);
  h.plugin.onunload();
});

test('native protocol refuses an unrelated or non-durable ACK without legacy fallback', async t => {
  const { LocalClient, bucketIds, parseSettings } = load();
  const ids = bucketIds('ack-test', parseSettings(null).instance);
  const client = new LocalClient(5600, ids);
  t.after(() => client.close());
  const calls = [];
  client.request = async (method, endpoint, body, options) => {
    calls.push({ method, endpoint, options });
    if (endpoint === 'info') return { api_version: 'v1', mode: 'durable', durable_writes: true };
    if (!endpoint.endsWith('/heartbeat')) return { api_version: 'v1', mode: 'durable', bucket: { id: ids.editor, ...body } };
    return { api_version: 'v1', mode: 'durable', durable: false, bucket_id: ids.editor,
      receipt: { request_id: body.request_id, accepted: 1, event_ids: ['1'] } };
  };
  await assert.rejects(client.send('editor', {}, 'request'), error => error.message === 'Invalid durable receipt' && error.retryable);
  await assert.rejects(client.send('editor', {}, 'request'), /Invalid durable receipt/);
  assert.ok(calls.every(call => call.options.prefix === '/api/v1'));
  assert.equal(calls.filter(call => call.endpoint === 'info').length, 1);
});

test('real aw-engine: durable ACK, lost response, restart, merge, conflict and readback',
  { skip: !process.env.AW_ENGINE_BIN, timeout: 60000 }, async t => {
    const { spawn } = require('node:child_process');
    const { once } = require('node:events');
    const os = require('node:os');
    const net = require('node:net');
    const { setTimeout: delay } = require('node:timers/promises');
    const { LocalClient, bucketIds, parseSettings } = load();
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'aw-obsidian-e2e-'));
    const profile = path.join(root, 'profile');
    const socket = net.createServer();
    await new Promise(resolve => socket.listen(0, '127.0.0.1', resolve));
    const port = socket.address().port;
    await new Promise(resolve => socket.close(resolve));
    const ids = bucketIds('e2e', parseSettings(null).instance);
    let child;
    let client;
    async function stop() {
      if (child && child.exitCode === null && child.signalCode === null) {
        const exited = once(child, 'exit');
        child.kill('SIGKILL');
        await exited;
      }
      child = null;
    }
    t.after(async () => { client?.close(); await stop(); fs.rmSync(root, { recursive: true, force: true }); });
    const env = Object.fromEntries(['PATH', 'SystemRoot', 'WINDIR', 'LD_LIBRARY_PATH'].filter(key => process.env[key]).map(key => [key, process.env[key]]));
    Object.assign(env, { HOME: root, USERPROFILE: root, XDG_DATA_HOME: root, XDG_CONFIG_HOME: root,
      AW_ENGINE_WRITE_DIR: profile, AW_ENGINE_PORT: String(port), RUST_LOG: 'error' });
    async function request(url, body, headers = {}) {
      const response = await fetch(`http://127.0.0.1:${port}/api/v1/${url}`, {
        method: body === undefined ? 'GET' : 'POST', headers: { 'Content-Type': 'application/json', ...headers },
        body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(5000),
      });
      return { status: response.status, body: await response.json() };
    }
    async function start() {
      child = spawn(path.resolve(process.env.AW_ENGINE_BIN), [], { cwd: root, env, stdio: 'ignore' });
      let spawnError;
      child.on('error', error => { spawnError = error; });
      for (let n = 0; n < 100; n++) {
        if (spawnError) throw spawnError;
        if (child.exitCode !== null) throw new Error(`aw-engine exited ${child.exitCode}`);
        try { const info = await request('info'); if (info.body.durable_writes === true) return; } catch { /* wait for loopback */ }
        await delay(50);
      }
      throw new Error('aw-engine readiness deadline exceeded');
    }
    await start();
    client = new LocalClient(port, ids);
    assert.equal(await client.probe(), 'Axum v1: durable writes reachable');
    const pulse = { timestamp: '2025-01-01T10:00:00.000Z', duration: 0, data: { file: 'Markdown note', segment: 'e2e' } };
    assert.equal((await client.send('editor', pulse, 'pulse-first')).durable, true);
    const next = { ...pulse, timestamp: '2025-01-01T10:00:05.000Z' };
    assert.equal((await client.send('editor', next, 'pulse-next')).stored, 1);
    const editorPath = `buckets/${ids.editor}`;
    const changesPath = `buckets/${ids.changes}`;
    const changes = [0, 1].map(n => ({ ...pulse, data: { eventType: 'create', objectType: 'file', number: n } }));
    const original = client.request.bind(client);
    let lost = false;
    client.request = async (...args) => {
      const response = await original(...args);
      if (!lost && args[0] === 'POST' && args[1].endsWith('/events')) {
        lost = true;
        assert.equal(response.durable, true);
        throw new Error('Simulated loss of committed response');
      }
      return response;
    };
    await assert.rejects(client.send('changes', changes, 'batch-lost'), error => error.retryable === true);
    assert.equal(lost, true);
    await stop();
    await start();
    client.close();
    client = new LocalClient(port, ids);
    const receipt = await request(`${changesPath}/receipts/batch-lost`);
    assert.equal(receipt.status, 200);
    assert.equal(receipt.body.durable, true);
    assert.equal(receipt.body.receipt.event_ids.length, 2);
    const retries = await Promise.all([client.send('changes', changes, 'batch-lost'), client.send('changes', changes, 'batch-lost')]);
    assert.ok(retries.every(ack => ack.durable && ack.stored === 2));
    assert.deepEqual((await request(`${changesPath}/receipts/batch-lost`)).body, receipt.body);
    assert.equal(await client.recordedCount('changes'), '2 stored events');
    assert.equal(await client.recordedCount('editor'), '1 stored events');
    assert.equal((await request(`${editorPath}/events`)).body.events[0].duration, 5);
    assert.ok((await request(`${changesPath}/events`)).body.events.every(event => event.duration === 0));
    const storedId = receipt.body.receipt.event_ids[0];
    assert.equal((await request(`${changesPath}/events/${storedId}`)).body.event.data.eventType, 'create');
    const query = await request('query', { timeperiods: ['2025-01-01T00:00:00Z/2025-01-02T00:00:00Z'],
      query: [`events = query_bucket("${ids.editor}"); RETURN = events;`] });
    assert.equal(query.status, 200);
    assert.equal(query.body.mode, 'durable');
    assert.equal(query.body.results[0].length, 1);
    assert.equal(query.body.results[0][0].duration, 5);
    assert.equal((await request(`${changesPath}/events`, { request_id: 'batch-lost', events: [changes[0]] })).status, 409);
    assert.equal((await request(`${changesPath}/events`, { request_id: 'bad', events: [{ ...changes[0], id: 1 }] })).status, 400);
    assert.equal((await request(`${changesPath}/events`, { request_id: 'blocked', events: changes }, { Origin: 'https://example.invalid' })).status, 403);
    const large = { ...changes[0], data: { text: 'a'.repeat(20000) } };
    assert.equal((await request(`${changesPath}/events`, { request_id: 'large', events: [large] })).status, 200);
    assert.equal((await request(`${changesPath}/events`, { request_id: 'too-large', events: [{ ...large, data: { text: 'a'.repeat(270000) } }] })).status, 413);
    assert.equal(await client.recordedCount('changes'), '3 stored events');
  });
