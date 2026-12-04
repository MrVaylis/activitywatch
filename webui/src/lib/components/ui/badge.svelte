<script lang="ts">
  import type { Snippet } from 'svelte';
  import { cn } from '#lib/utils.ts';

  type Variant = 'default' | 'muted' | 'outline' | 'success';
  let {
    children,
    variant = 'default',
    class: className = '',
  }: { children?: Snippet; variant?: Variant; class?: string } = $props();

  const variants: Record<Variant, string> = {
    default: 'border-transparent bg-primary/10 text-primary',
    muted: 'border-transparent bg-muted text-muted-foreground',
    outline: 'border-border bg-transparent text-muted-foreground',
    success: 'border-transparent bg-emerald-500/10 text-emerald-600 dark:text-emerald-400',
  };
</script>

<span
  class={cn(
    'inline-flex items-center rounded-full border px-2.5 py-1 text-[11px] font-semibold tracking-wide',
    variants[variant],
    className,
  )}
>
  {@render children?.()}
</span>
