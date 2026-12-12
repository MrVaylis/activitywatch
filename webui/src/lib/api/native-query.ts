import { ApiError, RequestSupersededError } from './errors';
import { HttpApiTransport } from './http-transport';
import type { ApiTransport, JsonValue } from './types';
import { requireNativeEnvelope } from './native-data';

export interface NativeQueryRequest {
  timeperiods: string[];
  query: string[];
}

export type NativeQueryContext = { mode: 'durable'; profileId: string };

export class NativeQueryContextChangedError extends ApiError {
  constructor() {
    super(409, 'Профиль или режим engine изменился. Подключитесь заново.');
  }
}

export const QUERY_TIMEOUT_MS = 8_000;

const errorMessages: Record<string, string> = {
  bad_request: 'Некорректный запрос к engine.',
  invalid_query: 'Engine отклонил запрос (invalid_query). Проверьте синтаксис, типы DSL и имена бакетов.',
  server_busy: 'Engine занят. Повторите запрос позже.',
  datastore_unavailable: 'Хранилище временно недоступно.',
  query_unavailable: 'Исчерпан бюджет вычисления или хранилище недоступно. Уменьшите диапазон.',
  request_timeout: 'Engine превысил время выполнения запроса.',
  response_too_large: 'Результат превышает лимит engine. Уменьшите диапазон или объём результата.',
  payload_too_large: 'Размер запроса превышает лимит engine.',
  unauthorized: 'Engine требует авторизацию.',
  internal_error: 'Engine не смог выполнить запрос.',
};

function queryTransportError(error: unknown): Error {
  if (error instanceof Error && error.name === 'AbortError') return error;
  if (!(error instanceof ApiError)) return new ApiError(503, 'Не удалось получить ответ от engine.');
  if (error.status === 409) return new NativeQueryContextChangedError();
  // Отображаем только известные коды v1, не отражая произвольное тело ответа.
  try {
    const body = JSON.parse(error.message);
    if (body?.api_version === 'v1' && typeof body.error?.code === 'string') {
      if (body.error.code === 'profile_mismatch') return new NativeQueryContextChangedError();
      if (Object.prototype.hasOwnProperty.call(errorMessages, body.error.code)) {
        return new ApiError(error.status, errorMessages[body.error.code]);
      }
    }
  } catch {
    // Ответ может быть HTML, plain text или повреждённым JSON.
  }
  return new ApiError(error.status, `Запрос к engine завершился ошибкой (HTTP ${error.status}).`);
}

/** Read-only запросы к выбранному локальному engine по явному действию пользователя. */
export class NativeQueryClient {
  constructor(
    private readonly transport: ApiTransport = new HttpApiTransport(),
    private readonly timeoutMs = QUERY_TIMEOUT_MS,
  ) {}

  private async withDeadline<T>(signal: AbortSignal, operation: (signal: AbortSignal) => Promise<T>): Promise<T> {
    if (signal.aborted) throw new RequestSupersededError();
    const controller = new AbortController();
    let rejectInterrupted!: (error: Error) => void;
    const interrupted = new Promise<never>((_resolve, reject) => { rejectInterrupted = reject; });
    const interrupt = (error: Error) => {
      rejectInterrupted(error);
      controller.abort();
    };
    const onAbort = () => interrupt(new RequestSupersededError());
    signal.addEventListener('abort', onAbort, { once: true });
    const timer = setTimeout(() => interrupt(new ApiError(504, 'Истекло время ожидания ответа на клиенте.')), this.timeoutMs);
    try {
      return await Promise.race([interrupted, operation(controller.signal)]);
    } finally {
      clearTimeout(timer);
      signal.removeEventListener('abort', onAbort);
    }
  }

  private async request<T>(request: Parameters<ApiTransport['request']>[0]): Promise<T> {
    try {
      return await this.transport.request<T>(request);
    } catch (error) {
      if (request.signal.aborted) throw new RequestSupersededError();
      throw queryTransportError(error);
    }
  }

  private async identify(signal: AbortSignal, expected?: NativeQueryContext): Promise<NativeQueryContext> {
    if (signal.aborted) throw new RequestSupersededError();
    const response = await this.request<unknown>({ method: 'GET', path: '/v1/info', signal });
    if (signal.aborted) throw new RequestSupersededError();
    const info = requireNativeEnvelope(response);
    if (info.mode !== 'durable') {
      if (expected) throw new NativeQueryContextChangedError();
      throw new ApiError(409, `Query Explorer недоступен в режиме ${info.mode}: engine не предоставляет привязку запроса к источнику.`);
    }
    if (typeof info.profile_id !== 'string' || !/^[a-f0-9]{32}$/.test(info.profile_id)) {
      throw new ApiError(502, 'Native API не вернул идентификатор профиля');
    }
    if (expected && info.profile_id !== expected.profileId) throw new NativeQueryContextChangedError();
    return { mode: 'durable', profileId: info.profile_id };
  }

  context(signal: AbortSignal): Promise<NativeQueryContext> {
    return this.withDeadline(signal, (boundedSignal) => this.identify(boundedSignal));
  }

  async run(request: NativeQueryRequest, signal: AbortSignal, expected: NativeQueryContext): Promise<JsonValue[]> {
    if (!expected || expected.mode !== 'durable' || typeof expected.profileId !== 'string' ||
        !/^[a-f0-9]{32}$/.test(expected.profileId)) {
      throw new ApiError(409, 'Сначала подключитесь к durable-профилю engine.');
    }
    return this.withDeadline(signal, async (boundedSignal) => {
      const current = await this.identify(boundedSignal, expected);
      if (boundedSignal.aborted) throw new RequestSupersededError();
      const response = await this.request<unknown>({
        method: 'POST',
        path: '/v1/profile-bound/query',
        profileId: current.profileId,
        // DSL может вернуть ID под другим именем или отдельным значением.
        preserveLargeIntegers: true,
        body: request,
        signal: boundedSignal,
      });
      if (boundedSignal.aborted) throw new RequestSupersededError();
      const result = requireNativeEnvelope(response);
      if (result.mode !== current.mode ||
          (result.profile_id !== undefined && result.profile_id !== current.profileId)) {
        throw new NativeQueryContextChangedError();
      }
      if (!Array.isArray(result.results) || result.results.length !== request.timeperiods.length) {
        throw new ApiError(502, 'Native API не вернул массив результатов запроса');
      }
      return result.results as JsonValue[];
    });
  }
}
