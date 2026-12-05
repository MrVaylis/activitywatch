<script lang="ts">
  import { getContext } from 'svelte';
  import { Monitor, Moon, Sun } from '@lucide/svelte';
  import Card from '#lib/components/ui/card.svelte';
  import { themeContextKey, type ThemePreference, type ThemeSettings } from '#lib/theme.ts';

  const theme = getContext<ThemeSettings>(themeContextKey);
  const options = [
    { value: 'system', label: 'Системная', description: 'Следует настройкам устройства', icon: Monitor },
    { value: 'light', label: 'Светлая', description: 'Светлый фон и контрастный текст', icon: Sun },
    { value: 'dark', label: 'Тёмная', description: 'Тёмный фон и светлый текст', icon: Moon },
  ] satisfies { value: ThemePreference; label: string; description: string; icon: typeof Sun }[];
</script>

<Card class="p-4 sm:p-6">
  <fieldset class="min-w-0">
    <legend class="text-base font-semibold">Цветовая тема</legend>
    <p class="mt-1 text-sm text-muted-foreground">
      Настройка применяется сразу и сохраняется в этом браузере, если хранилище доступно.
    </p>
    <div class="mt-4 grid gap-3 md:grid-cols-3">
      {#each options as option (option.value)}
        {@const Icon = option.icon}
        <label
          class="flex min-w-0 cursor-pointer items-start gap-3 rounded-xl border border-border p-3 motion-safe:transition-colors motion-safe:duration-100 hover:bg-accent/50 has-[:checked]:border-primary has-[:checked]:bg-primary/5"
        >
          <input
            type="radio"
            name="workspace-theme"
            value={option.value}
            checked={theme.preference === option.value}
            onchange={() => theme.setPreference(option.value)}
            class="mt-1 size-4 shrink-0 accent-primary"
          />
          <Icon size={20} class="shrink-0 text-muted-foreground" aria-hidden="true" />
          <span class="min-w-0">
            <span class="block text-sm font-semibold">{option.label}</span>
            <span class="mt-1 block text-xs leading-5 text-muted-foreground">{option.description}</span>
          </span>
        </label>
      {/each}
    </div>
    <p class="mt-4 text-xs text-muted-foreground" aria-live="polite">
      Активная тема: {theme.effective === 'dark' ? 'тёмная' : 'светлая'}.
    </p>
  </fieldset>
</Card>
