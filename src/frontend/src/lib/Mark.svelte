<script lang="ts">
	// One mark of the board's table (marks.ts), drawn as a small shape: shape is the kind, fill how far along it is,
	// colour whose turn it is. The board's font has no ✉, ✎ or half-filled triangle, so no mark is a character here.
	import { label, mark, type MarkRef } from './marks.ts';

	let { m, title }: { m: MarkRef; title?: string } = $props();
	const d = $derived(mark(m.kind, m.state as never));
	let tip = $state<{ x: number; y: number } | null>(null);
	let hold: ReturnType<typeof setTimeout> | undefined;
	let expiry: ReturnType<typeof setTimeout> | undefined;
	let consumed = false;

	function release() {
		clearTimeout(hold);
		clearTimeout(expiry);
		tip = null;
	}

	function press(event: PointerEvent) {
		release();
		consumed = false;
		if (event.pointerType !== 'touch') return;
		const x = Math.max(8, Math.min(event.clientX, window.innerWidth - 220));
		const y = Math.max(8, event.clientY - 48);
		hold = setTimeout(() => {
			consumed = true;
			tip = { x, y };
			expiry = setTimeout(release, 2400);
		}, 500);
	}

	$effect(() => release);
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
<svg
	onpointerdown={press}
	onpointerup={release}
	onpointercancel={release}
	onpointerleave={release}
	oncontextmenu={(e) => {
		if (consumed) e.preventDefault();
	}}
	onclick={(e) => {
		if (consumed) {
			e.stopPropagation();
			consumed = false;
		}
	}}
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

{#if tip}
	<span role="tooltip" class="mark-tip" style:left={tip.x + 'px'} style:top={tip.y + 'px'}
		>{label(m)}</span
	>
{/if}

<style>
	.mark-tip {
		position: fixed;
		z-index: 30;
		pointer-events: none;
		padding: 6px 9px;
		background: #171717;
		color: white;
		border-radius: 4px;
		font:
			12px/1.4 system-ui,
			sans-serif;
		max-width: 210px;
		white-space: normal;
	}
	.mark {
		display: inline-block;
		flex: none;
		vertical-align: -0.125em;
		overflow: visible;
	}
</style>
