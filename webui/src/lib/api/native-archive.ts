import type { ApiTransport } from './types';
import { ApiError } from './errors';

const root = '/v1/profile-bound/archives';
const maxHeader = 512 * 1024;
const encoder = new TextEncoder();
const decoder = new TextDecoder('utf-8', { fatal: true });
type Progress = (message: string) => void;
type Part = { bytes: number; events: number; sha256: string };
type Session = { id: string; manifest: string; research: boolean };
export type Archive = { file: File; manifest: string; offset: number; parts: Part[]; events: number };

export function errorCode(error: unknown): string {
  if (error instanceof ApiError) {
    try { return JSON.parse(error.message).error.code; } catch { /* локальная ошибка */ }
  }
  return '';
}

export function transferError(error: unknown): string {
  const messages: Record<string, string> = {
    export_limit_exceeded: 'Превышен лимит выгрузки (4096 событий или объём файла). Выберите экспорт архива.',
    archive_limit: 'Превышен лимит архива по размеру, числу частей или событий.',
    archive_order: 'Нарушен порядок событий или изменились метаданные одного источника.',
    privacy_rejected: 'Правило приватности запрещает импорт одного из событий.',
    filtered_event_limit: 'После применения правила приватности событие превышает лимит 496 КиБ.',
    archive_metadata_limit: 'Метаданные источника и событие не помещаются в часть архива.',
    payload_too_large: 'Превышен допустимый размер части или отдельного события.',
    archive_expired: 'Срок действия снимка истёк. Начните заново.',
    invalid_archive: 'Некорректная часть архива или недопустимое событие.',
    archive_hash_mismatch: 'Контрольная сумма части не совпала.',
    research_export_refused: 'Не удалось обезличить все данные. Экспорт отменён.',
    research_csv_disabled: 'В Research выгрузка CSV отключена.',
    profile_mismatch: 'Профиль изменился. Обновите страницу.',
    conflict: 'Источник уже существует или конфликтует с предыдущей записью.',
    request_timeout: 'Истекло время ожидания Engine.',
    bad_request: 'Engine отклонил данные или порядок частей.',
    not_found: 'Источник не найден.',
  };
  const code = errorCode(error);
  if (code) return messages[code] ?? 'Engine отклонил операцию (' + code + ').';
  return error instanceof Error ? error.message : 'Ошибка передачи данных.';
}

function partsOf(text: string): Part[] {
  const invalid = () => new Error('Повреждён манифест архива или превышены лимиты.');
  let value;
  try { value = JSON.parse(text); } catch { throw invalid(); }
  if (value?.format !== 'awarchive-1' || !Array.isArray(value.parts) ||
      !value.parts.length || value.parts.length > 4096) throw invalid();
  let total = 0;
  let count = 0;
  const parts = value.parts.map((part: Part) => {
    if (!part || !Number.isInteger(part.bytes) || part.bytes < 1 || part.bytes > 2097152 ||
        !Number.isInteger(part.events) || part.events < 0 || part.events > 4096 ||
        typeof part.sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(part.sha256)) throw invalid();
    total += part.bytes;
    count += part.events;
    return { bytes: part.bytes, sha256: part.sha256, events: part.events };
  });
  if (total > 256 * 1024 * 1024 || count > 1_000_000 ||
      JSON.stringify({ format: 'awarchive-1', parts }) !== text) throw invalid();
  return parts;
}

export async function inspectArchive(file: File): Promise<Archive> {
  const header = new Uint8Array(await file.slice(0, maxHeader + 1).arrayBuffer());
  const offset = header.indexOf(10) + 1;
  if (!offset) throw new Error('Манифест архива не найден.');
  const manifest = decoder.decode(header.subarray(0, offset - 1));
  const parts = partsOf(manifest);
  if (parts.reduce((sum, p) => sum + p.bytes, offset) !== file.size)
    throw new Error('Длина архива не совпадает с манифестом.');
  return { file, offset, manifest, parts, events: parts.reduce((sum, p) => sum + p.events, 0) };
}

async function hash(text: string) {
  const bytes = await crypto.subtle.digest('SHA-256', encoder.encode(text));
  return Array.from(new Uint8Array(bytes), x => x.toString(16).padStart(2, '0')).join('');
}

async function verify(text: string, part: Part, index: number) {
  if (typeof text !== 'string' || encoder.encode(text).length !== part.bytes || await hash(text) !== part.sha256)
    throw new Error('Повреждена часть ' + (index + 1) + '.');
}

function check(session: Session, research: boolean) {
  if (!session || !/^[a-f0-9]{32}$/.test(session.id) || session.research !== research ||
      typeof session.manifest !== 'string') throw new Error('Engine не подтвердил режим архива.');
  return root + '/' + session.id;
}

async function release(transport: ApiTransport, profileId: string, path: string) {
  try {
    await transport.request({ method: 'DELETE', path, profileId, signal: AbortSignal.timeout(3000) });
  } catch { /* Снимок будет освобождён по TTL. */ }
}

export async function downloadArchive(transport: ApiTransport, profileId: string, signal: AbortSignal,
  research: boolean, progress: Progress, bucket?: string) {
  progress('Подготовка снимка…');
  const session = await transport.request<Session>({ method: 'POST', path: root + '/export',
    body: { bucket }, profileId, signal });
  const path = check(session, research);
  try {
    const parts = partsOf(session.manifest);
    const blobs = [new Blob([session.manifest, '\n'])];
    for (const [index, part] of parts.entries()) {
      signal.throwIfAborted();
      progress('Загрузка части ' + (index + 1) + ' из ' + parts.length);
      const text = await transport.request<string>({ method: 'GET', path: path + '/parts/' + index,
        profileId, signal, exportFormat: research ? 'research-json' : 'native-json' });
      await verify(text, part, index);
      blobs.push(new Blob([text]));
    }
    signal.throwIfAborted();
    return new Blob(blobs, { type: 'application/octet-stream' });
  } finally { await release(transport, profileId, path); }
}

export async function uploadArchive(transport: ApiTransport, profileId: string, signal: AbortSignal,
  research: boolean, progress: Progress, archive: Archive, committing: () => void) {
  const session = await transport.request<Session>({ method: 'POST', path: root + '/import',
    rawJson: archive.manifest, profileId, signal });
  const path = check(session, research);
  try {
    if (session.manifest !== archive.manifest) throw new Error('Engine вернул другой манифест.');
    let start = archive.offset;
    for (const [index, part] of archive.parts.entries()) {
      signal.throwIfAborted();
      progress('Проверка и отправка части ' + (index + 1) + ' из ' + archive.parts.length);
      const rawJson = decoder.decode(await archive.file.slice(start, start + part.bytes).arrayBuffer());
      await verify(rawJson, part, index);
      const response = await transport.request<unknown>({ method: 'PUT', path: path + '/parts/' + index,
        rawJson, profileId, signal }).catch(reason => {
          throw new Error('Часть ' + (index + 1) + '. ' + transferError(reason));
        });
      if (response !== undefined) throw new Error('Неожиданный ответ на загрузку части.');
      start += part.bytes;
    }
    const digest = await hash(archive.manifest);
    signal.throwIfAborted();
    committing();
    progress('Фиксация архива…');
    try {
      const result = await transport.request<{ durable: boolean; receipt: string }>({
        method: 'POST', path: path + '/commit', profileId, signal });
      if (result?.durable !== true || result.receipt !== digest) throw new Error('Квитанция не совпала.');
    } catch (reason) {
      if (reason instanceof ApiError && [400, 403, 409, 413, 422].includes(reason.status))
        throw new Error(transferError(reason));
      if (!(reason instanceof ApiError) || reason.status >= 500) {
        const found = await transport.request<{ durable: boolean; receipt: string }>({
          method: 'GET', path: root + '/receipts/' + digest, profileId, signal,
        }).catch(() => undefined);
        if (found?.durable === true && found.receipt === digest) return;
      }
      throw new Error(transferError(reason) + ' Фиксация не подтверждена. Повторите импорт того же файла в этом профиле.');
    }
  } finally { await release(transport, profileId, path); }
}
