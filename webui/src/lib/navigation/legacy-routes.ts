import uiPaths from './ui-paths.json';

export type LegacyRouteKind =
  | 'home'
  | 'activity'
  | 'buckets'
  | 'bucket'
  | 'timeline'
  | 'trends'
  | 'report'
  | 'query'
  | 'alerts'
  | 'timespiral'
  | 'settings'
  | 'category-builder'
  | 'stopwatch'
  | 'work-report'
  | 'billing'
  | 'analysis'
  | 'search'
  | 'graph'
  | 'dev'
  | 'not-found';

export interface LegacyRoute {
  kind: LegacyRouteKind;
  title: string;
  description: string;
  implemented: boolean;
  params?: Record<string, string>;
  redirectTo?: string;
}

const settingsGroups = new Set([
  'general',
  'appearance',
  'categorization',
  'privacy',
  'developer',
  'notifications',
]);

const uiPathSegments = uiPaths.map((pattern) => pattern.slice(1).split('/'));

function route(
  kind: LegacyRouteKind,
  title: string,
  description: string,
  implemented = false,
  params?: Record<string, string>,
): LegacyRoute {
  return { kind, title, description, implemented, params };
}

export function resolveLegacyRoute(pathname: string): LegacyRoute {
  const normalizedPath = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  const rawSegments = normalizedPath.slice(1).split('/');
  const segments = rawSegments.map((segment) => {
    try {
      return decodeURIComponent(segment);
    } catch {
      return '';
    }
  });
  const knownPath = uiPathSegments.some(
    (parts) =>
      parts.length === rawSegments.length &&
      parts.every((part, index) =>
        part.startsWith(':') ? validParameter(segments[index]) : part === rawSegments[index],
      ),
  );
  if (!knownPath) {
    return route(
      'not-found',
      'Страница не найдена',
      'Путь отсутствует в инвентаре legacy-маршрутов',
    );
  }
  const [first, second] = segments;

  if (normalizedPath === '/home') {
    return route('home', 'Обзор', 'Сводка локальной активности и состояния профиля', true);
  }
  if (first === 'activity' && second) {
    const rest = segments.slice(1);
    const viewIndex = rest.indexOf('view', 1);
    const parent = viewIndex >= 0 ? rest.slice(0, viewIndex) : rest;
    const viewId = viewIndex >= 0 ? rest[viewIndex + 1] : undefined;
    const [host, periodLength, date] = parent;
    const activity = route(
      'activity',
      'Активность',
      'Временной диапазон, события и параметры представления',
      true,
      {
        host,
        ...(periodLength ? { periodLength } : {}),
        ...(date ? { date } : {}),
        ...(viewId ? { viewId } : {}),
      },
    );
    return viewIndex < 0 ? { ...activity, redirectTo: `${normalizedPath}/view` } : activity;
  }
  if (first === 'buckets' && !second) {
    return route('buckets', 'Buckets', 'Источники событий и их метаданные', true);
  }
  if (first === 'buckets' && second) {
    return route('bucket', 'Bucket', 'Метаданные и события выбранного источника', true, {
      id: second,
    });
  }
  if (normalizedPath === '/timeline') {
    return route('timeline', 'Лента событий', 'Хронологический список событий', true);
  }
  if (first === 'trends' && segments.length <= 2) {
    return route(
      'trends',
      'Тренды',
      'Сравнение активности по периодам и устройствам',
      true,
      second ? { host: second } : undefined,
    );
  }
  if (normalizedPath === '/report')
    return route('report', 'Отчёты', 'Сводка и экспорт активности', true);
  if (normalizedPath === '/query')
    return route(
      'query',
      'Query explorer',
      'Исследование Query DSL на локальном native API',
      true,
    );
  if (normalizedPath === '/alerts')
    return route('alerts', 'Уведомления', 'Состояния и правила уведомлений', true);
  if (normalizedPath === '/timespiral')
    return route('timespiral', 'Timespiral', 'Круговое представление активности', true);
  if (normalizedPath === '/settings/category-builder') {
    return {
      ...route(
        'category-builder',
        'Редактор категорий',
        'Правила категоризации и наборы категорий',
        true,
      ),
      redirectTo: '/category-builder',
    };
  }
  if (first === 'settings' && (second === undefined || settingsGroups.has(second))) {
    const group = second ?? 'general';
    return route(
      'settings',
      'Настройки',
      'Параметры интерфейса и локального профиля',
      true,
      {
        group,
      },
    );
  }
  if (normalizedPath === '/category-builder') {
    return route(
      'category-builder',
      'Редактор категорий',
      'Правила категоризации и наборы категорий',
      true,
    );
  }
  if (normalizedPath === '/stopwatch')
    return route('stopwatch', 'Секундомер', 'История и текущие интервалы секундомера', true);
  if (normalizedPath === '/work-report')
    return route('work-report', 'Рабочий отчёт', 'Сводка времени по категориям', true);
  if (normalizedPath === '/billing')
    return route('billing', 'Billing', 'Расчёт стоимости по заданным ставкам', true);
  if (normalizedPath === '/analysis/activity') {
    return route('analysis', 'Анализ активности', 'Локальный анализ агрегированных данных', true);
  }
  if (normalizedPath === '/search')
    return route('search', 'Поиск', 'Поиск по событиям и источникам', true);
  if (normalizedPath === '/graph')
    return route('graph', 'Граф', 'Связи между категориями и событиями', true);
  if (normalizedPath === '/dev')
    return route('dev', 'Разработка', 'Диагностические инструменты интерфейса', true);

  return route('not-found', 'Страница не найдена', 'Путь отсутствует в инвентаре legacy-маршрутов');
}
function validParameter(value: string): boolean {
  return value !== '' && value !== '.' && value !== '..' && !/[\\/\x00-\x1f\x7f]/.test(value);
}
