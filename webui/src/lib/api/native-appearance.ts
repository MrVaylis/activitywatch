import type { ThemePreference } from '../theme';
import { ApiError } from './errors';
import { HttpApiTransport } from './http-transport';
import { requireNativeEnvelope, type NativeMode } from './native-data';
import type { ApiTransport } from './types';

const path = '/v1/settings/webui.appearance';

export interface ProfileAppearance {
  mode: NativeMode;
  value: ThemePreference | null;
}

export interface AppearanceOperation {
  requestId: string;
  value: ThemePreference | null;
}

function invalid(): ApiError {
  return new ApiError(502, 'Несовместимый ответ настроек native API');
}

function validTheme(value: unknown): value is ThemePreference {
  return value === 'system' || value === 'light' || value === 'dark';
}

export class NativeAppearanceClient {
  constructor(private readonly transport: ApiTransport = new HttpApiTransport()) {}

  async read(signal: AbortSignal): Promise<ProfileAppearance> {
    const info = requireNativeEnvelope(await this.transport.request<unknown>({ method: 'GET', path: '/v1/info', signal }));
    try {
      const response = requireNativeEnvelope(await this.transport.request<unknown>({ method: 'GET', path, signal }), info.mode);
      if (response.key !== 'webui.appearance' || !validTheme(response.value)) throw invalid();
      return { mode: info.mode, value: response.value };
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) return { mode: info.mode, value: null };
      throw error;
    }
  }

  async write(operation: AppearanceOperation, signal: AbortSignal): Promise<void> {
    const exists = operation.value !== null;
    const response = requireNativeEnvelope(await this.transport.request<unknown>({
      method: exists ? 'POST' : 'DELETE', path, signal,
      body: exists ? { request_id: operation.requestId, value: operation.value } : { request_id: operation.requestId },
    }), 'durable');
    const receipt = response.receipt as Record<string, unknown> | null;
    if (response.durable !== true || !receipt || typeof receipt !== 'object' ||
        receipt.request_id !== operation.requestId || receipt.key !== 'settings.webui.appearance' || receipt.exists !== exists) {
      throw invalid();
    }
  }
}
