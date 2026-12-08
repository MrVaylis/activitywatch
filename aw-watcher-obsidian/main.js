/* SPDX-License-Identifier: MPL-2.0 */
const { Plugin, PluginSettingTab, Setting, MarkdownView, TFile, TFolder, Notice } = require('obsidian');
const http = require('node:http');
const { hostname } = require('node:os');
const { randomUUID } = require('node:crypto');

const CLIENT = 'aw-watcher-obsidian';
const EDITOR_TYPE = 'app.editor.activity';
const CHANGE_TYPE = 'obsidian.file.lifecycle';
const API_PREFIX = '/api/0';
const STORAGE_KEY = `${CLIENT}:settings`;
const CHECK_MS = 1000;
const PULSE_MS = 5000;
const PULSE_SECONDS = 7;
const TIMEOUT_MS = 3000;
const RETRY_MS = 15000;
const MAX_RETRY_MS = 120000;
const MAX_PENDING_CHANGES = 64;
const CHANGE_BATCH_SIZE = 16;
const MAX_CHANGE_AGE_MS = 300000;
const MAX_EXCLUSIONS = 128;

function parseExclusions(value) {
  if (!Array.isArray(value) || value.length > MAX_EXCLUSIONS) return null;
  const paths = value.map(path => typeof path === 'string' ? path.trim().replace(/\/+$/u, '') : null);
  if (paths.some(path => !isVaultRelativePath(path))) return null;
  return [...new Set(paths)];
}

function parseSettings(raw) {
  const saved = raw && typeof raw === 'object' ? raw : {};
  const exclusions = parseExclusions(saved.exclusions === undefined ? [] : saved.exclusions);
  return {
    instance: typeof saved.instance === 'string' && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/u.test(saved.instance)
      ? saved.instance : randomUUID(),
    enabled: saved.enabled === true && exclusions !== null,
    port: Number.isInteger(saved.port) && saved.port >= 1 && saved.port <= 65535 ? saved.port : 5600,
    idleSeconds: Number.isInteger(saved.idleSeconds) && saved.idleSeconds >= 15 && saved.idleSeconds <= 900
      ? saved.idleSeconds : 120,
    detail: ['none', 'name', 'path'].includes(saved.detail) ? saved.detail : 'none',
    changes: saved.changes === true,
    exclusions: exclusions ?? [],
  };
}

function bucketIds(host, instance) {
  // Хост сохраняется отдельно в metadata, а идентификатор безопасен для URL.
  const prefix = `${CLIENT}_${Buffer.from(host, 'utf8').toString('base64url')}_${instance}`;
  return { editor: prefix, changes: `${prefix}_lifecycle` };
}

function isVaultRelativePath(path) {
  return typeof path === 'string' && path.length > 0 && path.length <= 4096 && !/^[a-z]:|^\/|\\|[\x00-\x1f]/iu.test(path) &&
    path.split('/').every(part => part && part !== '.' && part !== '..');
}

function isExcluded(settings, path) {
  return settings.exclusions.some(prefix => path === prefix || path.startsWith(`${prefix}/`));
}

function deliveryState() {
  return { retryAt: 0, failedAt: 0, failures: 0, status: '' };
}

function failureStatus(error) {
  if (error.message === 'HTTP 401' || error.message === 'HTTP 403') return 'authentication required';
  if (error.message === 'Bucket metadata conflict') return 'bucket conflict';
  if (error.message === 'Axum v1: writing unsupported') return error.message;
  return 'server unavailable';
}

function noteData(settings, vaultName, path, mode, segment) {
  const detail = settings.detail;
  const name = path.split('/').at(-1);
  return {
    editor: 'Obsidian', language: 'Markdown',
    project: detail === 'none' ? 'Obsidian' : vaultName,
    file: detail === 'none' ? 'Markdown note' : detail === 'name' ? name : path,
    app: 'Obsidian', title: detail === 'none' ? 'Markdown note' : detail === 'name' ? name : path,
    mode, segment,
  };
}

function changeData(settings, vaultName, file, kind, oldPath) {
  const visiblePath = path => settings.detail === 'name' ? path.split('/').at(-1) : path;
  const data = { eventType: kind, objectType: file instanceof TFolder ? 'folder' : 'file' };
  if (settings.detail !== 'none') {
    data.project = vaultName;
    data.file = visiblePath(file.path);
    if (kind === 'rename' && isVaultRelativePath(oldPath)) data.oldPath = visiblePath(oldPath);
  }
  return data;
}

class LocalClient {
  constructor(port, ids, token = '') {
    this.port = port;
    this.ids = ids;
    this.token = token;
    this.requests = new Set();
    this.ready = new Set();
    this.agent = new http.Agent({ keepAlive: true, maxSockets: 3, maxFreeSockets: 1 });
    this.closed = false;
  }

  request(method, path, value, { allowExisting = false, readJson = false, prefix = API_PREFIX } = {}) {
    if (this.closed) return Promise.reject(new Error('Stopped'));
    const body = value === undefined ? undefined : JSON.stringify(value);
    const headers = body === undefined ? {} : {
      'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body),
    };
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    return new Promise((resolve, reject) => {
      // Прямой loopback HTTP без proxy, DNS и переходов по redirect.
      const request = http.request({
        hostname: '127.0.0.1', port: this.port, path: `${prefix}/${path}`,
        method, agent: this.agent, headers,
      }, response => {
        // Тело ответа не нужно; ограничиваем объём и время запроса.
        let received = 0;
        const chunks = [];
        response.on('data', chunk => {
          received += chunk.length;
          if (received > 1024 * 1024) request.destroy(new Error('Response too large'));
          else if (readJson) chunks.push(chunk);
        });
        response.on('error', reject);
        response.on('end', () => {
          const status = response.statusCode || 0;
          if (!((status >= 200 && status < 300) || (allowExisting && status === 304))) {
            reject(new Error(`HTTP ${status}`));
          } else if (readJson) {
            try { resolve(JSON.parse(Buffer.concat(chunks).toString('utf8'))); }
            catch { reject(new Error('Invalid JSON response')); }
          } else resolve(status);
        });
        response.on('aborted', () => reject(new Error('Response interrupted')));
      });
      this.requests.add(request);
      const timeout = setTimeout(() => request.destroy(new Error('Timeout')), TIMEOUT_MS);
      request.on('error', reject);
      request.on('close', () => {
        clearTimeout(timeout);
        this.requests.delete(request);
      });
      request.end(body);
    });
  }

  async send(kind, event) {
    const id = this.ids[kind];
    const path = `buckets/${encodeURIComponent(id)}`;
    const type = kind === 'editor' ? EDITOR_TYPE : CHANGE_TYPE;
    try {
      if (!this.ready.has(kind)) {
        const status = await this.request('POST', path, { client: CLIENT, type, hostname: '!local', data: {} },
          { allowExisting: true });
        if (status === 304) await this.verifyBucket(kind);
        this.ready.add(kind);
      }
    } catch (error) {
      if ((error.message === 'HTTP 404' || error.message === 'HTTP 405') &&
          await this.probe() === 'Axum v1: writing unsupported') {
        error = new Error('Axum v1: writing unsupported');
      }
      // Регистрация бакета завершилась до отправки событий: их можно сохранить в очереди.
      error.notSubmitted = true;
      throw error;
    }
    try {
      if (kind === 'editor') await this.request('POST', `${path}/heartbeat?pulsetime=${PULSE_SECONDS}`, event);
      else await this.request('POST', `${path}/events`, Array.isArray(event) ? event : [event]);
    } catch (error) {
      // После удаления бакета или перезапуска сервера повторно регистрируем его.
      // Не переигрываем запрос с неизвестным результатом записи.
      this.ready.delete(kind);
      throw error;
    }
  }

  async verifyBucket(kind) {
    const id = this.ids[kind];
    const path = `buckets/${encodeURIComponent(id)}`;
    const type = kind === 'editor' ? EDITOR_TYPE : CHANGE_TYPE;
    const existing = await this.request('GET', path, undefined, { readJson: true });
    if (!existing || existing.id !== id || existing.type !== type || existing.client !== CLIENT) {
      throw new Error('Bucket metadata conflict');
    }
    return path;
  }

  async recordedCount(kind) {
    try {
      const path = await this.verifyBucket(kind);
      const count = await this.request('GET', `${path}/events/count`, undefined, { readJson: true });
      return Number.isSafeInteger(count) && count >= 0 ? `${count} stored events` : 'unexpected count response';
    } catch (error) {
      return error.message === 'HTTP 404' ? 'bucket not found' : failureStatus(error);
    }
  }

  async probe() {
    try {
      const info = await this.request('GET', 'info', undefined, { readJson: true });
      if (typeof info?.version === 'string' && typeof info.hostname === 'string') return 'legacy API reachable';
      return 'unexpected API response';
    } catch (error) {
      if (error.message !== 'HTTP 404' && error.message !== 'HTTP 405') return failureStatus(error);
      try {
        const info = await this.request('GET', 'info', undefined, { prefix: '/api/v1', readJson: true });
        if (info?.api_version === 'v1' && ['synthetic', 'read_only'].includes(info.mode)) {
          return 'Axum v1: writing unsupported';
        }
      } catch (error) { return failureStatus(error); }
      return 'unsupported API';
    }
  }

  close() {
    this.closed = true;
    this.token = '';
    for (const request of this.requests) request.destroy(new Error('Stopped'));
    this.requests.clear();
    this.agent.destroy();
  }
}

class ActivityWatchPlugin extends Plugin {
  onload() {
    this.stopped = false;
    // Встроенное vault-specific localStorage Obsidian не синхронизирует согласие через data.json.
    this.settings = parseSettings(this.app.loadLocalStorage(STORAGE_KEY));
    this.app.saveLocalStorage(STORAGE_KEY, this.settings);
    this.host = hostname();
    this.token = '';
    this.ids = bucketIds(this.host, this.settings.instance);
    this.enabled = this.settings.enabled;
    this.lastInteraction = null;
    this.segment = null;
    this.lastPulse = null;
    this.delivery = { editor: deliveryState(), changes: deliveryState() };
    this.inFlight = false;
    this.changeInFlight = false;
    this.pendingChanges = [];
    this.droppedChanges = 0;
    this.uncertainChanges = 0;
    this.inFlightChangeCount = 0;
    this.sentChanges = 0;
    this.sentPulses = 0;
    this.probeClient = null;
    this.windows = new Map();
    this.status = this.addStatusBarItem();
    this.updateStatus('');
    this.addSettingTab(new WatcherSettings(this.app, this));
    this.addCommand({ id: 'toggle-tracking', name: 'Toggle local ActivityWatch tracking',
      callback: () => { this.setEnabled(!this.enabled); } });
    this.addCommand({ id: 'show-status', name: 'Show ActivityWatch status',
      callback: () => new Notice(this.diagnostics()) });
    this.addCommand({ id: 'test-connection', name: 'Test local ActivityWatch connection',
      callback: () => { void this.testConnection(); } });
    this.addCommand({ id: 'check-recorded-events', name: 'Check recorded ActivityWatch events',
      callback: () => { void this.testConnection(true); } });
    if (this.enabled) this.startClient();
    this.app.workspace.onLayoutReady(() => {
      if (this.stopped) return;
      this.watchWindow(window);
      for (const leaf of this.app.workspace.getLeavesOfType('markdown')) {
        const owner = leaf.view.containerEl.ownerDocument.defaultView;
        if (owner) this.watchWindow(owner);
      }
      this.registerEvent(this.app.workspace.on('window-open', (_workspaceWindow, owner) => this.watchWindow(owner)));
      this.registerEvent(this.app.workspace.on('window-close', (_workspaceWindow, owner) => this.unwatchWindow(owner)));
      this.registerEvent(this.app.workspace.on('file-open', () => this.interact()));
      this.registerEvent(this.app.workspace.on('active-leaf-change', leaf => {
        const owner = leaf?.view?.containerEl?.ownerDocument.defaultView;
        if (owner) this.watchWindow(owner);
        this.interact();
      }));
      this.registerEvent(this.app.workspace.on('editor-change', (editor, info) => {
        if (!this.enabled) return;
        const view = this.app.workspace.getActiveViewOfType(MarkdownView);
        if (view && info.file === view.file && editor === view.editor) this.interact();
      }));
      this.registerEvent(this.app.vault.on('create', file => this.recordChange('create', file)));
      this.registerEvent(this.app.vault.on('delete', file => this.recordChange('delete', file)));
      this.registerEvent(this.app.vault.on('rename', (file, oldPath) => this.recordChange('rename', file, oldPath)));
      this.registerInterval(window.setInterval(() => {
        if (!this.enabled) return;
        void this.tick();
        void this.drainChanges();
      }, CHECK_MS));
      if (this.enabled) this.interact();
    });
  }

  onunload() {
    this.stopped = true;
    this.client?.close();
    this.probeClient?.close();
    this.probeClient = null;
    this.client = null;
    this.token = '';
    this.pendingChanges = [];
    for (const owner of this.windows?.keys() || []) this.unwatchWindow(owner);
    this.clearSegment();
  }

  watchWindow(owner) {
    if (this.stopped || this.windows.has(owner)) return;
    const doc = owner.document;
    const onInteraction = event => {
      if (!this.enabled || !event.isTrusted || !doc.hasFocus()) return;
      const view = this.app.workspace.getActiveViewOfType(MarkdownView);
      if (view?.containerEl.ownerDocument === doc && view.containerEl.contains(event.target)) this.interact();
    };
    const onBlur = () => {
      const view = this.app.workspace.getActiveViewOfType(MarkdownView);
      if (view?.containerEl.ownerDocument === doc || !this.currentNote()) this.clearSegment();
    };
    const onVisibility = () => this.reconcileFocus();
    const onFocus = () => this.interact();
    doc.addEventListener('pointerdown', onInteraction, true);
    doc.addEventListener('wheel', onInteraction, { capture: true, passive: true });
    doc.addEventListener('visibilitychange', onVisibility);
    owner.addEventListener('blur', onBlur);
    owner.addEventListener('focus', onFocus);
    this.windows.set(owner, () => {
      doc.removeEventListener('pointerdown', onInteraction, true);
      doc.removeEventListener('wheel', onInteraction, true);
      doc.removeEventListener('visibilitychange', onVisibility);
      owner.removeEventListener('blur', onBlur);
      owner.removeEventListener('focus', onFocus);
    });
  }

  unwatchWindow(owner) {
    this.windows.get(owner)?.();
    this.windows.delete(owner);
    this.reconcileFocus();
  }

  hasFocusedWindow() {
    for (const owner of this.windows.keys()) {
      if (!owner.document.hidden && owner.document.hasFocus()) return true;
    }
    return false;
  }

  updateStatus(message = this.activityStatus || 'ready') {
    this.activityStatus = message;
    const text = `ActivityWatch: ${!this.enabled ? 'off' : message || 'ready'}` +
      (this.enabled && this.delivery.changes.status ? ` | files: ${this.delivery.changes.status}` : '') +
      (this.enabled && this.pendingChanges.length ? ` (${this.pendingChanges.length} queued)` : '') +
      (this.droppedChanges ? ` (${this.droppedChanges} file events skipped)` : '') +
      (this.uncertainChanges ? ` (${this.uncertainChanges} unconfirmed)` : '');
    if (this.status && this.statusText !== text) {
      this.status.setText(text);
      this.statusText = text;
    }
  }

  diagnostics() {
    return `${this.statusText}\nSession: ${this.sentPulses} heartbeats, ${this.sentChanges} file events acknowledged; ` +
      `${this.pendingChanges.length} queued, ${this.inFlightChangeCount} in flight, ` +
      `${this.droppedChanges} skipped, ${this.uncertainChanges} unconfirmed.`;
  }

  async testConnection(readback = false) {
    if (this.stopped || this.probeClient) return;
    const client = new LocalClient(this.settings.port, this.ids, this.token);
    this.probeClient = client;
    try {
      let result = await client.probe();
      if (readback && result === 'legacy API reachable' && this.probeClient === client) {
        const [editor, changes] = await Promise.all([client.recordedCount('editor'), client.recordedCount('changes')]);
        result += `\nEditor: ${editor}\nFiles: ${changes}`;
      }
      if (this.probeClient === client && !this.stopped) new Notice(`ActivityWatch: ${result}`);
    } finally {
      client.close();
      if (this.probeClient === client) this.probeClient = null;
    }
  }

  failDelivery(kind, error) {
    const state = this.delivery[kind];
    state.failures++;
    state.failedAt = Date.now();
    state.retryAt = state.failedAt + Math.min(MAX_RETRY_MS, RETRY_MS * 2 ** Math.min(state.failures - 1, 3));
    state.status = failureStatus(error);
  }

  retryReady(kind, now) {
    const state = this.delivery[kind];
    if (state.failures && now < state.failedAt) {
      // Откат настенных часов не должен продлевать backoff на часы или дни.
      state.retryAt = now + (state.retryAt - state.failedAt);
      state.failedAt = now;
    }
    return now >= state.retryAt;
  }

  resetQueue() {
    this.droppedChanges += this.pendingChanges.length;
    // Отмена уже начатой записи не доказывает, что сервер её не применил.
    this.uncertainChanges += this.inFlightChangeCount;
    this.inFlightChangeCount = 0;
    this.pendingChanges = [];
  }

  startClient() {
    this.client?.close();
    this.client = new LocalClient(this.settings.port, this.ids, this.token);
    this.delivery = { editor: deliveryState(), changes: deliveryState() };
    this.inFlight = false;
    this.changeInFlight = false;
    this.resetQueue();
  }

  setEnabled(enabled) {
    if (this.stopped || this.enabled === enabled) return;
    const updated = { ...this.settings, enabled };
    // Ошибка хранения не должна оставлять скрыто включённый сбор.
    try { this.app.saveLocalStorage(STORAGE_KEY, updated); }
    catch {
      new Notice('ActivityWatch: could not save local settings. If pausing, disable the plugin before restarting.');
      if (enabled) return;
      try { this.app.saveLocalStorage(STORAGE_KEY, null); } catch { /* Сбор останавливается в текущем сеансе. */ }
    }
    this.settings = updated;
    this.enabled = enabled;
    this.clearSegment();
    this.client?.close();
    this.probeClient?.close();
    this.probeClient = null;
    this.client = null;
    this.resetQueue();
    if (enabled) {
      this.startClient();
      this.interact();
    }
    this.updateStatus('');
  }

  changeSettings(patch) {
    if (this.stopped) return;
    if ('exclusions' in patch && !parseExclusions(patch.exclusions)) return;
    const updated = parseSettings({ ...this.settings, ...patch });
    if (JSON.stringify(updated) === JSON.stringify(this.settings)) return;
    try { this.app.saveLocalStorage(STORAGE_KEY, updated); }
    catch { new Notice('ActivityWatch: could not save local settings'); return; }
    if (updated.port !== this.settings.port) this.token = '';
    this.probeClient?.close();
    this.probeClient = null;
    this.settings = updated;
    this.clearSegment();
    // Изменение приватности или порта отменяет старые запросы и интервалы.
    if (this.enabled) this.startClient();
    this.updateStatus('');
  }

  setToken(value) {
    if (this.stopped || (value && !/^[\x21-\x7e]{1,4096}$/u.test(value))) return false;
    if (this.token === value) return true;
    this.token = value;
    this.probeClient?.close();
    this.probeClient = null;
    this.clearSegment();
    if (this.enabled) this.startClient();
    this.updateStatus('');
    return true;
  }

  clearSegment() {
    this.segment = null;
    this.lastPulse = null;
    this.lastInteraction = null;
  }

  currentNote() {
    if (!this.enabled || this.stopped) return null;
    const view = this.app.workspace.getActiveViewOfType(MarkdownView);
    const file = view?.file;
    if (!file || file.extension !== 'md' || !isVaultRelativePath(file.path) || isExcluded(this.settings, file.path)) return null;
    // Внешние файлы (Obsidian 1.14+) и неактивные окна не входят в область сбора.
    if (this.app.vault.getAbstractFileByPath(file.path) !== file) return null;
    const doc = view.containerEl.ownerDocument;
    if (!this.windows.has(doc.defaultView) || doc.hidden || !doc.hasFocus()) return null;
    return { file, mode: view.getMode(), owner: doc.defaultView };
  }

  reconcileFocus() {
    if (!this.currentNote()) this.clearSegment();
  }

  interact() {
    const note = this.currentNote();
    if (!note) {
      this.clearSegment();
      this.updateStatus('idle');
      return;
    }
    const now = Date.now();
    if (this.lastInteraction === null || now < this.lastInteraction ||
        now - this.lastInteraction >= this.settings.idleSeconds * 1000 ||
        this.segment?.path !== note.file.path || this.segment?.mode !== note.mode || this.segment?.owner !== note.owner) {
      this.segment = null;
      this.lastPulse = null;
    }
    this.lastInteraction = now;
    if (!this.inFlight && this.retryReady('editor', now) &&
        (this.lastPulse === null || now - this.lastPulse >= PULSE_MS)) void this.tick(note);
  }

  async tick(note) {
    const now = Date.now();
    const ready = this.retryReady('editor', now);
    if (this.lastInteraction === null || now < this.lastInteraction ||
        now - this.lastInteraction >= this.settings.idleSeconds * 1000) {
      this.clearSegment();
      this.updateStatus(ready ? 'idle' : this.delivery.editor.status);
      return;
    }
    note ??= this.currentNote();
    if (!note) {
      this.clearSegment();
      this.updateStatus(ready ? 'idle' : this.delivery.editor.status);
      return;
    }
    if (!this.client || this.inFlight || !ready) return;
    if (!this.segment || this.segment.path !== note.file.path || this.segment.mode !== note.mode || this.segment.owner !== note.owner ||
        (this.lastPulse !== null && (now < this.lastPulse || now - this.lastPulse > PULSE_SECONDS * 1000))) {
      this.segment = { path: note.file.path, mode: note.mode, owner: note.owner, id: randomUUID() };
      this.lastPulse = null;
    }
    if (this.lastPulse !== null && now - this.lastPulse < PULSE_MS) return;
    const client = this.client;
    this.lastPulse = now;
    this.inFlight = true;
    const event = { timestamp: new Date(now).toISOString(), duration: 0,
      data: noteData(this.settings, this.app.vault.getName(), note.file.path, note.mode, this.segment.id) };
    try {
      await client.send('editor', event);
      if (client === this.client) {
        this.sentPulses++;
        this.delivery.editor = deliveryState();
        this.updateStatus(this.segment?.id === event.data.segment ? 'tracking' : 'ready');
      }
    } catch (error) {
      if (client === this.client) {
        this.segment = null;
        this.lastPulse = null;
        this.failDelivery('editor', error);
        this.updateStatus(this.delivery.editor.status);
      }
    } finally {
      if (client === this.client) this.inFlight = false;
    }
  }

  recordChange(kind, file, oldPath) {
    if (!this.enabled || !this.settings.changes || this.stopped || !this.client ||
        !this.hasFocusedWindow()) return;
    if ((!(file instanceof TFolder) && !(file instanceof TFile)) || !isVaultRelativePath(file.path)) return;
    if (isExcluded(this.settings, file.path) || (kind === 'rename' && isVaultRelativePath(oldPath) &&
        isExcluded(this.settings, oldPath))) return;
    const now = Date.now();
    this.expireChanges(now);
    if (this.pendingChanges.length >= MAX_PENDING_CHANGES) {
      this.droppedChanges++;
      this.updateStatus();
      return;
    }
    this.pendingChanges.push({ timestamp: new Date(now).toISOString(), duration: 0,
      data: changeData(this.settings, this.app.vault.getName(), file, kind, oldPath) });
    this.updateStatus();
    if (this.pendingChanges.length >= CHANGE_BATCH_SIZE) void this.drainChanges();
  }

  expireChanges(now) {
    if (!this.pendingChanges.length) return;
    if (Date.parse(this.pendingChanges.at(-1).timestamp) > now) {
      // При откате часов старые timestamp не смешиваются с новой последовательностью.
      this.droppedChanges += this.pendingChanges.length;
      this.pendingChanges = [];
      return;
    }
    let expired = 0;
    while (expired < this.pendingChanges.length &&
        now - Date.parse(this.pendingChanges[expired].timestamp) > MAX_CHANGE_AGE_MS) expired++;
    if (expired) {
      this.pendingChanges.splice(0, expired);
      this.droppedChanges += expired;
    }
  }

  async drainChanges() {
    if (this.changeInFlight || !this.client || !this.pendingChanges.length) return;
    const now = Date.now();
    this.expireChanges(now);
    if (!this.pendingChanges.length || !this.retryReady('changes', now)) {
      this.updateStatus();
      return;
    }
    const client = this.client;
    this.changeInFlight = true;
    const batch = this.pendingChanges.splice(0, CHANGE_BATCH_SIZE);
    this.inFlightChangeCount = batch.length;
    try {
      await client.send('changes', batch);
      if (client === this.client) {
        this.sentChanges += batch.length;
        this.delivery.changes = deliveryState();
      }
    } catch (error) {
      if (client === this.client) {
        if (error.notSubmitted === true) {
          this.pendingChanges.unshift(...batch);
          this.droppedChanges += Math.max(0, this.pendingChanges.length - MAX_PENDING_CHANGES);
          this.pendingChanges.length = Math.min(this.pendingChanges.length, MAX_PENDING_CHANGES);
        } else {
          // Не повторяем batch с неизвестным результатом; остальные записи ещё не отправлялись.
          this.uncertainChanges += batch.length;
        }
        this.failDelivery('changes', error);
      }
    } finally {
      if (client === this.client) {
        this.changeInFlight = false;
        this.inFlightChangeCount = 0;
        this.updateStatus();
      }
    }
  }
}

class WatcherSettings extends PluginSettingTab {
  constructor(app, plugin) {
    super(app, plugin);
    this.plugin = plugin;
  }

  hide() { this.tokenDraft = ''; }

  display() {
    const { containerEl, plugin } = this;
    containerEl.empty();
    this.portDraft = String(plugin.settings.port);
    this.tokenDraft = '';
    new Setting(containerEl).setName('Local tracking')
      .setDesc('Send time spent in focused Markdown notes to ActivityWatch on this computer. Off until explicitly enabled.')
      .addToggle(toggle => toggle.setValue(plugin.enabled).onChange(value => plugin.setEnabled(value)));
    new Setting(containerEl).setName('ActivityWatch port')
      .setDesc('HTTP loopback only (127.0.0.1). Default: 5600.')
      .addText(text => text.setValue(String(plugin.settings.port)).onChange(value => { this.portDraft = value; }))
      .addButton(button => button.setButtonText('Apply').onClick(() => {
        const value = this.portDraft ?? String(plugin.settings.port);
        if (!/^\d{1,5}$/u.test(value) || Number(value) < 1 || Number(value) > 65535) {
          new Notice('ActivityWatch: enter a valid port (1–65535)');
          return;
        }
        plugin.changeSettings({ port: Number(value) });
        this.display();
      }))
      .addButton(button => button.setButtonText('Test connection').onClick(() => { void plugin.testConnection(); }))
      .addButton(button => button.setButtonText('Check events').onClick(() => { void plugin.testConnection(true); }));
    new Setting(containerEl).setName('API key (optional)')
      .setDesc('If the local server requires Bearer authentication, enter its key for this session. The key is never saved.')
      .addText(text => {
        text.inputEl.type = 'password';
        text.setPlaceholder(plugin.token ? 'Key set for this session' : 'API key')
          .onChange(value => { this.tokenDraft = value; });
      })
      .addButton(button => button.setButtonText('Apply').onClick(() => {
        if (!plugin.setToken(this.tokenDraft)) new Notice('ActivityWatch: invalid API key');
        this.display();
      }))
      .addButton(button => button.setButtonText('Clear').onClick(() => {
        plugin.setToken('');
        this.display();
      }));
    new Setting(containerEl).setName('Idle timeout (seconds)')
      .setDesc('Stop sending heartbeats after inactivity in the note, between 15 and 900 seconds.')
      .addSlider(slider => slider.setLimits(15, 900, 15).setValue(plugin.settings.idleSeconds)
        .setDynamicTooltip().onChange(value => plugin.changeSettings({ idleSeconds: value })));
    new Setting(containerEl).setName('Note metadata')
      .setDesc('By default no vault or note names are sent. Optional modes include the vault name and note name or vault-relative path. Note contents are never read.')
      .addDropdown(dropdown => dropdown.addOption('none', 'No names').addOption('name', 'Names only')
        .addOption('path', 'Relative paths').setValue(plugin.settings.detail)
        .onChange(value => plugin.changeSettings({ detail: value })));
    let exclusions = plugin.settings.exclusions.join('\n');
    new Setting(containerEl).setName('Excluded notes and folders')
      .setDesc('One vault-relative path per line, case-sensitive. A folder excludes all descendants. Stored locally; never sent to ActivityWatch.')
      .addTextArea(text => text.setValue(exclusions).onChange(value => { exclusions = value; }))
      .addButton(button => button.setButtonText('Apply').onClick(() => {
        const paths = parseExclusions(exclusions.split('\n').map(line => line.trim()).filter(Boolean));
        if (!paths) { new Notice('ActivityWatch: enter up to 128 valid vault-relative paths'); return; }
        plugin.changeSettings({ exclusions: paths });
        this.display();
      }));
    new Setting(containerEl).setName('File lifecycle events')
      .setDesc('Optional zero-duration create, delete and rename events while the vault window is focused. Changes from sync or other plugins may appear here. Off by default.')
      .addToggle(toggle => toggle.setValue(plugin.settings.changes)
        .onChange(value => plugin.changeSettings({ changes: value })));
  }
}

module.exports = ActivityWatchPlugin;
