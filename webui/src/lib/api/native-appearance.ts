import type { ThemePreference } from '../theme';
import { ApiError } from './errors';
import { HttpApiTransport } from './http-transport';
import { requireNativeEnvelope, type NativeMode } from './native-data';
import type { ApiTransport } from './types';

export interface ProfileSetting<T> {
  mode: NativeMode;
  profileId: string | null;
  value: T | null;
}

export interface SettingOperation<T> {
  requestId: string;
  profileId: string;
  value: T | null;
}

export type ProfileAppearance = ProfileSetting<ThemePreference>;
export type AppearanceOperation = SettingOperation<ThemePreference>;

function invalid(): ApiError {
  return new ApiError(502, 'Несовместимый ответ настроек native API');
}

function validTheme(value: unknown): value is ThemePreference {
  return value === 'system' || value === 'light' || value === 'dark';
}

export function validProfileId(value: unknown): value is string {
  return typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);
}

export class NativeProfileSettingClient<T> {
  constructor(
    private readonly key: 'webui.appearance' | 'aw-notify.enabled',
    private readonly accepts: (value: unknown) => value is T,
    private readonly transport: ApiTransport = new HttpApiTransport(),
  ) {}

  async read(signal: AbortSignal): Promise<ProfileSetting<T>> {
    const info = requireNativeEnvelope(await this.transport.request<unknown>({ method: 'GET', path: '/v1/info', signal }));
    const profileId = info.mode === 'durable' ? info.profile_id : null;
    if (profileId !== null && !validProfileId(profileId)) throw invalid();
    if (info.mode === 'durable' && !validProfileId(profileId)) throw invalid();
    try {
      const path = `/v1/${profileId ? 'profile-bound/' : ''}settings/${this.key}`;
      const response = requireNativeEnvelope(await this.transport.request<unknown>({ method: 'GET', path, signal, profileId: profileId ?? undefined }), info.mode);
      if (response.key !== this.key || !this.accepts(response.value)) throw invalid();
      return { mode: info.mode, profileId, value: response.value };
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) return { mode: info.mode, profileId, value: null };
      throw error;
    }
  }

  async write(operation: SettingOperation<T>, signal: AbortSignal): Promise<void> {
    if (!validProfileId(operation.profileId)) throw invalid();
    const exists = operation.value !== null;
    if (exists && !this.accepts(operation.value)) throw invalid();
    const response = requireNativeEnvelope(await this.transport.request<unknown>({
      method: exists ? 'POST' : 'DELETE', path: `/v1/profile-bound/settings/${this.key}`, signal, profileId: operation.profileId,
      body: exists ? { request_id: operation.requestId, value: operation.value } : { request_id: operation.requestId },
    }), 'durable');
    const receipt = response.receipt as Record<string, unknown> | null;
    if (response.durable !== true || !receipt || typeof receipt !== 'object' ||
        receipt.request_id !== operation.requestId || receipt.key !== `settings.${this.key}` || receipt.exists !== exists) {
      throw invalid();
    }
  }
}

export class NativeAppearanceClient extends NativeProfileSettingClient<ThemePreference> {
  constructor(transport?: ApiTransport) { super('webui.appearance', validTheme, transport); }
}

export class NativeNotificationClient extends NativeProfileSettingClient<boolean> {
  constructor(transport?: ApiTransport) {
    super('aw-notify.enabled', (value): value is boolean => typeof value === 'boolean', transport);
  }
}
