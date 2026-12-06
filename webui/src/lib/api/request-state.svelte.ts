import { untrack } from 'svelte';

export type RequestStatus = 'idle' | 'loading' | 'success' | 'error';

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError';
}

export class RequestState<T> {
  // Ответ заменяется целиком; вложенные данные только читаются потребителями.
  data = $state.raw<T | null>(null);
  status = $state<RequestStatus>('idle');
  error = $state<string | null>(null);
  private generation = 0;
  private controller: AbortController | null = null;

  async load(request: (signal: AbortSignal) => Promise<T>): Promise<void> {
    this.cancel();
    const generation = ++this.generation;
    const controller = new AbortController();
    this.controller = controller;
    this.data = null;
    this.status = 'loading';
    this.error = null;

    try {
      const result = await request(controller.signal);
      if (generation !== this.generation || controller.signal.aborted) return;
      this.data = result;
      this.status = 'success';
    } catch (error) {
      if (generation !== this.generation) return;
      if (controller.signal.aborted || isAbortError(error)) {
        this.status = this.data === null ? 'idle' : 'success';
        return;
      }
      this.error = error instanceof Error ? error.message : 'Unknown request error';
      this.status = 'error';
    } finally {
      if (this.controller === controller) this.controller = null;
    }
  }

  cancel(): void {
    this.generation += 1;
    this.controller?.abort();
    this.controller = null;
    this.status = untrack(() => (this.data === null ? 'idle' : 'success'));
  }

  reset(): void {
    this.cancel();
    this.data = null;
    this.status = 'idle';
    this.error = null;
  }
}
