<script lang="ts">
  import type { Snippet } from 'svelte';
  import '../app.css';
  import { researchEdition } from '#lib/activity/research.ts';
  import AppShell from '#lib/components/app-shell.svelte';
  import Badge from '#lib/components/ui/badge.svelte';

  let { children }: { children: Snippet } = $props();
</script>

<svelte:head>
  <title>ActivityWatch · Local workspace</title>
  <meta name="description" content="Локальный интерфейс ActivityWatch" />
</svelte:head>

<AppShell>
  {#if researchEdition}
    <div class="mb-4">
      <Badge>Research Edition</Badge>
    </div>
  {/if}
  {@render children()}
</AppShell>
