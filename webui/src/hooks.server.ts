import type { Handle } from '@sveltejs/kit/hooks';
import { resolveLegacyRoute } from '#lib/navigation/legacy-routes.ts';

export const handle: Handle = async ({ event, resolve }) => {
  // Catch-all обслуживает только известные маршруты UI. Не возвращаем SPA вместо API и assets.
  if (
    event.route.id === '/[...path]' &&
    resolveLegacyRoute(event.url.pathname).kind === 'not-found'
  ) {
    return new Response('Not Found', { status: 404 });
  }

  return resolve(event);
};
