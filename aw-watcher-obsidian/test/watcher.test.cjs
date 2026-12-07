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
    `${source}\nreturn { ActivityWatchPlugin, LocalClient, parseSettings, noteData, changeData, bucketIds, isVaultRelativePath };`);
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
  plugin.startClient = function () {
    this.client?.close();
    const client = { closed: false, async send(kind, event) { events.push({ kind, event }); }, close() { this.closed = true; } };
    clients.push(client);
    this.client = client;
    this.retryAt = 0;
    this.inFlight = false;
    this.changeInFlight = false;
    this.pendingChanges = [];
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
  for (let i = 0; i < 80; i++) h.plugin.recordChange('rename', new TFile(`private-${i}.md`), 'old.md');
  assert.equal(h.plugin.pendingChanges.length, 64);
  assert.equal(h.plugin.droppedChanges, 15);
  release();
  await nextTurn();
  assert.equal(h.events.length, 66);
  for (const { kind, event } of h.events.slice(1)) {
    assert.equal(kind, 'changes');
    assert.equal(event.duration, 0);
    assert.doesNotMatch(JSON.stringify(event), /private|old\.md/);
  }
  h.plugin.onunload();
});

test('HTTP wire uses local bucket create, accepts 304, posts heartbeat and lifecycle without redirects', async t => {
  const { LocalClient, bucketIds, parseSettings } = load();
  const seen = [];
  let redirect = false;
  let conflict = false;
  const metadata = new Map();
  const server = http.createServer((req, res) => {
    let data = '';
    req.on('data', chunk => { data += chunk; });
    req.on('end', () => {
      const body = data ? JSON.parse(data) : undefined;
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
  await assert.rejects(client.send('editor', event), /Bucket metadata conflict/);
  assert.equal(seen.length, 10);
  conflict = false;
  await client.send('editor', event);
  assert.equal(seen.length, 13);
  client.close();
  await assert.rejects(client.send('editor', event), /Stopped/);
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
