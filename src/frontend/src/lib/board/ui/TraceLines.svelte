<script lang="ts">
	import { tick } from 'svelte';
	import type { provenanceTrail } from '../provenance.ts';
	import { gutterWidth } from './timelineTrace.svelte.ts';
	import { AMBER, band, LINE, LINE_GLINT_A, LINE_GLINT_B, N } from '../dither.ts';

	let {
		list,
		edges,
		tag = 'li',
		glow = false
	}: {
		list: HTMLElement | undefined;
		edges: ReturnType<typeof provenanceTrail>['edges'];
		tag?: 'li' | 'div';
		// his conversation's lines (wish-glow): a dithered amber stroke, with two glint layers over it
		glow?: boolean;
	} = $props();
	const uid = $props.id();
	const layers = [
		{ name: 'texture', cells: band(N, ...LINE) },
		{ name: 'glint-a', cells: band(N, ...LINE_GLINT_A) },
		{ name: 'glint-b', cells: band(N, ...LINE_GLINT_B) }
	];
	// on the pixel grid, so the dither's cells meet the stroke whole
	const px = (n: number) => (glow ? Math.round(n) : n);
	let paths = $state.raw<{ to: string; d: string; ancestor: boolean; split: boolean }[]>([]);
	let width = $state(gutterWidth + 2);
	$effect(() => {
		const element = list;
		const links = edges;
		if (!element || !links.length) {
			paths = [];
			return;
		}
		let current = true;
		let observer: ResizeObserver | undefined;
		void tick().then(() => {
			if (!current) return;
			const rows = Array.from(element.querySelectorAll<HTMLElement>('[data-trace-node]'));
			const update = () => {
				const box = element.getBoundingClientRect();
				// a row of the pinned wish is reached inside the box, on its own left edge (12832); a letter
				// scrolled up under the pin is out of sight, and draws no line into the box
				const pin =
					element.querySelector('.wish-tops')?.getBoundingClientRect().bottom ?? -Infinity;
				const at = new Map(
					rows.map((row) => {
						const anchor = row.querySelector('.trace-mark') ?? row;
						const bounds = anchor.getBoundingClientRect();
						const inWish = !!row.closest('.wish-tops');
						// a row scrolled out of the wish's own body is out of sight too
						const body = inWish ? row.closest('.wish-body')?.getBoundingClientRect() : undefined;
						const clipped = !!body && (bounds.bottom <= body.top || bounds.top >= body.bottom);
						return [
							row.dataset.traceNode,
							{
								y: bounds.top - box.top + Math.min(bounds.height, 24) / 2,
								x: inWish ? row.getBoundingClientRect().left - box.left : gutterWidth,
								hidden: inWish ? clipped : bounds.bottom <= pin,
								inWish
							}
						];
					})
				);
				const active: number[] = [];
				// lines between the wish and the timeline that start at one pick share a lane: one trunk, branching at each end
				const trunk: Record<string, number> = {};
				paths = links
					.map((edge) => ({ ...edge, a: at.get(edge.from), b: at.get(edge.to) }))
					.filter((edge) => edge.a && edge.b && !edge.a.hidden && !edge.b.hidden)
					.map((edge) => ({ ...edge, start: edge.a!.y, end: edge.b!.y }))
					.sort((a, b) => Math.min(a.start, a.end) - Math.min(b.start, b.end))
					.map((edge) => {
						const low = Math.min(edge.start, edge.end);
						const key = edge.a!.inWish !== edge.b!.inWish ? edge.from : undefined;
						const shared = key === undefined ? undefined : trunk[key];
						const lane = shared ?? active.findIndex((end) => end <= low);
						const index = lane < 0 ? active.length : lane;
						active[index] = Math.max(active[index] ?? 0, edge.start, edge.end);
						if (key !== undefined) trunk[key] = index;
						const x = Math.max(2, gutterWidth - 6 - index * 5);
						return {
							...edge,
							d: `M ${px(edge.a!.x)} ${px(edge.start)} H ${x} V ${px(edge.end)} H ${px(edge.b!.x)}`
						};
					});
				width =
					Math.max(gutterWidth, ...[...at.values()].filter((n) => !n.hidden).map((n) => n.x)) + 2;
			};
			observer = new ResizeObserver(update);
			observer.observe(element);
			for (const row of rows) observer.observe(row);
			// a row in the pinned wish moves against the letters as the pane scrolls: its line follows
			if (rows.some((row) => row.closest('.wish-tops'))) {
				scroller = element.closest<HTMLElement>('.messages') ?? undefined;
				scroller?.addEventListener('scroll', update, { passive: true });
				unscroll = () => scroller?.removeEventListener('scroll', update);
			}
			update();
		});
		let scroller: HTMLElement | undefined;
		let unscroll = () => {};
		return () => {
			current = false;
			observer?.disconnect();
			unscroll();
		};
	});
</script>

<svelte:element this={tag} class="trace-lines" class:glow aria-hidden="true">
	{#if glow}
		<!-- one svg per layer: an svg element can have a layer of its own, a path cannot, so only opacity moves -->
		{#each layers as layer (layer.name)}
			<svg {width} height="100%" class={layer.name}>
				<defs>
					<pattern
						id={uid + layer.name}
						width={N}
						height={N}
						patternUnits="userSpaceOnUse"
						shape-rendering="crispEdges"
					>
						{#each layer.cells as [x, y] (x + ',' + y)}<rect
								{x}
								{y}
								width="1"
								height="1"
								fill={AMBER}
							/>{/each}
					</pattern>
				</defs>
				{#each paths as path (path.to)}
					<path
						d={path.d}
						class:ancestor={path.ancestor}
						class:split={path.split}
						style:stroke={`url(#${uid + layer.name})`}
					/>
				{/each}
			</svg>
		{/each}
	{:else}
		<svg {width} height="100%">
			{#each paths as path (path.to)}
				<path d={path.d} class:ancestor={path.ancestor} class:split={path.split} />
			{/each}
		</svg>
	{/if}
</svelte:element>

<style>
	.trace-lines {
		position: absolute;
		inset: 0 auto 0 0;
		pointer-events: none;
		/* over the pinned wish, whose rows its lines reach */
		z-index: 4;
	}
	path {
		stroke: #83917e;
		stroke-width: 2;
		fill: none;
	}
	.ancestor {
		stroke: #7d8c99;
		stroke-width: 3;
	}
	.split {
		stroke-dasharray: 2 5;
		stroke-linecap: round;
	}
	.glow svg {
		position: absolute;
		inset: 0 auto 0 0;
	}
	.glow path {
		stroke-linecap: square;
	}
	.glow .split {
		stroke-dasharray: 2 4;
		stroke-linecap: butt;
	}
	.glow .glint-a,
	.glow .glint-b {
		opacity: 0;
		will-change: opacity;
		animation: glint 4.7s ease-in-out infinite;
	}
	.glow .glint-b {
		animation-duration: 6.3s;
		animation-delay: -2.9s;
	}
	@keyframes glint {
		0%,
		100% {
			opacity: 0;
		}
		50% {
			opacity: 0.9;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.glow .glint-a,
		.glow .glint-b {
			animation: none;
			opacity: 0.5;
		}
	}
</style>
