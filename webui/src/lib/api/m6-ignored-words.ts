import { maxIgnoredWords } from '../activity/m6-model';
import { recoverPreferences, submitPreferences } from './m6-recovery';
import { safeM6Error, type M6Snapshot, type NativeM6Client, type ResourceOperation } from './native-m6';

export interface IgnoredWordsState {
  words: string[];
  status: 'loading' | 'ready' | 'saving' | 'blocked';
  warning?: string;
}

function sameWords(left: string[], right: string[]) {
  return left.length === right.length && left.every((word, i) => word === right[i]);
}

function matchesWrite(current: M6Snapshot<'preferences'>, operation: ResourceOperation<'preferences'>) {
  return current.profileId === operation.snapshot.profileId &&
    BigInt(current.revision) === BigInt(operation.snapshot.revision) + 1n &&
    sameWords(current.value.categoryBuilderIgnoredWords ?? [], operation.value.categoryBuilderIgnoredWords ?? []);
}

// Один экземпляр на профиль. Пока идёт запись, интерфейс меняет только
// желаемый список. Следующий POST использует уже подтверждённую ревизию.
export class IgnoredWords {
  private snapshot?: M6Snapshot<'preferences'>;
  private pending?: ResourceOperation<'preferences'>;
  private queued?: string[];
  private state: IgnoredWordsState = { words: [], status: 'loading' };

  constructor(
    private readonly profileId: string,
    private readonly client: NativeM6Client,
    private readonly signal: AbortSignal,
    private readonly update: (state: IgnoredWordsState) => void,
  ) {}

  private publish(state: IgnoredWordsState) {
    if (this.signal.aborted) return;
    this.state = state;
    this.update(state);
  }

  async load() {
    if (this.signal.aborted || this.state.status === 'saving') return;
    this.publish({ words: [], status: 'loading' });
    try {
      const pending = this.pending;
      const recoveredId = await recoverPreferences(this.profileId, this.client, this.signal, pending);
      this.snapshot = await this.client.read('preferences', this.signal, this.profileId);
      const queued = this.queued;
      this.queued = undefined;
      this.pending = undefined;
      const words = this.snapshot.value.categoryBuilderIgnoredWords ?? [];
      this.publish({ words, status: 'ready' });
      if (queued && !sameWords(words, queued)) {
        if (pending && recoveredId === pending.requestId && matchesWrite(this.snapshot, pending))
          await this.replace(queued);
        else
          this.publish({ words, status: 'ready', warning: 'Показан список из профиля. Повторите несохранённые действия.' });
      }
    } catch (error) {
      const safe = safeM6Error(error);
      this.publish({
        words: [], status: 'blocked',
        warning: safe.status === 404
          ? 'Нет подтверждения записи параметров. Проверьте журнал восстановления M6.'
          : safe.message,
      });
    }
  }

  async replace(words: string[]) {
    if (this.signal.aborted || !this.snapshot || this.state.status === 'blocked' ||
      this.state.status === 'loading' || sameWords(words, this.state.words)) return;
    if (words.length > maxIgnoredWords) {
      this.publish({ ...this.state, warning: `Можно скрыть до ${maxIgnoredWords} слов. Сначала верните одно из них.` });
      return;
    }
    const saving = this.state.status === 'saving';
    this.publish({ words, status: 'saving' });
    if (saving) return;
    try {
      while (!this.signal.aborted) {
        const snapshot: M6Snapshot<'preferences'> = this.snapshot;
        const desired = this.state.words;
        const operation = {
          snapshot, requestId: crypto.randomUUID(),
          value: { ...snapshot.value, categoryBuilderIgnoredWords: desired },
        };
        this.pending = operation;
        await submitPreferences(operation, this.client, this.signal);
        const current = await this.client.read('preferences', this.signal, this.profileId);
        this.snapshot = current;
        this.pending = undefined;
        const stored = current.value.categoryBuilderIgnoredWords ?? [];
        if (!matchesWrite(current, operation)) {
          this.publish({ words: stored, status: 'ready',
            warning: 'Параметры изменились. Показан список из профиля. Проверьте его и повторите нужные действия.' });
          return;
        }
        if (sameWords(stored, this.state.words)) {
          this.publish({ ...this.state, status: 'ready' });
          return;
        }
      }
    } catch (error) {
      const safe = safeM6Error(error);
      this.queued = this.state.words;
      this.publish({
        words: [], status: 'blocked',
        warning: safe.code === 'conflict' ? safe.message :
          'Список не подтверждён. Проверьте результат записи и повторите несохранённые действия. ' +
          (safe.status === 404 ? 'Квитанция пока не найдена.' : safe.message),
      });
    }
  }
}
