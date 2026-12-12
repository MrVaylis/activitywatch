import { ApiError, RequestSupersededError } from './errors';
import { HttpApiTransport } from './http-transport';
import { errorCode, transferError } from './native-archive';
import { requireNativeEnvelope, validNativeId, validNativeDuration } from './native-data';
import { validProfileId } from './native-appearance';
import { presetCategoryConfig, researchEdition } from '../activity/research';
import type { ActivityEvent, ApiRequest, ApiTransport } from './types';
import {
  isCategories,
  isEvent,
  isGoals,
  isPreferences,
  isPrivacy,
  isRecord,
  isViews,
  type AlertGoal,
  type CategoryConfig,
  type ImportData,
  type PrivacyRule,
  type ProfilePreferences,
  type SavedView,
} from '../activity/m6-model';

export interface M6Resources {
  categories: CategoryConfig;
  views: SavedView[];
  alerts: AlertGoal[];
  privacy: PrivacyRule[];
  preferences: ProfilePreferences;
}
export type M6Resource = keyof M6Resources;
export type M6Action = 'stopwatch' | 'import' | 'event-edit';
type Capability = M6Resource | M6Action;
export type M6ErrorCode =
  | 'unsupported'
  | 'read-only'
  | 'conflict'
  | 'invalid-response'
  | 'rejected'
  | 'unavailable'
  | 'unconfirmed';
export class M6Error extends Error {
  constructor(
    public readonly code: M6ErrorCode,
    message: string,
    public readonly status?: number,
  ) {
    super(message);
    this.name = 'M6Error';
  }
}

const validators: { [K in M6Resource]: (value: unknown) => value is M6Resources[K] } = {
  categories: isCategories,
  views: isViews,
  alerts: isGoals,
  privacy: isPrivacy,
  preferences: isPreferences,
};
export function validResource<K extends M6Resource>(
  key: K,
  value: unknown,
): value is M6Resources[K] {
  return validators[key](value);
}

export function safeM6Error(error: unknown): M6Error {
  if (error instanceof M6Error) return error;
  if (error instanceof ApiError) {
    if (['filtered_event_limit', 'archive_metadata_limit', 'privacy_rejected'].includes(errorCode(error)))
      return new M6Error('rejected', transferError(error), error.status);
    if ([404, 405, 501].includes(error.status))
      return new M6Error(
        'unsupported',
        'Эта возможность пока не поддерживается API v1.',
        error.status,
      );
    if (error.status === 409 || error.status === 412)
      return new M6Error(
        'conflict',
        'Профиль или ревизия изменились. Перечитайте данные.',
        error.status,
      );
    if (error.status === 502)
      return new M6Error('invalid-response', 'Несовместимый ответ API v1.', error.status);
    if (error.status >= 400 && error.status < 500 && ![408, 429].includes(error.status))
      return new M6Error('rejected', 'API отклонил запрос.', error.status);
  }
  return new M6Error('unavailable', 'Локальный API недоступен. Повторите запрос.');
}

interface M6Session {
  profileId: string;
  capabilities: Set<string>;
}
export interface M6Snapshot<K extends M6Resource> {
  profileId: string;
  revision: string;
  value: M6Resources[K];
}
export interface ResourceOperation<K extends M6Resource> {
  requestId: string;
  snapshot: M6Snapshot<K>;
  value: M6Resources[K];
}
type EventRef = { bucket_id: string; event_id: string | number; expected_event: ActivityEvent };
export type StopwatchAction =
  | { operation: 'start'; label: string; tags: string[]; timestamp: string }
  | (EventRef &
      (
        | { operation: 'stop'; duration: number; duration_ns: string }
        | { operation: 'delete' }
        | { operation: 'edit'; label: string; tags: string[] }
      ));
export interface ActionPayloads {
  stopwatch: StopwatchAction;
  import: ImportData;
  'event-edit': EventRef & { event: Pick<ActivityEvent, 'timestamp' | 'duration' | 'duration_ns' | 'data'> };
}
export interface ActionOperation<K extends M6Action> {
  requestId: string;
  profileId: string;
  payload: ActionPayloads[K];
}
export type M6ActionResult = { stored: boolean };

const prefix = '/v1/profile-bound/m6';
const bound = '/v1/profile-bound';
const stopwatchBucket = 'aw-stopwatch';

// В первой версии Engine список M6 описывает только настройки. Действия
// выполняются общими маршрутами durable v1. При явном списке действий
// разрешаем исключительно объявленные сервером возможности.
function settingsOnlyV1(capabilities: Set<string>): boolean {
  return ['categories', 'views', 'alerts', 'preferences'].every((key) => capabilities.has(key)) &&
    [...capabilities].every((key) => Object.hasOwn(validators, key));
}
function badResponse(): M6Error {
  return new M6Error('invalid-response', 'Несовместимый ответ API v1 M6.');
}
function checkAbort(signal: AbortSignal) {
  if (signal.aborted) throw new RequestSupersededError();
}

/** Настройки требуют явного объявления capability, действия поддерживают также исходный durable v1.
 * Все ресурсы привязаны к durable profile; POST использует идемпотентный request_id.
 * Backend должен проверять expected_revision / expected_event и возвращать durable receipt.
 */
export class NativeM6Client {
  constructor(private readonly transport: ApiTransport = new HttpApiTransport()) {}

  private async request(
    path: string,
    signal: AbortSignal,
    profileId?: string,
    body?: unknown,
    method: ApiRequest['method'] = body === undefined ? 'GET' : 'POST',
  ) {
    checkAbort(signal);
    try {
      const response = await this.transport.request<unknown>({
        method,
        path,
        signal,
        profileId,
        body,
      });
      checkAbort(signal);
      const result = requireNativeEnvelope(
        response,
        profileId === undefined ? undefined : 'durable',
      );
      if (
        profileId !== undefined &&
        (path.startsWith(prefix + '/') || result.profile_id !== undefined) &&
        result.profile_id !== profileId
      )
        throw badResponse();
      return result;
    } catch (error) {
      checkAbort(signal);
      throw safeM6Error(error);
    }
  }

  private async durableProfile(signal: AbortSignal, expectedProfile?: string): Promise<string> {
    const info = await this.request('/v1/info', signal);
    if (info.mode !== 'durable' || info.durable_writes !== true)
      throw new M6Error(
        'read-only',
        'Выбранный профиль не допускает эту запись или чтение настроек.',
      );
    if (!validProfileId(info.profile_id)) throw badResponse();
    if (expectedProfile !== undefined && info.profile_id !== expectedProfile)
      throw new M6Error('conflict', 'Профиль изменился. Операция остановлена.');
    return info.profile_id;
  }

  async confirmedProfile(signal: AbortSignal): Promise<string> {
    return this.durableProfile(signal);
  }

  private async session(
    capability: Capability,
    signal: AbortSignal,
    expectedProfile?: string,
  ): Promise<M6Session> {
    const profileId = await this.durableProfile(signal, expectedProfile);
    const result = await this.request(`${prefix}/capabilities`, signal, profileId);
    if (
      result.contract_version !== 1 ||
      !Array.isArray(result.capabilities) ||
      !result.capabilities.every((key) => typeof key === 'string')
    )
      throw badResponse();
    const capabilities = new Set<string>(result.capabilities);
    if (researchEdition && capability === 'stopwatch')
      throw new M6Error('unsupported', 'В Research Edition секундомер недоступен.');
    const nativeAction = capability === 'stopwatch' || capability === 'import' || capability === 'event-edit';
    if (!capabilities.has(capability) && !(nativeAction && settingsOnlyV1(capabilities)))
      throw new M6Error('unsupported', 'Эта возможность пока не поддерживается API v1.');
    if (capability === 'privacy') {
      const scope = result.privacy_scope;
      // Не включаем редактор записи, если backend не подтвердил границы серверной фильтрации.
      if (
        !isRecord(scope) ||
        scope.stage !== 'server_after_receive_before_storage' ||
        scope.retroactive !== false ||
        scope.replaces_consent !== false ||
        scope.replaces_agent_policy !== false
      )
        throw new M6Error('invalid-response', 'API v1 не подтвердил границы серверной фильтрации приватности.');
    }
    return { profileId, capabilities };
  }

  async actionProfile(capability: M6Action, signal: AbortSignal, expectedProfile?: string): Promise<string> {
    return (await this.session(capability, signal, expectedProfile)).profileId;
  }

  async stopwatchReceipt(profileId: string, requestId: string, signal: AbortSignal, bucket = stopwatchBucket): Promise<M6ActionResult> {
    if (!bucket || /[/\\]/.test(bucket) || bucket === '.' || bucket === '..')
      throw new M6Error('rejected', 'Некорректный ID источника секундомера.');
    await this.durableProfile(signal, profileId);
    const path = `${bound}/buckets/${encodeURIComponent(bucket)}`;
    if (bucket !== stopwatchBucket) {
      const current = await this.request(path, signal, profileId);
      if (!isRecord(current.bucket) || current.bucket.id !== bucket || current.bucket.type !== 'general.stopwatch')
        throw new M6Error('conflict', 'Источник не соответствует выбранному секундомеру.');
    }
    const result = await this.request(
      `${path}/receipts/${encodeURIComponent(requestId)}`,
      signal,
      profileId,
    );
    return { stored: this.verifyEventReceipt(result, requestId, bucket, undefined, true) };
  }

  async read<K extends M6Resource>(
    key: K,
    signal: AbortSignal,
    expectedProfile?: string,
  ): Promise<M6Snapshot<K>> {
    const { profileId } = await this.session(key, signal, expectedProfile);
    const result = await this.request(`${prefix}/settings/${key}`, signal, profileId);
    if (
      result.resource !== key ||
      typeof result.revision !== 'string' ||
      !/^(?:0|[1-9]\d{0,19})$/.test(result.revision) ||
      BigInt(result.revision) > 18446744073709551615n ||
      !validResource(key, result.value)
    )
      throw badResponse();
    if (
      key === 'categories' &&
      result.revision === '0' &&
      isCategories(result.value) &&
      result.value.sets.length === 0
    ) {
      const preset = presetCategoryConfig();
      if (preset && validResource(key, preset))
        return { profileId, revision: result.revision, value: preset };
    }
    return { profileId, revision: result.revision, value: result.value };
  }

  private verifyReceipt(result: Record<string, unknown>, key: Capability, requestId: string) {
    if (
      result.durable !== true ||
      !isRecord(result.receipt) ||
      result.receipt.request_id !== requestId ||
      result.receipt.resource !== key
    )
      throw badResponse();
  }

  async preferencesReceipt(profileId: string, requestId: string, signal: AbortSignal): Promise<void> {
    await this.session('preferences', signal, profileId);
    const result = await this.request(
      `${prefix}/settings/preferences/receipts/${encodeURIComponent(requestId)}`, signal, profileId,
    );
    this.verifyReceipt(result, 'preferences', requestId);
  }

  async write<K extends M6Resource>(
    key: K,
    operation: ResourceOperation<K>,
    signal: AbortSignal,
  ): Promise<void> {
    if (!validResource(key, operation.value))
      throw new M6Error('rejected', 'Некорректное значение настройки.');
    const body = {
      request_id: operation.requestId,
      expected_revision: operation.snapshot.revision,
      value: operation.value,
    };
    if (new TextEncoder().encode(JSON.stringify(body)).length > 256 * 1024)
      throw new M6Error('rejected', 'Настройка превышает лимит 256 КиБ.');
    const { profileId } = await this.session(key, signal, operation.snapshot.profileId);
    try {
      const result = await this.request(`${prefix}/settings/${key}`, signal, profileId, body);
      this.verifyReceipt(result, key, operation.requestId);
    } catch (error) {
      checkAbort(signal);
      const safe = safeM6Error(error);
      if (safe.code === 'unavailable' || safe.code === 'invalid-response')
        throw new M6Error(
          'unconfirmed',
          'Durable-подтверждение не получено. Повторите ту же операцию с тем же ID.',
        );
      throw safe;
    }
  }

  async action<K extends M6Action>(
    key: K,
    operation: ActionOperation<K>,
    signal: AbortSignal,
  ): Promise<M6ActionResult> {
    const profileId = await this.actionProfile(key, signal, operation.profileId);
    try {
      const requestId = operation.requestId;
      if (key === 'import') {
        const payload = operation.payload as ImportData;
        const result = await this.request(`${bound}/import`, signal, profileId, {
          request_id: requestId,
          buckets: payload.buckets,
        });
        const receipt = result.receipt;
        if (
          result.durable !== true ||
          !isRecord(receipt) ||
          receipt.request_id !== requestId ||
          !isRecord(receipt.event_ids)
        )
          throw badResponse();
        const ids = receipt.event_ids;
        const seen = new Set<string>();
        if (
          Object.keys(ids).length !== Object.keys(payload.buckets).length ||
          !Object.entries(payload.buckets).every(
            ([bucket, value]) =>
              Object.hasOwn(ids, bucket) &&
              Array.isArray(ids[bucket]) &&
              ids[bucket].length === value.events.length &&
              ids[bucket].every((id, index) => {
                if (!validNativeId(id) || seen.has(id)) return false;
                const requested = value.events[index].id;
                if (requested !== undefined && String(requested) !== id) return false;
                seen.add(id);
                return true;
              }),
          )
        )
          throw badResponse();
      } else if (key === 'event-edit') {
        const payload = operation.payload as ActionPayloads['event-edit'];
        await this.changeEvent(payload, payload.event, requestId, signal, profileId);
      } else {
        const payload = operation.payload as StopwatchAction;
        if (payload.operation === 'start') {
          const bucket = stopwatchBucket;
          const path = `${bound}/buckets/${bucket}`;
          try {
            const existing = await this.request(path, signal, profileId);
            if (!isRecord(existing.bucket) || existing.bucket.type !== 'general.stopwatch')
              throw new M6Error('conflict', 'Источник секундомера имеет несовместимый тип.');
          } catch (error) {
            if (safeM6Error(error).status !== 404) throw error;
            const created = await this.request(path, signal, profileId, {
              request_id: `${requestId}-bucket`,
              client: 'aw-stopwatch',
              type: 'general.stopwatch',
              hostname: '!local',
              data: {},
            });
            const receipt = created.receipt;
            if (created.durable !== true || created.bucket_id !== bucket || !isRecord(receipt) || receipt.request_id !== `${requestId}-bucket` || receipt.accepted !== 1 || !Array.isArray(receipt.event_ids) || receipt.event_ids.length !== 0) throw badResponse();
          }
          const result = await this.request(`${path}/events`, signal, profileId, {
            request_id: requestId,
            events: [
              {
                timestamp: payload.timestamp,
                duration: 0,
                data: { running: true, label: payload.label, tags: payload.tags },
              },
            ],
          });
          return { stored: this.verifyEventReceipt(result, requestId, bucket, undefined, true) };
        } else {
          const original = payload.expected_event;
          if (payload.operation === 'stop' && (!validNativeDuration(payload.duration_ns) ||
              !Number.isFinite(payload.duration) || payload.duration < 0 ||
              Math.abs(payload.duration - Number(payload.duration_ns) / 1e9) > Math.max(1, payload.duration) * Number.EPSILON ||
              (validNativeDuration(original.duration_ns) && BigInt(payload.duration_ns) < BigInt(original.duration_ns)))) {
            throw new M6Error('rejected', 'Требуется точная непротиворечивая длительность секундомера.');
          }
          const data =
            payload.operation === 'edit'
              ? { ...original.data, label: payload.label, tags: payload.tags }
              : { ...original.data, running: false };
          const event =
            payload.operation === 'delete'
              ? undefined
              : {
                  timestamp: original.timestamp,
                  duration: payload.operation === 'stop' ? payload.duration : original.duration,
                  duration_ns: payload.operation === 'stop' ? payload.duration_ns : original.duration_ns,
                  data,
                };
          await this.changeEvent(payload, event, requestId, signal, profileId);
        }
      }
      return { stored: true };
    } catch (error) {
      checkAbort(signal);
      const safe = safeM6Error(error);
      if (safe.code === 'unavailable' || safe.code === 'invalid-response')
        throw new M6Error(
          'unconfirmed',
          'Durable-подтверждение не получено. Повторите ту же операцию с тем же ID.',
        );
      throw safe;
    }
  }

  private verifyEventReceipt(
    result: Record<string, unknown>,
    requestId: string,
    bucketId: string,
    eventId?: string,
    allowFiltered = false,
  ): boolean {
    const receipt = result.receipt;
    if (
      result.durable !== true ||
      result.bucket_id !== bucketId ||
      !isRecord(receipt) ||
      receipt.request_id !== requestId ||
      receipt.accepted !== 1 ||
      !Array.isArray(receipt.event_ids) ||
      !(receipt.event_ids.length === 1 || (allowFiltered && receipt.event_ids.length === 0))
    )
      throw badResponse();
    if (receipt.event_ids.length === 0) return false;
    if (!validNativeId(receipt.event_ids[0]) || (eventId !== undefined && receipt.event_ids[0] !== eventId)) throw badResponse();
    return true;
  }

  private async changeEvent(
    ref: EventRef,
    event: Omit<ActivityEvent, 'id'> | undefined,
    requestId: string,
    signal: AbortSignal,
    profileId: string,
  ): Promise<void> {
    const id = String(ref.event_id);
    if (!validNativeId(id))
      throw new M6Error('rejected', 'ID события невозможно безопасно адресовать.');
    const bucket = `${bound}/buckets/${encodeURIComponent(ref.bucket_id)}`;
    const path = `${bucket}/events/${id}`;
    const original = ref.expected_event;
    if (!isEvent(original) || original.id_str !== id || String(original.id) !== id || !validNativeDuration(original.duration_ns) || original.profile_id !== profileId)
      throw new M6Error('rejected', 'Исходное событие не соответствует выбранному ID.');
    const expected_event = {
      id_str: id,
      timestamp: original.timestamp,
      duration: original.duration,
      duration_ns: original.duration_ns,
      data: original.data,
    };
    // Единственный источник истины — серверный fingerprint, replay до CAS и
    // атомарное сравнение с исходным событием в durable транзакции.
    // Если endpoint не принимает expected_event, безопасного fallback нет.
    const result = await this.request(
      event ? path : `${path}?force=1`,
      signal,
      profileId,
      event
        ? { request_id: requestId, expected_event, event }
        : { request_id: requestId, expected_event },
      event ? 'PUT' : 'DELETE',
    );
    this.verifyEventReceipt(result, requestId, ref.bucket_id, id);
  }
}
