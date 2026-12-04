<script lang="ts">
  import type { Snippet } from 'svelte';
  import type { HTMLAttributes } from 'svelte/elements';
  import { cn } from '#lib/utils.ts';

  let {
    children,
    class: className = '',
    ...rest
  }: HTMLAttributes<HTMLElement> & { children?: Snippet } = $props();
</script>

<section
  class={cn('min-w-0 rounded-2xl border border-border bg-card text-card-foreground shadow-sm', className)}
  {...rest}
>
  {@render children?.()}
</section>
