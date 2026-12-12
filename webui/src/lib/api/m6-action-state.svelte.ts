import {
  NativeM6Client,
  safeM6Error,
  type ActionOperation,
  type ActionPayloads,
  type M6Action,
} from './native-m6';
import { clearRecovery, finishRecovery, readRecovery, submitNewAction, verifyRecovery, type RecoveryEntry } from './m6-recovery';

/** Не повторяет мутацию с новым ID после неопределённого результата. */
export class M6ActionState<K extends M6Action> {
  profileId = $state<string | null>(null);
  pending = $state.raw<ActionOperation<K> | null>(null);
  recovery = $state.raw<RecoveryEntry | null>(null);
  busy = $state(false);
  failed = $state(false);
  message = $state('');
  private readonly controller = new AbortController();

  constructor(
    private readonly key: K,
    private readonly client = new NativeM6Client(),
  ) {}

  private get recoveryType(): `action:${M6Action}` { return `action:${this.key}`; }

  private completed(stored: boolean): true {
    this.pending = null;
    this.recovery = null;
    this.message = stored ? 'Durable-подтверждение получено.' : 'Запрос принят, событие отфильтровано серверной политикой и не сохранено.';
    return true;
  }

  async check(expectedProfile?: string): Promise<void> {
    if (this.busy || this.pending || this.controller.signal.aborted) return;
    this.busy = true;
    this.profileId = null;
    this.recovery = null;
    this.failed = false;
    this.message = '';
    try {
      const profileId = await this.client.actionProfile(this.key, this.controller.signal, expectedProfile);
      this.recovery = readRecovery(profileId, this.recoveryType);
      this.profileId = profileId;
    } catch (error) {
      if (!this.controller.signal.aborted) {
        this.failed = true;
        this.message = safeM6Error(error).message;
      }
    } finally {
      this.busy = false;
    }
  }

  async run(payload: ActionPayloads[K]): Promise<boolean> {
    if (this.busy || this.pending || this.recovery || !this.profileId || this.controller.signal.aborted)
      return false;
    const operation = { requestId: crypto.randomUUID(), profileId: this.profileId, payload: structuredClone(payload) };
    this.busy = true;
    this.failed = false;
    this.message = '';
    try {
      const result = await submitNewAction(
        operation.profileId, this.recoveryType, operation.requestId, operation.payload,
        () => this.client.action(this.key, operation, this.controller.signal),
      );
      return this.completed(result.stored);
    } catch (error) {
      this.failed = true;
      this.message = safeM6Error(error).message;
      try {
        const entry = readRecovery(operation.profileId, this.recoveryType);
        this.recovery = entry;
        this.pending = entry?.requestId === operation.requestId ? operation : null;
      } catch {
        this.profileId = null;
      }
      return false;
    } finally { this.busy = false; }
  }

  /** Явный повтор после перезагрузки: payload пользователь предоставляет заново. */
  async recover(payload: unknown): Promise<boolean> {
    if (this.busy || this.pending || !this.recovery || this.profileId !== this.recovery.profileId) return false;
    const entry = this.recovery;
    this.busy = true;
    this.failed = false;
    try {
      await verifyRecovery(entry, payload);
      this.pending = { requestId: entry.requestId, profileId: entry.profileId, payload: structuredClone(payload) as ActionPayloads[K] };
    } catch (error) { this.failed = true; this.message = safeM6Error(error).message; return false; }
    finally { this.busy = false; }
    return this.retry();
  }

  async recoverJson(text: string): Promise<boolean> {
    let payload: unknown;
    try { payload = JSON.parse(text); }
    catch { this.failed = true; this.message = 'Некорректный JSON операции.'; return false; }
    return this.recover(payload);
  }

  async retry(): Promise<boolean> {
    const operation = this.pending;
    const entry = this.recovery;
    if (!operation || !entry || this.busy || this.controller.signal.aborted) return false;
    this.busy = true;
    this.failed = false;
    this.message = '';
    try {
      const result = await finishRecovery(entry, operation.payload, () => this.client.action(this.key, operation, this.controller.signal));
      return this.completed(result.stored);
    } catch (error) {
      if (this.controller.signal.aborted) return false;
      const safe = safeM6Error(error);
      this.failed = true;
      this.message = safe.message;
      // Не теряем ID даже при отказе preflight/CAS после неопределённого результата.
      return false;
    } finally {
      this.busy = false;
    }
  }

  async abandon(): Promise<void> {
    if (this.busy) return;
    if (this.recovery && !window.confirm('Операция могла быть зафиксирована. Удалить только локальную запись восстановления и затем проверить данные?')) return;
    this.busy = true;
    try { if (this.recovery) await clearRecovery(this.recovery); }
    catch (error) { this.failed = true; this.message = safeM6Error(error).message; return; }
    finally { this.busy = false; }
    this.pending = null;
    this.recovery = null;
    this.profileId = null;
    this.failed = false;
    this.message = 'Повтор отменён. Обновите данные и проверьте результат перед новой операцией.';
  }

  dispose(): void {
    this.controller.abort();
  }
}
