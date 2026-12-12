import tailwindcss from '@tailwindcss/vite';
import bunAdapter from '@sveltejs/adapter-bun';
import staticAdapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { defineConfig } from 'vite';

export default defineConfig(({ mode }) => ({
  define: {
    AW_RESEARCH_EDITION: process.env.AW_RESEARCH_EDITION === 'true',
    AW_PRESET_CATEGORY_SETS: JSON.stringify(process.env.AW_PRESET_CATEGORY_SETS ?? ''),
  },
  plugins: [
    tailwindcss(),
    sveltekit({
      preprocess: vitePreprocess(),
      ...(mode === 'embedded' && process.env.AW_WEBUI_BUILD_ID
        ? { version: { name: process.env.AW_WEBUI_BUILD_ID } }
        : {}),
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
