<script lang="ts">
  import type { Snippet } from 'svelte';
  import { cn } from '$lib/utils';

  let { children, class: className = '' }: { children?: Snippet; class?: string } = $props();
</script>

<section
  class={cn('rounded-2xl border border-border bg-card text-card-foreground shadow-sm', className)}
>
  {@render children?.()}
</section>
