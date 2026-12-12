export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue };

export interface ServerInfo {
  version: string;
  testing: boolean;
  hostname: string;
}

export interface BucketMetadata {
  id: string;
  type: string;
  client: string;
  hostname: string;
  created: string | null;
  name: string;
  data: Record<string, JsonValue>;
  last_updated?: string;
}

export interface ActivityEvent {
  id?: number | string;
  /** Точные поля native v1; числовая duration служит представлению. */
  id_str?: string;
  duration_ns?: string;
  /** Локальное происхождение события, устанавливается только bound read client. */
  profile_id?: string;
  timestamp: string;
  duration: number;
  data: Record<string, JsonValue>;
}

export interface EventRange {
  start?: string;
  end?: string;
  limit?: number;
}

export interface QueryOptions {
  cache?: boolean;
  [key: string]: JsonValue | undefined;
}

export interface QueryRequest {
  timeperiods: string[];
  query: string;
  options?: QueryOptions;
}

export interface QueryResult {
  duration?: number;
  data: JsonValue;
  [key: string]: JsonValue | undefined;
}

export type SettingsMap = Record<string, JsonValue>;

export interface ApiRequest {
  method: 'GET' | 'POST' | 'PUT' | 'DELETE';
  path: string;
  body?: unknown;
  profileId?: string;
  /** Сохранять целые JSON-литералы вне безопасного диапазона JS как десятичные строки. */
  preserveLargeIntegers?: boolean;
  exportFormat?: 'native-json' | 'research-json' | 'native-csv';
  rawJson?: string;
  signal: AbortSignal;
}

export interface ApiTransport {
  request<T>(request: ApiRequest): Promise<T>;
}
