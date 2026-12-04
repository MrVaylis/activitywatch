import tailwindcss from '@tailwindcss/vite';
import bunAdapter from '@sveltejs/adapter-bun';
import staticAdapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { defineConfig } from 'vite';

export default defineConfig(({ mode }) => ({
  plugins: [
    tailwindcss(),
    sveltekit({
      preprocess: vitePreprocess(),
      adapter:
        mode === 'embedded'
          ? staticAdapter({ fallback: '200.html' })
          : bunAdapter({
              out: 'build-bun',
              serverOptions: { hostname: '127.0.0.1' },
            }),
    }),
  ],
}));
