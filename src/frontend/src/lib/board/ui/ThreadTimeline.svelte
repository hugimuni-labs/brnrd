<script lang="ts">
	import { tick } from 'svelte';
	import AskButtons from './AskButtons.svelte';
	import Thumbs from './Thumbs.svelte';
	import { historyLinks, historyTrail } from '../history.ts';
	import { provenanceGraph } from '../provenance.ts';
	import Mark from '../../Mark.svelte';
	import { kindWord, label } from '../../marks.ts';
	import { selfFileHref } from '../bead.ts';
	import { resultStrip } from '../calls.ts';
	import { timeline, timelineLetters, type TimelineNode } from '../timeline.ts';
	import { timeLabel } from '../youandme.ts';
	import type { Call, Letter, Thread, Wish } from '../types.ts';
	import TimelineActions from './TimelineActions.svelte';
	import TraceLines from './TraceLines.svelte';
	import { gutterWidth, TimelineTrace } from './timelineTrace.svelte.ts';
	import Ref from './Ref.svelte';
	import Fold from './Fold.svelte';
	import { foldBetween } from '../fold.ts';
	import { SvelteSet } from 'svelte/reactivity';
	import ResultStrip from './ResultStrip.svelte';
	import { board } from './board.svelte.ts';
	import {
		changeLine,
		leftFor,
		letterChanges,
		rowLetters,
		screenNumber,
		wishRowsTitle,
		type Pick
	} from '../needs.ts';
	import WishTop from './WishTop.svelte';
	import Linked from './Linked.svelte';
	import type { Need } from '../types.ts';

	let {
		t,
		wishes,
		letters,
		calls,
		provenance = false,
		desk = false,
		projectWishes,
		focus = null,
		oninspect,
		ontrace,
		onreply,
		onwrite,
		onoriginal
	}: {
		t: Thread;
		wishes: Wish[];
		letters: Letter[];
		calls: Call[];
		provenance?: boolean;
		desk?: boolean;
		projectWishes?: Wish[];
		focus?: string | null;
		oninspect?: (node: TimelineNode) => void;
		ontrace?: (id: string | null) => void;
		onreply?: (call: Call, thread: string) => void;
		onwrite?: () => void;
		onoriginal?: (l: Letter) => void;
	} = $props();
	const b = board();
	const dotted = (n: { letter?: { id: string } | null; call?: { wish: string } | null }) =>
		(!!n.letter && b.replying?.id === n.letter.id) ||
		(!!n.call && (b.answering === n.call.wish || b.armed === n.call.wish));
	// a wish's requirement rows ride on the board's wish, whatever shape the timeline was handed
	const available = $derived(projectWishes ?? b.model?.wishes ?? []);
	const needsOf = $derived(
		new Map(available.filter((w) => w.needs?.total).map((w) => [w.wish, w]))
	);
	const wishOf = $derived(new Map(available.map((w) => [w.wish, w])));
	// a handoff: a sub-wish handed to a thread, named by its thread and linked up to the parent wish it hangs from
	const handoffLabel = (h: { thread?: string }) => (h.thread ? `handoff → ${h.thread}` : 'handoff');
	const parentLine = (id: string) => {
		const line = wishOf.get(id)?.line.replace(/\s+/g, ' ').trim();
		return line ? (line.length > 60 ? line.slice(0, 59).trimEnd() + '…' : line) : id;
	};
	// what each letter changed on a wish: its rows, the rows it rewrote, a new headline (12798)
	const changes = $derived(letterChanges(available));
	// the thread's own wishes on top, always open as their rows (12809); never on the conversation
	const tops = $derived(
		t.id === 'inbox'
			? []
			: (t.opened_for ?? [])
					.map((o) => wishOf.get(o.wish))
					.filter(
						(w): w is Wish =>
							!!w && !w.verdict && !!(w.needs?.total || (w.versions?.length ?? 0) > 1)
					)
	);
	let picked = $state<Pick | null>(null);
	const pickLetter = (id: string) =>
		(picked =
			picked?.kind === 'letter' && picked.letter === id ? null : { kind: 'letter', letter: id });
	// a picked row lights the letters behind it; a picked letter lights the rows it wrote or rewrote
	const litLetters = $derived.by(() => {
		if (picked?.kind === 'letter') return new Set([picked.letter]);
		if (picked?.kind !== 'row') return new Set<string>();
		const p = picked;
		const rows = wishOf.get(p.wish)?.needs?.rows ?? [];
		const row = rows.find((r) => r.n === p.n);
		return row ? rowLetters(rows, row) : new Set<string>();
	});
	const litRow = (w: Wish, row: Need) =>
		picked?.kind === 'letter' && rowLetters(w.needs?.rows ?? [], row).has(picked.letter);
	// a picked row's line runs from the row, through the gutter, to each letter behind it (12822)
	const rowEdges = $derived.by(() => {
		// a picked letter: one line from it to each row it touched, in the thread's own wishes
		if (picked?.kind === 'letter') {
			const p = picked;
			const from = nodes.find((n) => 'mark' in n && n.letter?.id === p.letter)?.id;
			if (!from) return [];
			return tops.flatMap((w) =>
				(w.needs?.rows ?? [])
					.filter((r) => r.state !== 'changed' && r.state !== 'dropped' && litRow(w, r))
					.map((r) => ({ from, to: `row:${w.wish}:${r.n}`, ancestor: true, split: false }))
			);
		}
		if (picked?.kind !== 'row') return [];
		const from = `row:${picked.wish}:${picked.n}`;
		return nodes
			.filter((n): n is TimelineNode => 'mark' in n && !!n.letter && litLetters.has(n.letter.id))
			.map((n) => ({ from, to: n.id, ancestor: true, split: false }));
	});
	// letters speak in the numbers on screen, not the ledger's (12824)
	const numbers = $derived(
		new Map([...wishOf].map(([id, w]) => [id, screenNumber(w.needs?.rows ?? [])]))
	);
	const numberOn = (wish: string) => numbers.get(wish) ?? ((n: number) => n);
	const known = $derived(
		timelineLetters(wishes, letters, b.model?.byId ?? new Map(), desk ? calls : [])
	);
	const nodes = $derived(timeline(t, wishes, known, calls, b.pending));
	const marked = $derived(nodes.filter((n): n is TimelineNode => 'mark' in n));
	const links = $derived(desk ? historyLinks(marked, wishes) : null);
	const selected = $derived(marked.find((n) => n.id === (desk ? focus : trace.selected)));
	const more = $derived(!!b.model && b.store.threads.get(t.id)?.more);
	const key = (kind: string, id: string) => JSON.stringify(['history', t.id, focus, kind, id]);
	function select(id: string | null) {
		if (desk && ontrace) ontrace(id);
		else trace.selected = id;
	}
	function toggle(id: string) {
		select(trace.selected === id ? null : id);
	}
	// the letters with a card on this page: a picked row's line can reach only these; the rest it names in place
	const onPage = $derived(
		new Set(nodes.flatMap((n) => ('mark' in n && n.letter ? [n.letter.id] : [])))
	);
	const here = (letter: string) => onPage.has(letter);

	let list = $state<HTMLOListElement>();
	const graph = $derived(provenance ? provenanceGraph(marked, wishes) : {});
	const trace = new TimelineTrace(() => graph);
	const trail = $derived(
		links && selected ? historyTrail(graph, selected.id, links, marked) : trace.trail
	);
	const edges = $derived(rowEdges.length ? rowEdges : (trail?.edges ?? []));
	// a picked item's chain stands joined (trace-fold): every run of unrelated items between two of its nodes folds into
	// one 'N hidden' row, as in the conversation; a click opens that run, a new pick folds afresh
	const unfolded = new SvelteSet<string>();
	$effect(() => {
		void trace.selected;
		unfolded.clear();
	});
	const pieces = $derived(
		trail
			? foldBetween(
					nodes,
					(n) => trail.visible.has(n.id),
					(n) => (desk ? key('fold', n.id) : n.id),
					desk ? b.open : unfolded,
					desk
				)
			: nodes.map((item) => ({ item }))
	);
	// one set of lines at a time: a picked row's, or a picked letter's ancestry
	$effect(() => {
		if (!desk && picked?.kind === 'row') trace.selected = null;
	});
	$effect(() => {
		if (trace.selected) picked = null;
	});
	// a tapped row brings its newest letter into sight, and a picked letter stays in sight as the wish opens over
	// it, so each line ends on something seen: just under the pinned wish, and clear of the composer on a phone
	$effect(() => {
		if (desk || !rowEdges.length) return;
		const to = picked?.kind === 'row' ? rowEdges[rowEdges.length - 1].to : rowEdges[0].from;
		let current = true;
		// a frame after the update, once the wish has opened to its rows and the pin has its height
		void tick()
			.then(() => new Promise(requestAnimationFrame))
			.then(() => {
				const letter = list?.querySelector(`[data-trace-node="${CSS.escape(to)}"]`);
				const pane = list?.closest<HTMLElement>('.messages');
				const pin = list?.querySelector('.wish-tops');
				if (!current || !letter || !pane || !pin) return;
				const box = letter.getBoundingClientRect();
				const top = pin.getBoundingClientRect().bottom + 12;
				// the whole write area, its 'to:' line included, where it lies over this pane
				const area = pane.ownerDocument
					.getElementById('compose')
					?.closest('.write-area')
					?.getBoundingClientRect();
				const own = pane.getBoundingClientRect();
				const over = !!area?.height && area.left < own.right && area.right > own.left;
				const bottom = Math.min(own.bottom, over ? area!.top : own.bottom) - 12;
				// already wholly in sight between the two: leave the reader where they are
				if (box.top >= top && box.bottom <= bottom) return;
				pane.scrollBy({ top: box.top - top, behavior: 'smooth' });
			});
		return () => {
			current = false;
		};
	});
	$effect(() => {
		if (desk) {
			trace.selected = focus;
			return;
		}
		const request = b.activeCallTrace;
		if (!provenance || request?.thread !== t.id) return;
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
			// On a compact desktop, Escape closes the list pick and its trace together.
			(!b.wide && !b.phone && b.activeCallTrace?.thread === t.id) ||
			!list?.getClientRects().length ||
			(event.target instanceof Element &&
				event.target.closest(
					'input, textarea, select, [contenteditable], dialog, .write-page, [role="menu"]'
				))
		)
			return;
		select(null);
		event.preventDefault();
	}

	$effect(() => {
		const element = list;
		if (!provenance || !element) return;
		// Keep text selectable and let disclosures, links and action buttons handle their own clicks.
		const pickRow = (event: MouseEvent) => {
			if (
				!(event.target instanceof Element) ||
				event.target.closest('button, a, summary, .wish-tops, .wish-top')
			)
				return;
			const row = event.target.closest<HTMLElement>('[data-trace-node]');
			const id = row?.dataset.traceNode;
			if (id && !element.ownerDocument.getSelection()?.toString()) {
				toggle(id);
				row.querySelector<HTMLButtonElement>('.trace-mark')?.focus({ preventScroll: true });
			}
		};
		element.addEventListener('click', pickRow);
		return () => element.removeEventListener('click', pickRow);
	});
</script>

<svelte:document onkeydown={clearTrace} />

{#if desk}
	<div class="history-tools">
		<button type="button" aria-pressed={!focus} onclick={() => focus && select(null)}
			>All events</button
		>
		{#if focus}<span
				>{selected ? kindWord(selected.mark.kind) + ' trace' : 'Event unavailable'}</span
			>{/if}
		{#if onwrite}<button type="button" onclick={onwrite}>Write to thread</button>{/if}
	</div>
	{#if more}
		<button
			class="open-record"
			type="button"
			disabled={b.loading.has(t.id)}
			onclick={() => b.older(t.id)}
			>{b.loading.has(t.id) ? 'Loading…' : 'Load earlier events'}</button
		>
	{/if}
{/if}
<ol
	class:desk-history={desk}
	class="timeline"
	class:traceable={provenance}
	style:padding-left={!desk && (trace.hasLinks || tops.length) ? gutterWidth + 'px' : undefined}
	bind:this={list}
	aria-label="Thread history"
>
	{#if !desk && edges.length}<TraceLines {list} {edges} />{/if}
	{#if !desk && tops.length}
		<li class="wish-tops">
			{#each tops as w (w.wish)}<WishTop {w} bind:picked lit={litRow} {here} />{/each}
		</li>
	{/if}
	{#each pieces as piece ('fold' in piece ? 'fold:' + piece.fold : piece.item.id)}
		{#if 'fold' in piece}
			<li class="fold-row" data-fold={piece.fold}>
				<Fold
					count={piece.items.length}
					onopen={() => (desk ? b.open : unfolded).add(piece.fold)}
				/>
			</li>
		{:else if 'news' in piece.item}
			{@const n = piece.item}
			<li class="news" class:trace-dim={!!trail || !!rowEdges.length}>
				<Mark m={{ kind: 'letter', state: 'loom' }} />
				<span>{n.line}</span>
				<time datetime={n.at}>{timeLabel(n.at, b.now)}</time>
			</li>
		{:else}
			{@const n = piece.item}
			{@const letter = n.letter}
			{@const result = resultStrip(n.result, n.call?.kind === 'verdict' ? n.call : undefined)}
			{@const file =
				!b.demo && result?.kind === 'file'
					? selfFileHref(result.ref, b.model?.threads ?? [])
					: null}
			<li
				class="thread-node"
				class:outline-wish={!!n.wish}
				class:highlight={b.highlight === (n.item ?? n.id)}
				class:trace-parent={trail?.parents.has(n.id)}
				class:trace-selected={trail && trace.selected === n.id}
				class:trace-dim={(trail && !trail.visible.has(n.id)) ||
					(!!rowEdges.length && !(n.letter && litLetters.has(n.letter.id)))}
				class:wish-lit={!!n.letter && litLetters.has(n.letter.id)}
				class:wish-picked={!!n.letter && picked?.kind === 'letter' && picked.letter === n.letter.id}
				data-trace-node={provenance ? n.id : undefined}
				data-letter={n.letter?.id}
				data-wish={n.wish}
				data-item={n.item}
				class:about-on={dotted(n)}
			>
				<!-- the box's dot (board-lens): a reply to this letter, or an answer or correction of this call -->
				{#if dotted(n)}<span
						class="about-dot"
						data-about-dot
						style:--dot={b.aboutColour}
						aria-hidden="true"
					></span>{/if}
				{#if provenance}
					<button
						type="button"
						class="trace-mark"
						aria-label={'Trace ' +
							kindWord(n.mark.kind) +
							': ' +
							(n.line.split('\n')[0].slice(0, 100) || 'Attachment')}
						aria-pressed={trace.selected === n.id}
						aria-expanded={!desk && b.phone && n.letter ? trace.selected === n.id : undefined}
						onclick={() => toggle(n.id)}><Mark m={n.mark} /></button
					>
				{:else}<Mark m={n.mark} />{/if}
				<div class="node">
					<div class="meta">
						{#if desk}
							<span
								>{letter
									? (letter.person ? 'You' : 'brnrd') + ' · letter'
									: n.askStatus
										? 'Ask · ' + n.askStatus
										: label(n.mark)}</span
							>
						{:else}<span
								>{n.handoff && n.mark.kind !== 'ask'
									? handoffLabel(n.handoff)
									: n.mark.kind === 'ask' && n.mark.state === 'done'
										? 'ask answered'
										: n.mark.kind === 'verdict'
											? label(n.mark)
											: kindWord(n.mark.kind)}</span
							>
						{/if}
						{#if !desk && n.mark.kind === 'wish' && n.wish && needsOf.get(n.wish)}
							{@const w = needsOf.get(n.wish)!}
							<span class="outline-rows" title={wishRowsTitle(w)}
								>rows {w.needs!.met}/{w.needs!.total}</span
							>
						{/if}
						{#if n.at}<time datetime={n.at}>{timeLabel(n.at, b.now)}</time>{/if}
					</div>
					{#if desk}
						{@const wish = n.wish && wishOf.get(n.wish)}
						{@const items = links?.followed.get(n.id)}
						{@const status = links?.sourceStatus.get(n.id)}
						<p class:headline={n.mark.kind === 'wish'}>
							{#if n.line}<Linked text={n.line} />{:else if letter}Attachment{/if}
						</p>
						{#if wish && n.id === wish.wish && (wish.needs?.total || (wish.versions?.length ?? 0) > 1)}
							<WishTop w={wish} desk bind:picked lit={litRow} {here} />
						{/if}
						{#if status}<small>{status}</small>
							{#if status === 'Source unavailable' && !b.demo}
								<button
									type="button"
									class="open-record"
									onclick={() => (more ? b.older(t.id) : b.load())}>Retry</button
								>
							{/if}
						{/if}
						{#if letter}
							<Thumbs {letter} />
							{#if items?.length}
								{@const k = key('followed', n.id)}
								<div class="history-followed">
									<button
										type="button"
										class="disclosure"
										aria-expanded={b.open.has(k)}
										onclick={() => b.toggle(b.open, k)}
										>What followed {b.open.has(k) ? '▴' : '▾'}</button
									>
									{#if b.open.has(k)}
										{#each items as item (item.node.id)}
											<div>
												<p>{item.possible ? 'Possible source · ' : ''}{item.reason}</p>
												<button type="button" onclick={() => oninspect?.(item.node)}>
													<Mark m={item.node.mark} />{item.node.line} ›
												</button>
											</div>
										{/each}
									{/if}
								</div>
							{/if}
							{#if onoriginal}<button
									class="open-record"
									type="button"
									onclick={() => onoriginal?.(letter)}>Show original ↗</button
								>{/if}
						{:else if n.askStatus || n.mark.kind === 'delivery'}
							<button type="button" class="open-record" onclick={() => oninspect?.(n)}
								>Open {kindWord(n.mark.kind)} ›</button
							>
						{/if}
					{:else if b.phone && n.letter}
						<p class="phone-letter">
							{#if n.line}<Linked text={n.line} />{:else}Attachment{/if}
						</p>
						{#if trace.selected === n.id}
							<div class="expanded-letter">
								<p>
									{#if n.line}<Linked text={n.line} />{:else}Attachment{/if}
								</p>
								<small>{n.letter.id}</small>
							</div>
						{/if}
					{:else if n.letter && (n.line.length > 200 || n.line.split('\n').length > 3)}
						<details>
							<summary>{n.line.split('\n')[0].slice(0, 100)}…</summary>
							<p><Linked text={n.line} /></p>
						</details>
					{:else}<p>
							{#if n.line}<Linked text={n.line} />{:else if n.letter}Attachment{/if}
						</p>{/if}
					{#if !desk && n.handoff}<button
							type="button"
							class="handoff-parent"
							data-handoff-parent={n.handoff.parent}
							title={'Parent wish ' + n.handoff.parent}
							onclick={(e) => {
								e.stopPropagation();
								void b.openThing(n.handoff!.parent);
							}}>↳ {parentLine(n.handoff.parent)}</button
						>{/if}
					{#if n.letter && changes.get(n.letter.id) && (!desk || changes
								.get(n.letter.id)
								?.some((c) => c.headline || c.rewrote.length))}
						{#each changes.get(n.letter.id)! as c (c.wish)}
							<button
								type="button"
								class="letter-change"
								data-wish={c.wish}
								aria-pressed={picked?.kind === 'letter' && picked.letter === n.letter.id}
								onclick={() => pickLetter(n.letter!.id)}
								><span>→ wish:</span> {changeLine(c, numberOn(c.wish))}</button
							>
						{/each}
					{/if}
					{#if n.result?.not_yet?.length}
						{@const left = leftFor(needsOf.get(n.wish ?? ''), n.result.not_yet)}
						<p class="not-yet">{`for later: ${left}`}</p>
					{/if}
					{#if result}
						{#if result.kind === 'link'}
							<ResultStrip strip={result} />
						{:else if file}
							<!-- eslint-disable svelte/no-navigation-without-resolve -- an external file reader -->
							<a
								class="timeline-result"
								data-result="file"
								href={file}
								target="_blank"
								rel="noopener noreferrer"
							>
								<b>{result.label}</b>
								<span>{result.ref}</span>
							</a>
							<!-- eslint-enable svelte/no-navigation-without-resolve -->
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
					{#if !desk && letter?.delivery_receipt}
						<button type="button" class="letter-change" onclick={() => b.startReply(letter, t.id)}
							>Reply</button
						>
					{/if}
					{#if desk && n.call?.kind === 'ask' && n.call.actionable && onreply}
						{@const call = n.call}
						{@const thread = wishOf.get(call.wish)?.thread ?? t.id}
						<AskButtons {call} {thread} onReply={() => onreply?.(call, thread)} />
					{:else if !desk && n.call && !b.actionsInYours(n.call, t.id)}<TimelineActions
							call={n.call}
							thread={t.id}
						/>{/if}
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
	.traceable:not(.desk-history) .thread-node:hover .trace-mark,
	.trace-mark:focus-visible {
		outline: 1px solid var(--h);
		outline-offset: 2px;
	}
	.traceable:not(.desk-history) .thread-node:hover .node {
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
	.handoff-parent {
		display: block;
		max-width: 100%;
		margin: 2px 0 0;
		padding: 0;
		border: 0;
		background: none;
		color: #6b6358;
		font: inherit;
		font-size: 11px;
		text-align: left;
		text-decoration: underline;
		text-underline-offset: 2px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		cursor: pointer;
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
	a.timeline-result {
		overflow-wrap: anywhere;
	}
	img {
		display: block;
		width: 100%;
		aspect-ratio: 16 / 9;
		max-height: 45vh;
		object-fit: contain;
	}
	.history-tools,
	.history-followed button,
	.open-record {
		color: #a43817;
		font-weight: 650;
	}
	.history-tools {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 10px;
		margin: 8px 0 12px;
		font-size: 15px;
	}
	.history-tools button,
	.history-tools span,
	.open-record,
	.history-followed button {
		padding: 8px 0;
		text-align: left;
	}
	.history-tools span,
	.history-tools button[aria-pressed='true'] {
		border-bottom: 2px solid currentColor;
	}
	.history-tools span::first-letter {
		text-transform: uppercase;
	}
	.desk-history {
		gap: 16px;
		grid-template-columns: minmax(0, 1fr);
		--h: #a43817;
	}
	.desk-history::before {
		position: absolute;
		content: '';
		left: 9px;
		inset-block: 16px;
		width: 1px;
		background: #b19b7c;
	}
	.desk-history .thread-node {
		grid-template-columns: 19px minmax(0, 1fr);
	}
	.desk-history .trace-mark {
		position: relative;
		background: var(--paper);
		min-height: 0;
		height: 20px;
		padding: 0;
		font-size: 18px;
	}
	.desk-history .trace-mark::after {
		content: '';
		position: absolute;
		inset: -9px;
	}
	.desk-history .node {
		border: 0;
		padding: 0;
	}
	.desk-history .trace-selected .node,
	.history-followed {
		padding: 8px 10px;
		border-radius: 5px;
		background: #eee7d8;
		outline: 0;
	}
	.desk-history .trace-parent .node {
		background: transparent;
	}
	.desk-history .meta,
	.disclosure {
		font:
			700 11px/1.5 ui-monospace,
			monospace;
		text-transform: uppercase;
		color: #655c50;
		margin-bottom: 6px;
	}
	.desk-history .headline {
		font-size: 17px;
		font-weight: 650;
	}
	.history-followed {
		margin: 8px 0;
	}
	.history-followed button {
		display: flex;
		align-items: center;
		gap: 7px;
		overflow-wrap: anywhere;
		max-width: 100%;
	}
	.desk-history p {
		margin: 4px 0 0;
	}
	.desk-history .history-followed button {
		font-size: 14px;
		padding: 6px 0;
	}
	.desk-history .history-followed .disclosure {
		font-size: 11px;
		padding: 3px 0;
		text-align: left;
		width: 100%;
		color: #655c50;
	}
	.history-followed > div + div {
		border-top: 1px solid #cbbfa9;
	}
	.desk-history .fold-row,
	.desk-history .news {
		margin-left: 27px;
	}
	.desk-history .fold-row :global(button) {
		color: #a43817;
		font: inherit;
		font-weight: 650;
		text-align: left;
		border: none;
	}
	.desk-history :global(.ask-buttons > button[data-act]) {
		background: transparent;
		border: none;
		color: #a43817;
		font: inherit;
		font-weight: 650;
		text-transform: capitalize;
	}
</style>
