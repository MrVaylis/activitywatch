<script lang="ts">
  import type { Snippet } from 'svelte';
  import '$lib/../app.css';
  import AppShell from '$lib/components/app-shell.svelte';

  let { children }: { children: Snippet } = $props();
</script>

<svelte:head>
  <title>ActivityWatch · Local workspace</title>
  <meta name="description" content="Локальный интерфейс ActivityWatch на синтетических данных" />
</svelte:head>

<AppShell>
  {@render children()}
</AppShell>
