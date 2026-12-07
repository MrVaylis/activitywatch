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
const MAX_PENDING_CHANGES = 64;

function parseSettings(raw) {
  const saved = raw && typeof raw === 'object' ? raw : {};
  return {
    instance: typeof saved.instance === 'string' && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/u.test(saved.instance)
      ? saved.instance : randomUUID(),
    enabled: saved.enabled === true,
    port: Number.isInteger(saved.port) && saved.port >= 1 && saved.port <= 65535 ? saved.port : 5600,
    idleSeconds: Number.isInteger(saved.idleSeconds) && saved.idleSeconds >= 15 && saved.idleSeconds <= 900
      ? saved.idleSeconds : 120,
    detail: ['none', 'name', 'path'].includes(saved.detail) ? saved.detail : 'none',
    changes: saved.changes === true,
  };
}

function bucketIds(host, instance) {
  // Хост сохраняется отдельно в metadata, а идентификатор безопасен для URL.
  const prefix = `${CLIENT}_${Buffer.from(host, 'utf8').toString('base64url')}_${instance}`;
  return { editor: prefix, changes: `${prefix}_lifecycle` };
}

function isVaultRelativePath(path) {
  return typeof path === 'string' && path.length > 0 && !/^[a-z]:|^\/|\\/iu.test(path) &&
    path.split('/').every(part => part && part !== '.' && part !== '..');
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
    this.closed = false;
  }

  request(method, path, value, { allowExisting = false, readJson = false } = {}) {
    if (this.closed) return Promise.reject(new Error('Stopped'));
    const body = value === undefined ? undefined : JSON.stringify(value);
    const headers = body === undefined ? {} : {
      'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body),
    };
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    return new Promise((resolve, reject) => {
      // Прямой loopback HTTP без proxy, DNS и переходов по redirect.
      const request = http.request({
        hostname: '127.0.0.1', port: this.port, path: `${API_PREFIX}/${path}`,
        method, agent: false, headers,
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
            catch { reject(new Error('Invalid bucket metadata')); }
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
    if (!this.ready.has(kind)) {
      const status = await this.request('POST', path, { client: CLIENT, type, hostname: '!local', data: {} },
        { allowExisting: true });
      if (status === 304) {
        const existing = await this.request('GET', path, undefined, { readJson: true });
        if (!existing || existing.id !== id || existing.type !== type || existing.client !== CLIENT) {
          throw new Error('Bucket metadata conflict');
        }
      }
      this.ready.add(kind);
    }
    try {
      if (kind === 'editor') await this.request('POST', `${path}/heartbeat?pulsetime=${PULSE_SECONDS}`, event);
      else await this.request('POST', `${path}/events`, [event]);
    } catch (error) {
      // После удаления бакета или перезапуска сервера повторно регистрируем его.
      // Не переигрываем запрос с неизвестным результатом записи.
      this.ready.delete(kind);
      throw error;
    }
  }

  close() {
    this.closed = true;
    this.token = '';
    for (const request of this.requests) request.destroy(new Error('Stopped'));
    this.requests.clear();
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
    this.retryAt = 0;
    this.retryStatus = '';
    this.inFlight = false;
    this.changeInFlight = false;
    this.pendingChanges = [];
    this.droppedChanges = 0;
    this.windows = new Map();
    this.status = this.addStatusBarItem();
    this.updateStatus('');
    this.addSettingTab(new WatcherSettings(this.app, this));
    this.addCommand({ id: 'toggle-tracking', name: 'Toggle local ActivityWatch tracking',
      callback: () => { this.setEnabled(!this.enabled); } });
    this.addCommand({ id: 'show-status', name: 'Show ActivityWatch status',
      callback: () => new Notice(this.status.textContent || 'ActivityWatch') });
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
      this.registerEvent(this.app.workspace.on('active-leaf-change', () => this.interact()));
      this.registerEvent(this.app.workspace.on('editor-change', (editor, info) => {
        const view = this.app.workspace.getActiveViewOfType(MarkdownView);
        if (view && info.file === view.file && editor === view.editor) this.interact();
      }));
      this.registerEvent(this.app.vault.on('create', file => this.recordChange('create', file)));
      this.registerEvent(this.app.vault.on('delete', file => this.recordChange('delete', file)));
      this.registerEvent(this.app.vault.on('rename', (file, oldPath) => this.recordChange('rename', file, oldPath)));
      this.registerInterval(window.setInterval(() => { void this.tick(); }, CHECK_MS));
      if (this.enabled) this.interact();
    });
  }

  onunload() {
    this.stopped = true;
    this.client?.close();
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
      const view = this.app.workspace.getActiveViewOfType(MarkdownView);
      if (event.isTrusted && doc.hasFocus() && view?.containerEl.contains(event.target)) this.interact();
    };
    const onBlur = () => this.clearSegment();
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
    return [...this.windows.keys()].some(owner => !owner.document.hidden && owner.document.hasFocus());
  }

  updateStatus(message) {
    const text = `ActivityWatch: ${!this.enabled ? 'off' : message || 'ready'}` +
      (this.droppedChanges ? ` (${this.droppedChanges} file events skipped)` : '');
    if (this.status && this.statusText !== text) {
      this.status.setText(text);
      this.statusText = text;
    }
  }

  startClient() {
    this.client?.close();
    this.client = new LocalClient(this.settings.port, this.ids, this.token);
    this.retryAt = 0;
    this.retryStatus = '';
    this.inFlight = false;
    this.changeInFlight = false;
    this.pendingChanges = [];
  }

  setEnabled(enabled) {
    if (this.stopped) return;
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
    this.client = null;
    this.pendingChanges = [];
    if (enabled) {
      this.startClient();
      this.interact();
    }
    this.updateStatus('');
  }

  changeSettings(patch) {
    if (this.stopped) return;
    const updated = parseSettings({ ...this.settings, ...patch });
    try { this.app.saveLocalStorage(STORAGE_KEY, updated); }
    catch { new Notice('ActivityWatch: could not save local settings'); return; }
    if (updated.port !== this.settings.port) this.token = '';
    this.settings = updated;
    this.clearSegment();
    // Изменение приватности или порта отменяет старые запросы и интервалы.
    if (this.enabled) this.startClient();
    this.updateStatus('');
  }

  setToken(value) {
    if (this.stopped || (value && !/^[\x21-\x7e]{1,4096}$/u.test(value))) return false;
    this.token = value;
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
    if (!file || file.extension !== 'md' || !isVaultRelativePath(file.path)) return null;
    // Внешние файлы (Obsidian 1.14+) и неактивные окна не входят в область сбора.
    if (this.app.vault.getAbstractFileByPath(file.path) !== file) return null;
    const doc = view.containerEl.ownerDocument;
    if (!this.windows.has(doc.defaultView) || doc.hidden || !doc.hasFocus()) return null;
    return { file, mode: view.getMode() };
  }

  reconcileFocus() {
    if (!this.currentNote()) this.clearSegment();
  }

  interact() {
    const note = this.currentNote();
    if (!note) {
      this.clearSegment();
      return;
    }
    const now = Date.now();
    if (this.lastInteraction === null || now < this.lastInteraction ||
        now - this.lastInteraction >= this.settings.idleSeconds * 1000 ||
        this.segment?.path !== note.file.path || this.segment?.mode !== note.mode) {
      this.segment = null;
      this.lastPulse = null;
    }
    this.lastInteraction = now;
    void this.tick();
  }

  async tick() {
    const note = this.currentNote();
    const now = Date.now();
    if (!note || this.lastInteraction === null || now < this.lastInteraction ||
        now - this.lastInteraction >= this.settings.idleSeconds * 1000) {
      this.clearSegment();
      this.updateStatus(this.retryAt > now ? this.retryStatus || 'server unavailable' : 'idle');
      return;
    }
    if (!this.client || this.inFlight || now < this.retryAt) return;
    if (!this.segment || this.segment.path !== note.file.path || this.segment.mode !== note.mode ||
        (this.lastPulse !== null && (now < this.lastPulse || now - this.lastPulse > PULSE_SECONDS * 1000))) {
      this.segment = { path: note.file.path, mode: note.mode, id: randomUUID() };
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
      if (client === this.client) this.updateStatus('tracking');
    } catch (error) {
      if (client === this.client) {
        this.segment = null;
        this.lastPulse = null;
        this.retryAt = Date.now() + RETRY_MS;
        this.retryStatus = error.message === 'HTTP 401' ? 'authentication required' :
          error.message === 'Bucket metadata conflict' ? 'bucket conflict' : 'server unavailable';
        this.updateStatus(this.retryStatus);
      }
    } finally {
      if (client === this.client) this.inFlight = false;
    }
  }

  recordChange(kind, file, oldPath) {
    if (!this.enabled || !this.settings.changes || this.stopped || !this.client ||
        !this.hasFocusedWindow()) return;
    if ((!(file instanceof TFolder) && !(file instanceof TFile)) || !isVaultRelativePath(file.path)) return;
    if (Date.now() < this.retryAt || this.pendingChanges.length >= MAX_PENDING_CHANGES) {
      this.droppedChanges++;
      this.updateStatus('file event skipped');
      return;
    }
    this.pendingChanges.push({ timestamp: new Date().toISOString(), duration: 0,
      data: changeData(this.settings, this.app.vault.getName(), file, kind, oldPath) });
    void this.drainChanges();
  }

  async drainChanges() {
    if (this.changeInFlight || !this.client || !this.pendingChanges.length) return;
    const client = this.client;
    this.changeInFlight = true;
    try {
      while (client === this.client && this.pendingChanges.length) {
        await client.send('changes', this.pendingChanges.shift());
      }
    } catch (error) {
      if (client === this.client) {
        this.droppedChanges += 1 + this.pendingChanges.length;
        this.pendingChanges = [];
        this.retryAt = Date.now() + RETRY_MS;
        this.retryStatus = error.message === 'HTTP 401' ? 'authentication required' :
          error.message === 'Bucket metadata conflict' ? 'bucket conflict' : 'server unavailable';
        this.updateStatus(this.retryStatus);
      }
    } finally {
      if (client === this.client) this.changeInFlight = false;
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
      }));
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
    new Setting(containerEl).setName('File lifecycle events')
      .setDesc('Optional zero-duration create, delete and rename events while the vault window is focused. Changes from sync or other plugins may appear here. Off by default.')
      .addToggle(toggle => toggle.setValue(plugin.settings.changes)
        .onChange(value => plugin.changeSettings({ changes: value })));
  }
}

module.exports = ActivityWatchPlugin;
