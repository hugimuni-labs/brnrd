<script lang="ts">
	// One mark of the board's table (marks.ts), drawn as a small shape: shape is the kind, fill how far along it is,
	// colour whose turn it is. The board's font has no ✉, ✎ or half-filled triangle, so no mark is a character here.
	import { label, mark, type MarkRef } from './marks.ts';

	let { m, title }: { m: MarkRef; title?: string } = $props();
	const d = $derived(mark(m.kind, m.state as never));
</script>

<svg
	class="mark"
	data-kind={m.kind}
	data-state={m.state}
	viewBox="0 0 16 16"
	width="1em"
	height="1em"
	role="img"
	aria-label={title ?? label(m)}
	style:color={d.colour}
	><title>{title ?? label(m)}</title>{#each d.paths as p, i (i)}<path
			d={p.d}
			fill={p.paint === 'fill' ? 'currentColor' : 'none'}
			stroke={p.paint === 'knock' ? 'var(--mark-paper, #fff)' : 'currentColor'}
			stroke-width="1.4"
			stroke-linecap="round"
			stroke-linejoin="round"
		/>{/each}</svg
>

<style>
	.mark {
		display: inline-block;
		flex: none;
		vertical-align: -0.125em;
		overflow: visible;
	}
</style>
