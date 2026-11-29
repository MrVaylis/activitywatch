<script lang="ts">
  import { onMount, type Snippet } from 'svelte';
  import { page } from '$app/state';
  import { Activity, Command, Menu, Moon, PanelLeftClose, Sun } from '@lucide/svelte';
  import { navigationGroups } from '$lib/navigation';
  import { resolveLegacyRoute } from '$lib/navigation/legacy-routes';
  import Button from '$lib/components/ui/button.svelte';
  import Badge from '$lib/components/ui/badge.svelte';

  let { children }: { children: Snippet } = $props();
  let mobileOpen = $state(false);
  let theme = $state<'light' | 'dark'>('light');
  let pathname = $derived(page.url.pathname);
  let currentRoute = $derived(resolveLegacyRoute(pathname));

  onMount(() => {
    theme = localStorage.getItem('aw-webui-theme') === 'dark' ? 'dark' : 'light';
    document.documentElement.classList.toggle('dark', theme === 'dark');
  });

  function toggleTheme(): void {
    theme = theme === 'dark' ? 'light' : 'dark';
    localStorage.setItem('aw-webui-theme', theme);
    document.documentElement.classList.toggle('dark', theme === 'dark');
  }

  function isActive(href: string): boolean {
    const basePath = href.startsWith('/activity/') ? '/activity' : href;
    if (basePath === '/settings')
      return pathname === '/settings' || pathname.startsWith('/settings/');
    return pathname === basePath || pathname.startsWith(`${basePath}/`);
  }
</script>

<div class="min-h-screen bg-background">
  {#if mobileOpen}
    <button
      class="fixed inset-0 z-40 bg-slate-950/45 backdrop-blur-[2px] lg:hidden"
      aria-label="Закрыть меню"
      onclick={() => (mobileOpen = false)}
    ></button>
  {/if}

  <aside
    class="fixed inset-y-0 left-0 z-50 flex w-[264px] flex-col border-r border-border bg-card transition-transform duration-200 lg:translate-x-0"
    class:translate-x-0={mobileOpen}
    class:-translate-x-full={!mobileOpen}
  >
    <div class="flex h-[76px] items-center justify-between border-b border-border px-5">
      <a href="/home" class="flex items-center gap-3" onclick={() => (mobileOpen = false)}>
        <span
          class="flex size-10 items-center justify-center rounded-xl bg-primary text-primary-foreground shadow-sm"
        >
          <Activity size={21} strokeWidth={2.3} />
        </span>
        <span class="flex flex-col leading-tight">
          <span class="text-[15px] font-bold tracking-tight">ActivityWatch</span>
          <span
            class="mt-1 text-[10px] font-medium uppercase tracking-[0.16em] text-muted-foreground"
            >Local workspace</span
          >
        </span>
      </a>
      <Button
        variant="ghost"
        size="icon"
        class="lg:hidden"
        aria-label="Закрыть меню"
        onclick={() => (mobileOpen = false)}
      >
        <PanelLeftClose size={17} />
      </Button>
    </div>

    <div class="border-b border-border px-4 py-4">
      <div
        class="flex items-center justify-between rounded-xl border border-border bg-background px-3 py-2.5"
      >
        <div class="flex min-w-0 items-center gap-2.5">
          <span class="size-2 rounded-full bg-emerald-500"></span>
          <span class="truncate text-xs font-medium">Synthetic profile</span>
        </div>
      </div>
      <div class="mt-2 flex items-center gap-2 px-1 text-[10px] text-muted-foreground">
        <Badge variant="success">LOCAL</Badge>
        <span>Только тестовые данные</span>
      </div>
    </div>

    <nav class="min-h-0 flex-1 space-y-6 overflow-y-auto px-3 py-5" aria-label="Основная навигация">
      {#each navigationGroups as group}
        <div>
          <p
            class="mb-2 px-3 text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground"
          >
            {group.label}
          </p>
          <div class="space-y-1">
            {#each group.items as item}
              {@const Icon = item.icon}
              <a
                href={item.href}
                aria-current={isActive(item.href) ? 'page' : undefined}
                class="group flex h-10 items-center gap-3 rounded-lg px-3 text-[13px] font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                class:bg-accent={isActive(item.href)}
                class:text-foreground={isActive(item.href)}
                class:shadow-sm={isActive(item.href)}
                onclick={() => (mobileOpen = false)}
              >
                <Icon size={17} strokeWidth={1.8} class="shrink-0" />
                <span class="truncate">{item.label}</span>
                {#if isActive(item.href)}
                  <span class="ml-auto h-5 w-0.5 rounded-full bg-primary"></span>
                {/if}
              </a>
            {/each}
          </div>
        </div>
      {/each}
    </nav>

    <div class="border-t border-border p-4">
      <div class="rounded-xl bg-muted/70 p-3">
        <div class="flex items-center gap-2 text-xs font-semibold">
          <Command size={14} class="text-primary" />
          Migration workspace
        </div>
        <p class="mt-1.5 text-[11px] leading-relaxed text-muted-foreground">
          M6 scaffold · визуальная приёмка отдельно
        </p>
      </div>
    </div>
  </aside>

  <div class="min-h-screen lg:pl-[264px]">
    <header
      class="sticky top-0 z-30 flex h-[76px] items-center justify-between border-b border-border bg-background/90 px-4 backdrop-blur-xl sm:px-7"
    >
      <div class="flex min-w-0 items-center gap-3">
        <Button
          variant="ghost"
          size="icon"
          class="lg:hidden"
          aria-label="Открыть меню"
          onclick={() => (mobileOpen = true)}
        >
          <Menu size={19} />
        </Button>
        <div class="min-w-0">
          <div class="flex items-center gap-2 text-[11px] text-muted-foreground">
            <span>Workspace</span>
            <span>/</span>
            <span class="truncate text-foreground">{currentRoute.title}</span>
          </div>
          <p class="mt-1 truncate text-[12px] text-muted-foreground">
            Локальная аналитика активности
          </p>
        </div>
      </div>
      <div class="flex shrink-0 items-center gap-2 sm:gap-3">
        <Badge variant="outline" class="hidden sm:inline-flex">SYNTHETIC DATA</Badge>
        <Button variant="ghost" size="icon" aria-label="Переключить тему" onclick={toggleTheme}>
          {#if theme === 'dark'}
            <Sun size={17} />
          {:else}
            <Moon size={17} />
          {/if}
        </Button>
        <div
          class="hidden size-8 items-center justify-center rounded-full border border-border bg-card text-[11px] font-semibold sm:flex"
        >
          AW
        </div>
      </div>
    </header>

    <main class="mx-auto w-full max-w-[1440px] px-4 py-7 sm:px-7 sm:py-9">
      {@render children()}
    </main>
  </div>
</div>
