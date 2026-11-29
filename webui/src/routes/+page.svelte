<script lang="ts">
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';

  onMount(() => {
    const savedLandingPage = localStorage.getItem('landingpage');
    const target =
      savedLandingPage?.startsWith('/') && !savedLandingPage.startsWith('//')
        ? savedLandingPage
        : '/home';
    void goto(target, { replaceState: true });
  });
</script>

<div class="mx-auto max-w-xl rounded-2xl border border-border bg-card p-8 text-center shadow-sm">
  <p class="text-sm font-medium text-muted-foreground">ActivityWatch</p>
  <h1 class="mt-2 text-xl font-semibold">Открываем рабочее пространство</h1>
  <p class="mt-2 text-sm text-muted-foreground">Переход к сохранённой стартовой странице</p>
</div>
