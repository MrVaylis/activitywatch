interface CacheEntry<T> {
  value: T;
  expiresAt: number;
}

export class RequestCache {
  private readonly entries = new Map<string, CacheEntry<unknown>>();

  constructor(
    private readonly maxEntries = 64,
    private readonly now: () => number = Date.now,
  ) {
    if (!Number.isInteger(maxEntries) || maxEntries < 1) {
      throw new RangeError('maxEntries must be a positive integer');
    }
  }

  get size(): number {
    this.pruneExpired(this.now());
    return this.entries.size;
  }

  get<T>(key: string): T | undefined {
    this.pruneExpired(this.now());
    const entry = this.entries.get(key);
    if (!entry) return undefined;

    this.entries.delete(key);
    this.entries.set(key, entry);
    return structuredClone(entry.value) as T;
  }

  set<T>(key: string, value: T, ttlMs: number): void {
    const now = this.now();
    this.pruneExpired(now);
    this.entries.delete(key);
    if (ttlMs <= 0) return;
    this.entries.set(key, {
      value: structuredClone(value),
      expiresAt: now + ttlMs,
    });

    while (this.entries.size > this.maxEntries) {
      const oldestKey = this.entries.keys().next().value;
      if (oldestKey === undefined) break;
      this.entries.delete(oldestKey);
    }
  }

  clear(): void {
    this.entries.clear();
  }

  deleteWhere(predicate: (key: string) => boolean): void {
    for (const key of this.entries.keys()) {
      if (predicate(key)) this.entries.delete(key);
    }
  }

  private pruneExpired(now: number): void {
    // Удаляем просроченные значения при обращении к кэшу без фонового таймера.
    for (const [key, entry] of this.entries) {
      if (entry.expiresAt <= now) this.entries.delete(key);
    }
  }
}
