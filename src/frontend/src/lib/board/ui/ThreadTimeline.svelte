<script lang="ts">
	import { tick } from 'svelte';
	import { provenanceGraph, provenanceTrail } from '../provenance.ts';
	import Mark from '../../Mark.svelte';
	import { kindWord, label } from '../../marks.ts';
	import { resultStrip } from '../calls.ts';
	import { timeline, timelineLetters, type TimelineNode } from '../timeline.ts';
	import { timeLabel } from '../youandme.ts';
	import type { Call, Letter, Thread, Wish } from '../types.ts';
	import Ref from './Ref.svelte';
	import ResultStrip from './ResultStrip.svelte';
	import { board } from './board.svelte.ts';

	let {
		t,
		wishes,
		letters,
		calls,
		provenance = false
	}: {
		t: Thread;
		wishes: Wish[];
		letters: Letter[];
		calls: Call[];
		provenance?: boolean;
	} = $props();
	const b = board();
	const known = $derived(timelineLetters(wishes, letters, b.model?.byId ?? new Map()));
	const nodes = $derived(timeline(t, wishes, known, calls, b.pending));

	let selected = $state<string | null>(null);
	let list = $state<HTMLOListElement>();
	let paths = $state.raw<{ d: string; ancestor: boolean; split: boolean }[]>([]);
	const graph = $derived(
		provenance
			? provenanceGraph(
					nodes.filter((n): n is TimelineNode => 'mark' in n),
					wishes
				)
			: {}
	);
	const trail = $derived(selected && graph[selected] ? provenanceTrail(graph, selected) : null);
	const shown = $derived(trail ? nodes.filter((n) => trail.visible.has(n.id)) : nodes);

	async function trace(id: string | null) {
		selected = id === selected ? null : id;
		await tick();
		if (selected) list?.parentElement?.scrollTo(0, 0);
	}

	$effect(() => {
		const element = list;
		const edges = trail?.edges;
		if (!element || !edges) return;
		let current = true;
		let observer: ResizeObserver | undefined;
		void tick().then(() => {
			if (!current) return;
			const rows = Array.from(element.querySelectorAll<HTMLElement>('[data-trace-node]'));
			const update = () => {
				const y = new Map(rows.map((row) => [row.dataset.traceNode, row.offsetTop + 12]));
				const active: number[] = [];
				paths = edges
					.map((edge) => {
						const start = y.get(edge.from) ?? 0;
						const end = y.get(edge.to) ?? 0;
						return { ...edge, start, end };
					})
					.sort((a, b) => Math.min(a.start, a.end) - Math.min(b.start, b.end))
					.map((edge) => {
						const low = Math.min(edge.start, edge.end);
						const lane = active.findIndex((end) => end <= low);
						const index = lane < 0 ? active.length : lane;
						active[index] = Math.max(edge.start, edge.end);
						const x = Math.max(4, 40 - index * 7);
						return { ...edge, d: `M 52 ${edge.start} H ${x} V ${edge.end} H 52` };
					});
			};
			observer = new ResizeObserver(update);
			for (const row of rows) observer.observe(row);
			update();
		});
		return () => {
			current = false;
			observer?.disconnect();
		};
	});
</script>

{#if trail}<button type="button" class="all-items" onclick={() => trace(null)}
		>← All timeline items</button
	>{/if}
<ol class="timeline" class:tracing={!!trail} bind:this={list} aria-label="Thread history">
	{#if trail}
		<li class="trace-lines" aria-hidden="true">
			<svg width="54" height="100%">
				{#each paths as path}
					<path d={path.d} class:ancestor={path.ancestor} class:split={path.split} />
				{/each}
			</svg>
		</li>
	{/if}
	{#each shown as n (n.id)}
		{#if 'news' in n}
			<li class="news">
				<Mark m={{ kind: 'letter', state: 'loom' }} />
				<span>{n.line}</span>
				<time datetime={n.at}>{timeLabel(n.at, b.now)}</time>
			</li>
		{:else}
			{@const result = resultStrip(n.result, n.call?.kind === 'verdict' ? n.call : undefined)}
			<li
				class="thread-node"
				class:outline-wish={!!n.wish}
				class:highlight={b.highlight === (n.item ?? n.id)}
				class:trace-parent={trail?.parents.has(n.id)}
				class:trace-selected={selected === n.id}
				data-trace-node={provenance ? n.id : undefined}
				data-letter={n.letter?.id}
				data-wish={n.wish}
				data-item={n.item}
			>
				{#if provenance}
					<button
						type="button"
						class="trace-mark"
						aria-label={'Trace ' + kindWord(n.mark.kind)}
						aria-pressed={selected === n.id}
						onclick={() => trace(n.id)}><Mark m={n.mark} /></button
					>
				{:else}<Mark m={n.mark} />{/if}
				<div class="node">
					<div class="meta">
						{#if trail?.origin === n.id && n.letter}<strong>First linked letter ·</strong>{/if}
						<span
							>{n.mark.kind === 'ask' && n.mark.state === 'done'
								? 'ask answered'
								: n.mark.kind === 'verdict'
									? label(n.mark)
									: kindWord(n.mark.kind)}</span
						>
						{#if n.at}<time datetime={n.at}>{timeLabel(n.at, b.now)}</time>{/if}
					</div>
					{#if n.letter && (n.line.length > 200 || n.line.split('\n').length > 3)}
						<details>
							<summary>{n.line.split('\n')[0].slice(0, 100)}…</summary>
							<p>{n.line}</p>
						</details>
					{:else}<p>{n.line || (n.letter ? 'Attachment' : '')}</p>{/if}
					{#if result}
						{#if result.kind === 'link'}
							<ResultStrip strip={result} />
						{:else}
							<div class="timeline-result" data-result={result.kind}>
								<b>{result.label}</b>
								{#if result.kind === 'picture' && /^https?:/.test(result.ref)}
									<img src={result.ref} alt={result.detail || result.label} />
								{/if}
								<Ref ref={result.ref} />
							</div>
						{/if}
					{/if}
					{#if n.call}
						{@const call = n.call}
						<div class="actions">
							{#if call.kind === 'ask'}
								<button
									type="button"
									data-act="answer"
									onclick={() => b.startPhoneAnswer(call.wish)}>answer</button
								>
							{:else}
								<button
									type="button"
									data-act="agree"
									disabled={b.sending.has(call.wish)}
									onclick={() => b.answer(call.wish, 'agree', call.delivery_id)}>agree</button
								>
								<button
									type="button"
									data-act="correct"
									onclick={() => b.answer(call.wish, 'correct', call.delivery_id)}>correct</button
								>
							{/if}
						</div>
					{/if}
				</div>
			</li>
		{/if}
	{/each}
</ol>

<style>
	.timeline {
		position: relative;
	}
	.timeline.tracing {
		padding-left: 52px;
	}
	.trace-lines {
		position: absolute;
		inset: 0 auto 0 0;
		pointer-events: none;
	}
	.trace-lines path {
		stroke: var(--h);
		stroke-width: 2;
		fill: none;
	}
	.trace-lines .ancestor {
		stroke-width: 3;
	}
	.trace-lines .split {
		stroke-dasharray: 2 5;
		stroke-linecap: round;
	}
	.trace-mark {
		display: grid;
		place-items: center;
		padding: 3px 0;
		border: 0;
		background: none;
		color: inherit;
		cursor: pointer;
	}
	.trace-parent .node {
		background: color-mix(in srgb, var(--h), white 94%);
	}
	.trace-selected .node {
		background: color-mix(in srgb, var(--h), white 86%);
		outline: 1px solid var(--h);
	}
	.all-items {
		margin: 0 0 8px;
		color: var(--h);
		background: white;
		border: 1px solid currentColor;
		padding: 4px 8px;
		cursor: pointer;
	}

	.timeline {
		list-style: none;
		margin: 0;
		padding: 4px 0;
		display: grid;
		gap: 7px;
	}
	.thread-node {
		display: grid;
		grid-template-columns: 16px minmax(0, 1fr);
		gap: 8px;
		align-items: start;
		margin: 0;
	}
	.node {
		border: 1px solid #ddd;
		border-left: 2px solid var(--h);
		padding: 6px 8px;
		overflow-wrap: anywhere;
	}
	.meta,
	.news {
		display: flex;
		gap: 6px;
		align-items: baseline;
		color: #595959;
		font-size: 11px;
	}
	.news {
		border-bottom: 1px solid #ddd;
		padding: 2px 0;
	}
	time {
		margin-left: auto;
		white-space: nowrap;
	}
	p {
		margin: 3px 0 0;
		white-space: pre-wrap;
	}
	.actions {
		display: flex;
		gap: 6px;
		margin-top: 6px;
	}
	.actions button {
		padding: 5px 8px;
		border: 1px solid #aaa;
	}
	.timeline-result {
		display: grid;
		gap: 4px;
		margin-top: 6px;
		padding: 6px;
		border: 1px solid #ddd;
	}
	img {
		display: block;
		width: 100%;
		aspect-ratio: 16 / 9;
		max-height: 45vh;
		object-fit: contain;
	}
</style>
