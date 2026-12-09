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
  method: 'GET' | 'POST' | 'DELETE';
  path: string;
  body?: unknown;
  profileId?: string;
  signal: AbortSignal;
}

export interface ApiTransport {
  request<T>(request: ApiRequest): Promise<T>;
}
