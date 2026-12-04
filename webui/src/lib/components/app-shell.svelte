<script lang="ts">
  import { onMount, setContext, tick, type Snippet } from 'svelte';
  import { afterNavigate } from '$app/navigation';
  import { asset } from '$app/paths';
  import { page } from '$app/state';
  import { Command, Menu, Moon, PanelLeftClose, Sun } from '@lucide/svelte';
  import { navigationGroups } from '#lib/navigation.ts';
  import { resolveLegacyRoute } from '#lib/navigation/legacy-routes.ts';
  import Button from '#lib/components/ui/button.svelte';
  import Badge from '#lib/components/ui/badge.svelte';
  import {
    parseThemePreference,
    resolveTheme,
    themeContextKey,
    themeStorageKey,
    type ThemePreference,
    type ThemeSettings,
  } from '#lib/theme.ts';

  let { children }: { children: Snippet } = $props();
  let mobileOpen = $state(false);
  let navigationPanel: HTMLDivElement;
  let themePreference = $state<ThemePreference>('system');
  let systemDark = $state(false);
  let theme = $derived(resolveTheme(themePreference, systemDark));
  let pathname = $derived(page.url.pathname);
  let currentRoute = $derived(resolveLegacyRoute(pathname));

  afterNavigate(() => {
    if (mobileOpen) void closeMobileMenu();
  });

  setContext<ThemeSettings>(themeContextKey, {
    get preference() {
      return themePreference;
    },
    get effective() {
      return theme;
    },
    setPreference: setThemePreference,
  });

  onMount(() => {
    const system = window.matchMedia('(prefers-color-scheme: dark)');
    systemDark = system.matches;
    try {
      themePreference = parseThemePreference(localStorage.getItem(themeStorageKey));
    } catch {
      themePreference = 'system';
    }
    applyTheme();
    function updateSystem(event: MediaQueryListEvent): void {
      systemDark = event.matches;
      applyTheme();
    }
    function updateStoredTheme(event: StorageEvent): void {
      if (event.key !== themeStorageKey && event.key !== null) return;
      try {
        if (event.storageArea !== localStorage) return;
      } catch {
        return;
      }
      themePreference = parseThemePreference(event.newValue);
      applyTheme();
    }
    system.addEventListener('change', updateSystem);
    window.addEventListener('storage', updateStoredTheme);

    const desktop = window.matchMedia('(min-width: 64rem)');
    function closeOnDesktop(event: MediaQueryListEvent): void {
      if (!event.matches || !mobileOpen) return;
      mobileOpen = false;
      if (document.activeElement?.id === 'workspace-menu-close') {
        navigationPanel.querySelector<HTMLElement>('a[href]')?.focus();
      }
    }
    desktop.addEventListener('change', closeOnDesktop);
    return () => {
      desktop.removeEventListener('change', closeOnDesktop);
      system.removeEventListener('change', updateSystem);
      window.removeEventListener('storage', updateStoredTheme);
    };
  });

  async function openMobileMenu(): Promise<void> {
    mobileOpen = true;
    await tick();
    document.getElementById('workspace-menu-close')?.focus();
  }

  async function closeMobileMenu(): Promise<void> {
    if (!mobileOpen) return;
    mobileOpen = false;
    await tick();
    document.getElementById('workspace-menu-toggle')?.focus();
  }

  function closeOnCurrentLink(event: MouseEvent): void {
    if (!mobileOpen || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.currentTarget as HTMLAnchorElement;
    if (link.pathname === page.url.pathname && link.search === page.url.search && link.hash === page.url.hash) {
      void closeMobileMenu();
    }
  }

  function handleMenuKeydown(event: KeyboardEvent): void {
    if (!mobileOpen) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      void closeMobileMenu();
    } else if (event.key === 'Tab') {
      const controls = navigationPanel.querySelectorAll<HTMLElement>('a[href], button:not([disabled])');
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    }
  }

  function applyTheme(): void {
    const dark = resolveTheme(themePreference, systemDark) === 'dark';
    document.documentElement.classList.toggle('dark', dark);
    document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')?.setAttribute(
      'content',
      dark ? '#111827' : '#f4f6fa',
    );
  }

  function setThemePreference(preference: ThemePreference): void {
    themePreference = preference;
    try {
      localStorage.setItem(themeStorageKey, preference);
    } catch {
      // Выбранный режим продолжает работать в текущей вкладке.
    }
    applyTheme();
  }

  function toggleTheme(): void {
    setThemePreference(theme === 'dark' ? 'light' : 'dark');
  }

  function isActive(href: string): boolean {
    const basePath = href.startsWith('/activity/') ? '/activity' : href;
    if (basePath === '/settings')
      return pathname === '/settings' || pathname.startsWith('/settings/');
    return pathname === basePath || pathname.startsWith(`${basePath}/`);
  }
</script>

<svelte:window onkeydown={handleMenuKeydown} />

<div class="min-h-screen bg-background">
  {#if mobileOpen}
    <button
      class="fixed inset-0 z-40 bg-slate-950/45 backdrop-blur-[2px] lg:hidden"
      aria-label="Закрыть меню"
      tabindex={-1}
      onclick={closeMobileMenu}
    ></button>
  {/if}

  <div
    bind:this={navigationPanel}
    id="workspace-navigation"
    role={mobileOpen ? 'dialog' : 'complementary'}
    aria-label="Навигация"
    aria-modal={mobileOpen ? true : undefined}
    class="fixed inset-y-0 left-0 z-50 flex w-[264px] max-w-full flex-col border-r border-border bg-card lg:visible lg:translate-x-0"
    class:invisible={!mobileOpen}
    class:translate-x-0={mobileOpen}
    class:-translate-x-full={!mobileOpen}
  >
    <div
      class="flex h-[76px] shrink-0 items-center justify-between gap-1 border-b border-border px-3 lg:px-5"
    >
      <a href="/home" class="flex min-w-0 items-center gap-2 lg:gap-3" onclick={closeOnCurrentLink}>
        <img src={asset('favicon.svg')} alt="" width="40" height="40" class="size-10 shrink-0" />
        <span class="flex flex-col leading-tight">
          <span class="text-[15px] font-bold tracking-tight">ActivityWatch</span>
          <span
            class="mt-1 text-[10px] font-medium uppercase tracking-[0.16em] text-muted-foreground"
            >Local workspace</span
          >
        </span>
      </a>
      <Button
        id="workspace-menu-close"
        variant="ghost"
        size="icon"
        class="lg:hidden"
        aria-label="Закрыть меню"
        onclick={closeMobileMenu}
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
                onclick={closeOnCurrentLink}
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
  </div>

  <div class="min-h-screen lg:pl-[264px]" inert={mobileOpen}>
    <header
      class="sticky top-0 z-30 flex h-16 items-center justify-between gap-2 border-b border-border bg-background/90 px-3 backdrop-blur-xl sm:h-[76px] sm:px-7"
    >
      <div class="flex min-w-0 items-center gap-3">
        <Button
          id="workspace-menu-toggle"
          variant="ghost"
          size="icon"
          class="lg:hidden"
          aria-label="Открыть меню"
          aria-expanded={mobileOpen}
          aria-controls="workspace-navigation"
          onclick={openMobileMenu}
        >
          <Menu size={19} />
        </Button>
        <div class="min-w-0">
          <div class="flex items-center gap-2 text-xs text-muted-foreground">
            <span class="hidden sm:inline">Workspace</span>
            <span class="hidden sm:inline">/</span>
            <span class="truncate font-semibold text-foreground sm:font-medium">{currentRoute.title}</span>
          </div>
          <p class="mt-1 truncate text-[11px] text-muted-foreground sm:text-xs">
            <span class="sm:hidden">Локальная аналитика</span>
            <span class="hidden sm:inline">Локальная аналитика активности</span>
          </p>
        </div>
      </div>
      <div class="flex shrink-0 items-center gap-2 sm:gap-3">
        <Badge variant="outline" class="hidden sm:inline-flex">SYNTHETIC DATA</Badge>
        <Button
          variant="ghost"
          size="icon"
          aria-label="Переключить тему"
          aria-pressed={theme === 'dark'}
          onclick={toggleTheme}
        >
          {#if theme === 'dark'}
            <Sun size={17} />
          {:else}
            <Moon size={17} />
          {/if}
        </Button>
        <img src={asset('favicon.svg')} alt="" width="32" height="32" class="hidden size-8 sm:block" />
      </div>
    </header>

    <main class="mx-auto w-full min-w-0 max-w-[1440px] px-4 py-5 [overflow-wrap:anywhere] sm:px-7 sm:py-9">
      {@render children()}
    </main>
  </div>
</div>
