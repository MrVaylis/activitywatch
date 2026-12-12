import { validNativeProfile } from './native-data';
import { M6Error, type M6Action, type M6ActionResult, type M6Resource, type NativeM6Client, type ResourceOperation } from './native-m6';

export type RecoveryType = `action:${M6Action}` | `setting:${M6Resource}`;
export interface RecoveryEntry {
  requestId: string;
  profileId: string;
  type: RecoveryType;
  digest: string;
}

const prefix = 'aw.m6.pending.v1:';
function key(profileId: string, type: RecoveryType): string {
  if (!validNativeProfile(profileId)) throw new M6Error('conflict', 'Не подтверждён профиль операции.');
  return `${prefix}${profileId}:${type}`;
}
function unavailable(): M6Error {
  return new M6Error('unavailable', 'Локальный журнал восстановления недоступен. Запись остановлена.');
}

// Каноническая форма только для digest; сырые события и настройки не сохраняются.
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map((item) => canonical(item ?? null)).join(',')}]`;
  if (value !== null && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().filter((field) => record[field] !== undefined).map((field) => `${JSON.stringify(field)}:${canonical(record[field])}`).join(',')}}`;
  }
  return JSON.stringify(value) ?? 'null';
}

async function digest(entry: Omit<RecoveryEntry, 'digest'>, payload: unknown): Promise<string> {
  if (!globalThis.crypto?.subtle) throw unavailable();
  const bytes = new TextEncoder().encode(canonical({ ...entry, payload }));
  const hash = await crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

export function readRecovery(profileId: string, type: RecoveryType): RecoveryEntry | null {
  try {
    const raw = localStorage.getItem(key(profileId, type));
    if (raw === null) return null;
    const entry = JSON.parse(raw) as Partial<RecoveryEntry>;
    if (!entry || Object.keys(entry).length !== 4 || entry.profileId !== profileId || entry.type !== type ||
      typeof entry.requestId !== 'string' || !/^[a-f0-9-]{36}$/.test(entry.requestId) || typeof entry.digest !== 'string' || !/^[a-f0-9]{64}$/.test(entry.digest)) throw unavailable();
    return entry as RecoveryEntry;
  } catch { throw unavailable(); }
}

async function exclusive<T>(profileId: string, type: RecoveryType, action: () => T | Promise<T>): Promise<T> {
  // Два окна не должны резервировать разные ID для одного незавершённого ресурса.
  if (!navigator.locks) throw unavailable();
  return navigator.locks.request(key(profileId, type), { mode: 'exclusive' }, action);
}

async function withReservation<T>(
  profileId: string,
  type: RecoveryType,
  requestId: string,
  payload: unknown,
  execute: (entry: RecoveryEntry) => Promise<T>,
): Promise<T> {
  const base = { profileId, type, requestId };
  const entry = { ...base, digest: await digest(base, payload) };
  return exclusive(profileId, type, () => {
    if (readRecovery(profileId, type)) throw new M6Error('conflict', 'Есть неподтверждённая операция. Сначала восстановите её.');
    try { localStorage.setItem(key(profileId, type), JSON.stringify(entry)); }
    catch { throw unavailable(); }
    return execute(entry);
  });
}

export function reserveRecovery(profileId: string, type: RecoveryType, requestId: string, payload: unknown): Promise<RecoveryEntry> {
  return withReservation(profileId, type, requestId, payload, async (entry) => entry);
}

function requireCurrent(entry: RecoveryEntry): void {
  const current = readRecovery(entry.profileId, entry.type);
  if (!current || current.requestId !== entry.requestId || current.digest !== entry.digest)
    throw new M6Error('conflict', 'Запись восстановления изменилась. Перечитайте профиль.');
}

function removeCurrent(entry: RecoveryEntry): void {
  requireCurrent(entry);
  try { localStorage.removeItem(key(entry.profileId, entry.type)); }
  catch { throw unavailable(); }
}

// Резервирование и первая попытка проходят под одной блокировкой. После
// таймаута даже ответ 400 на повтор не исключает успеха исходной записи.
export function submitNewAction(
  profileId: string,
  type: `action:${M6Action}`,
  requestId: string,
  payload: unknown,
  execute: () => Promise<M6ActionResult>,
): Promise<M6ActionResult> {
  return withReservation(profileId, type, requestId, payload, async (entry) => {
    await verifyRecovery(entry, payload);
    let result: M6ActionResult;
    try { result = await execute(); }
    catch (error) {
      if (error instanceof M6Error && error.code === 'rejected' && error.status === 400)
        removeCurrent(entry);
      throw error;
    }
    removeCurrent(entry);
    return result;
  });
}

type PreferencesWrite = ResourceOperation<'preferences'>;

function preferencesPayload(operation: PreferencesWrite) {
  return { expected_revision: operation.snapshot.revision, value: operation.value };
}

export async function submitPreferences(
  operation: PreferencesWrite,
  client: NativeM6Client,
  signal: AbortSignal,
): Promise<void> {
  const { snapshot, requestId } = operation;
  const payload = preferencesPayload(operation);
  return withReservation(snapshot.profileId, 'setting:preferences', requestId, payload, async (entry) => {
    await verifyRecovery(entry, payload);
    if (signal.aborted) {
      removeCurrent(entry);
      signal.throwIfAborted();
    }
    try {
      await client.write('preferences', operation, signal);
    } catch (error) {
      // После отправки POST клиент помечает потерю ответа как unconfirmed.
      // При отмене запроса также нельзя исключить фиксацию.
      if (error instanceof M6Error && error.code === 'unconfirmed') {
        await client.preferencesReceipt(entry.profileId, requestId, signal);
      } else {
        if (error instanceof M6Error && !signal.aborted) removeCurrent(entry);
        throw error;
      }
    }
    removeCurrent(entry);
  });
}

// После reload исходных слов в журнале нет. Повтор POST возможен только
// по явному действию в исходной вкладке и после сверки всей операции.
export async function recoverPreferences(
  profileId: string,
  client: NativeM6Client,
  signal: AbortSignal,
  retry?: PreferencesWrite,
): Promise<string | undefined> {
  return exclusive(profileId, 'setting:preferences', async () => {
    const entry = readRecovery(profileId, 'setting:preferences');
    if (!entry) return;
    try {
      await client.preferencesReceipt(profileId, entry.requestId, signal);
    } catch (error) {
      if (!(error instanceof M6Error && error.status === 404 && retry &&
        retry.requestId === entry.requestId && retry.snapshot.profileId === profileId)) throw error;
      await verifyRecovery(entry, preferencesPayload(retry));
      await client.write('preferences', retry, signal);
    }
    removeCurrent(entry);
    return entry.requestId;
  });
}

export async function confirmStopwatch(
  entry: RecoveryEntry,
  client: NativeM6Client,
  signal: AbortSignal,
  bucket?: string,
): Promise<M6ActionResult> {
  if (entry.type !== 'action:stopwatch')
    throw new M6Error('rejected', 'Требуется запись секундомера.');
  return exclusive(entry.profileId, entry.type, async () => {
    requireCurrent(entry);
    const result = await client.stopwatchReceipt(entry.profileId, entry.requestId, signal, bucket);
    removeCurrent(entry);
    return result;
  });
}

export async function verifyRecovery(entry: RecoveryEntry, payload: unknown): Promise<void> {
  requireCurrent(entry);
  const { digest: expected, ...identity } = entry;
  if (await digest(identity, payload) !== expected)
    throw new M6Error('rejected', 'Исходные данные не совпадают с digest операции. Запрос не отправлен.');
}

export async function clearRecovery(entry: RecoveryEntry): Promise<void> {
  await exclusive(entry.profileId, entry.type, () => removeCurrent(entry));
}

/** Не позволяет другому окну отменить запись восстановления между сверкой и запросом. */
export async function finishRecovery<T>(entry: RecoveryEntry, payload: unknown, execute: () => Promise<T>): Promise<T> {
  return exclusive(entry.profileId, entry.type, async () => {
    await verifyRecovery(entry, payload);
    const result = await execute();
    removeCurrent(entry);
    return result;
  });
}
