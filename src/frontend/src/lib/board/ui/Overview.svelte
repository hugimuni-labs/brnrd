<script lang="ts">
	// Distance one (board-focus design, PR 2): the board's first column. One line of counts, the resident's goals and
	// strands, one row of wishes per thread in his marks. A mark opens that wish as an item; the column stays mounted,
	// so back lands on the same scroll. New activity moves only the counts and the activity line.
	import { tick } from 'svelte';
	import { allCalls, answered } from '../calls.ts';
	import { goalLines, MARK, MARK_WORD, rows as threadRows, working } from '../overview.ts';
	import { landAt } from '../place.ts';
	import { hue } from '../text.ts';
	import { board } from './board.svelte.ts';

	let {
		order,
		onCalls
	}: {
		order: string[];
		onCalls: (view: 'goals' | 'needs' | 'ready') => void;
	} = $props();
	const b = board();
	const calls = $derived(
		allCalls(b.model?.threads ?? []).filter((call) => !call.stale && !answered(call, b.pending))
	);
	const asks = $derived(calls.filter((c) => c.kind === 'ask').length);
	const ready = $derived(calls.filter((c) => c.kind === 'verdict').length);
	const goals = $derived(goalLines(b.model?.goals, b.model?.wishes ?? []));
	const strands = $derived(working(b.model?.threads ?? []));
	const incoming = $derived(b.model?.presence?.owed ?? 0);
	// every thread by id, the inbox included (the board's sorted map leaves the inbox out: it is pinned)
	const threads = $derived(new Map((b.model?.threads ?? []).map((t) => [t.id, t])));
	const list = $derived(threadRows(order, threads));

	const go = (id: string) =>
		document
			.querySelector(`[data-column="${CSS.escape(id)}"]`)
			?.scrollIntoView({ inline: 'start', block: 'nearest', behavior: 'smooth' });

	let pane: HTMLElement | undefined = $state();
	let landed = false;
	$effect(() => {
		if (landed || !pane || !list.length) return;
		landed = true;
		const at = landAt(b.place.y.overview);
		if (at != null) tick().then(() => pane && (pane.scrollTop = at));
	});
</script>

<section class="overview" id="overview" aria-label="overview">
	<div class="messages" bind:this={pane}>
		<button
			type="button"
			class="ov-calls"
			onclick={() => onCalls(asks ? 'needs' : 'ready')}
			title="open the asks and the verdicts"
			><span class="ov-asks" class:none={!asks}>needs you {asks}</span> ·
			<span class="ov-ready" class:none={!ready}>ready to judge {ready}</span> ▸</button
		>
		<div class="ov-resident">
			<div class="ov-seat dim">
				{incoming} incoming · {strands} strand{strands === 1 ? '' : 's'}
			</div>
			{#each goals as g (g.id)}
				<button
					type="button"
					class="ov-goal"
					data-goal={g.id}
					title="open the goals"
					onclick={() => onCalls('goals')}
				>
					<span>◎ {g.id}</span>
					{#if g.asks}<span class="ov-n ask" title="open asks to you">← {g.asks}</span>{/if}
					<span class="ov-n" title="the resident's own moves on it">↓ {g.moves}</span>
				</button>
			{/each}
		</div>
		<ul class="ov-rows">
			{#each list as r (r.id)}
				<li data-thread={r.id} style:--h={hue(r.id)}>
					<button type="button" class="ov-name" title={r.title || r.id} onclick={() => go(r.id)}
						>{r.id}</button
					>
					<span class="ov-marks"
						>{#each r.marks as m (m.wish)}<button
								type="button"
								data-row-wish={m.wish}
								data-mark={m.mark}
								aria-label={`${m.wish}: ${MARK_WORD[m.mark]}`}
								title={`${m.wish}: ${MARK_WORD[m.mark]}`}
								onclick={() => b.openBead(m.wish)}>{MARK[m.mark]}</button
							>{/each}</span
					>
				</li>
			{/each}
		</ul>
	</div>
</section>
