<script lang="ts">
	import { tick } from 'svelte';
	import { provenanceGraph } from '../provenance.ts';
	import Mark from '../../Mark.svelte';
	import { kindWord, label } from '../../marks.ts';
	import { resultStrip } from '../calls.ts';
	import { timeline, timelineLetters, type TimelineNode } from '../timeline.ts';
	import { timeLabel } from '../youandme.ts';
	import type { Call, Letter, Thread, Wish } from '../types.ts';
	import TimelineActions from './TimelineActions.svelte';
	import TraceLines from './TraceLines.svelte';
	import { gutterWidth, TimelineTrace } from './timelineTrace.svelte.ts';
	import Ref from './Ref.svelte';
	import ResultStrip from './ResultStrip.svelte';
	import { board } from './board.svelte.ts';
	import { wishRowsTitle } from '../needs.ts';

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
	// a wish's requirement rows ride on the board's wish, whatever shape the timeline was handed
	const needsOf = $derived(
		new Map((b.model?.wishes ?? []).filter((w) => w.needs?.total).map((w) => [w.wish, w]))
	);
	const b = board();
	const known = $derived(timelineLetters(wishes, letters, b.model?.byId ?? new Map()));
	const nodes = $derived(timeline(t, wishes, known, calls, b.pending));

	let list = $state<HTMLOListElement>();
	const graph = $derived(
		provenance
			? provenanceGraph(
					nodes.filter((n): n is TimelineNode => 'mark' in n),
					wishes
				)
			: {}
	);
	const trace = new TimelineTrace(() => graph);
	const trail = $derived(trace.trail);
	$effect(() => {
		const request = b.activeVerdictTrace;
		if (!provenance || !(b.wide || b.phone) || request?.thread !== t.id) return;
		trace.selected = request.item;
		let current = true;
		void tick().then(() => {
			if (!current) return;
			list
				?.querySelector(`[data-trace-node="${CSS.escape(request.item)}"]`)
				?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
		});
		return () => {
			current = false;
		};
	});
	function clearTrace(event: KeyboardEvent) {
		if (
			event.key !== 'Escape' ||
			event.defaultPrevented ||
			!trail ||
			!list?.getClientRects().length ||
			(event.target instanceof Element &&
				event.target.closest(
					'input, textarea, select, [contenteditable], dialog, .write-page, [role="menu"]'
				))
		)
			return;
		trace.selected = null;
		event.preventDefault();
	}

	$effect(() => {
		const element = list;
		if (!provenance || !element) return;
		// Keep text selectable and let disclosures, links and action buttons handle their own clicks.
		const pickRow = (event: MouseEvent) => {
			if (!(event.target instanceof Element) || event.target.closest('button, a, summary')) return;
			const row = event.target.closest<HTMLElement>('[data-trace-node]');
			const id = row?.dataset.traceNode;
			if (id && !element.ownerDocument.getSelection()?.toString()) {
				trace.toggle(id);
				row.querySelector<HTMLButtonElement>('.trace-mark')?.focus({ preventScroll: true });
			}
		};
		element.addEventListener('click', pickRow);
		return () => element.removeEventListener('click', pickRow);
	});
</script>

<svelte:document onkeydown={clearTrace} />

<ol
	class="timeline"
	class:traceable={provenance}
	style:padding-left={trace.hasLinks ? gutterWidth + 'px' : undefined}
	bind:this={list}
	aria-label="Thread history"
>
	{#if trail?.edges.length}<TraceLines {list} edges={trail.edges} />{/if}
	{#each nodes as n (n.id)}
		{#if 'news' in n}
			<li class="news" class:trace-dim={!!trail}>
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
				class:trace-selected={trail && trace.selected === n.id}
				class:trace-dim={trail && !trail.visible.has(n.id)}
				data-trace-node={provenance ? n.id : undefined}
				data-letter={n.letter?.id}
				data-wish={n.wish}
				data-item={n.item}
			>
				{#if provenance}
					<button
						type="button"
						class="trace-mark"
						aria-label={'Trace ' +
							kindWord(n.mark.kind) +
							': ' +
							(n.line.split('\n')[0].slice(0, 100) || 'Attachment')}
						aria-pressed={trace.selected === n.id}
						aria-expanded={b.phone && n.letter ? trace.selected === n.id : undefined}
						onclick={() => trace.toggle(n.id)}><Mark m={n.mark} /></button
					>
				{:else}<Mark m={n.mark} />{/if}
				<div class="node">
					<div class="meta">
						<span
							>{n.mark.kind === 'ask' && n.mark.state === 'done'
								? 'ask answered'
								: n.mark.kind === 'verdict'
									? label(n.mark)
									: kindWord(n.mark.kind)}</span
						>
						{#if n.mark.kind === 'wish' && n.wish && needsOf.get(n.wish)}
							{@const w = needsOf.get(n.wish)!}
							<span class="outline-rows" title={wishRowsTitle(w)}
								>rows {w.needs!.met}/{w.needs!.total}</span
							>
						{/if}
						{#if n.at}<time datetime={n.at}>{timeLabel(n.at, b.now)}</time>{/if}
					</div>
					{#if b.phone && n.letter}
						<p class="phone-letter">{n.line || 'Attachment'}</p>
						{#if trace.selected === n.id}
							<div class="expanded-letter">
								<p>{n.line || 'Attachment'}</p>
								<small>{n.letter.id}</small>
							</div>
						{/if}
					{:else if n.letter && (n.line.length > 200 || n.line.split('\n').length > 3)}
						<details>
							<summary>{n.line.split('\n')[0].slice(0, 100)}…</summary>
							<p>{n.line}</p>
						</details>
					{:else}<p>{n.line || (n.letter ? 'Attachment' : '')}</p>{/if}
					{#if n.result?.not_yet?.length}
						{@const left = n.result.not_yet}
						<p class="not-yet">
							{`leaves row${left.length > 1 ? 's' : ''} ${left.join(', ')} for later`}
						</p>
					{/if}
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
					{#if n.call}<TimelineActions call={n.call} />{/if}
				</div>
			</li>
		{/if}
	{/each}
</ol>

<style>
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
	.trace-dim {
		opacity: 0.55;
	}
	.traceable .thread-node {
		cursor: pointer;
	}
	.traceable .thread-node:hover,
	.traceable .thread-node:focus-within {
		opacity: 1;
	}
	.traceable .thread-node:hover .trace-mark,
	.trace-mark:focus-visible {
		outline: 1px solid var(--h);
		outline-offset: 2px;
	}
	.traceable .thread-node:hover .node {
		outline: 1px solid var(--h);
	}
	.timeline {
		position: relative;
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
	.phone-letter {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 6;
		line-clamp: 6;
		overflow: hidden;
	}
	.node:has(.expanded-letter) {
		position: relative;
		z-index: 1;
	}
	.expanded-letter {
		position: absolute;
		inset: calc(100% - 1px) -1px auto -2px;
		max-height: 36vh;
		overflow: auto;
		background: white;
		border: 1px solid #ddd;
		padding: 6px 8px;
		overflow-wrap: anywhere;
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
