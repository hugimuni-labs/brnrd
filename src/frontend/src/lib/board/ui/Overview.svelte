<script lang="ts">
	// Distance one (board-focus design, PR 2): the board's first column. One line of counts, the resident's goals and
	// strands, one row of wishes per thread in his marks. A mark opens that wish as an item; the column stays mounted,
	// so back lands on the same scroll. New activity moves only the counts and the activity line. Under the rows, one
	// closed line counts the threads the filters leave out, and opens the same filters (the tiles are off a phone).
	import { tick } from 'svelte';
	import { BOARD_STATES, STATE_LABEL } from '../order.ts';
	import type { BoardState, RowMark } from '../types.ts';
	import { allCalls, answered } from '../calls.ts';
	import type { FocusCard } from '../focus.ts';
	import { goalLines, ROW_MARK, rows as threadRows, working } from '../overview.ts';
	import { landAt } from '../place.ts';
	import { hue } from '../text.ts';
	import { board } from './board.svelte.ts';
	import FocusCards from './FocusCards.svelte';
	import Mark from '../../Mark.svelte';
	import { label } from '../../marks.ts';

	let {
		order,
		counts,
		settled,
		onCalls
	}: {
		order: string[];
		counts: Record<BoardState, number>;
		settled: number;
		onCalls: (view: 'goals' | 'needs' | 'ready') => void;
	} = $props();
	const b = board();
	const calls = $derived(
		allCalls(b.model?.threads ?? []).filter((call) => !call.stale && !answered(call, b.pending))
	);
	const goals = $derived(goalLines(b.model?.goals, b.model?.wishes ?? []));
	const strands = $derived(working(b.model?.threads ?? []));
	const incoming = $derived(b.model?.presence?.owed ?? 0);
	// every thread by id, the inbox included (the board's sorted map leaves the inbox out: it is pinned)
	const threads = $derived(new Map((b.model?.threads ?? []).map((t) => [t.id, t])));
	const lines = $derived(new Map((b.model?.wishes ?? []).map((w) => [w.wish, w.line])));
	const list = $derived(threadRows(order, threads, `${STATE_LABEL.settled} ${settled}`, lines));
	const hidden = $derived(BOARD_STATES.filter((s) => !b.filters.has(s) && counts[s]));
	function countsByMark(marks: { wish: string; mark: RowMark }[]) {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt as one value
		const groups = new Map<RowMark, { wish: string; mark: RowMark; count: number }>();
		for (const m of marks) {
			const group = groups.get(m.mark);
			if (group) group.count += 1;
			else groups.set(m.mark, { ...m, count: 1 });
		}
		return groups.values();
	}
	function openMark(m: { wish: string; mark: RowMark }, thread: string) {
		const call = calls.find(
			(c) =>
				c.wish === m.wish &&
				(m.mark === 'asked' ? c.kind === 'ask' : m.mark === 'due' && c.kind === 'verdict')
		);
		if (call) return b.openCall(call, thread);
		return b.openThing(m.wish, thread);
	}
	let fold = $state(false);
	// A goal on a desktop is picked like a name: the middle shows it and its wishes. A phone opens the goals view.
	const pickGoal = (id: string) => {
		if (matchMedia('(min-width: 800px)').matches) b.opened = 'goal:' + id;
		else onCalls('goals');
	};
	const answerCard = (card: FocusCard, act: 'pick' | 'write') => {
		if (b.fresh === card.call.wish) b.fresh = null;
		const ask = card.call.kind === 'ask';
		void b.answer(
			card.call.wish,
			act === 'write' ? 'correct' : ask ? 'done' : 'agree',
			card.call.delivery_id
		);
	};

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
	<FocusCards
		place={b.lens}
		work={list.length}
		asks={b.lists.asks}
		judge={b.lists.judge}
		fresh={!!b.fresh}
		onPlace={(place) => (b.lens = place)}
		onPick={(card) => answerCard(card, 'pick')}
		onWrite={(card) => answerCard(card, 'write')}
		onTag={(card) => b.go(card.thread)}
		onOpen={(card) => b.openCall(card.call, card.thread)}
	/>
	{#if b.lens === 'work'}
		<div class="messages" bind:this={pane}>
			<div class="ov-resident">
				<div class="ov-seat dim">
					{incoming} incoming · {strands} strand{strands === 1 ? '' : 's'}
				</div>
				{#each goals as g (g.id)}
					<button
						type="button"
						class="ov-goal"
						class:opened={b.opened === 'goal:' + g.id}
						data-goal={g.id}
						title="open this goal"
						onclick={() => pickGoal(g.id)}
					>
						<span><Mark m={{ kind: 'goal', state: 'one' }} /> {g.id}</span>
						{#if g.asks}<span class="ov-n ask" title="asks that wait for you"
								><Mark m={{ kind: 'ask', state: 'open' }} title="asks" /> {g.asks}</span
							>{/if}
						<span class="ov-n" title="my moves on it"
							><Mark m={{ kind: 'move', state: 'open' }} title="my moves" /> {g.moves}</span
						>
					</button>
				{/each}
			</div>
			<ul class="ov-rows">
				{#each list as r (r.id)}
					<li data-thread={r.id} style:--h={hue(r.id)} class:opened={r.id === b.opened}>
						<button type="button" class="ov-name" title={r.title || r.id} onclick={() => b.go(r.id)}
							>{r.id === 'inbox' ? 'conversation' : r.label || r.id}</button
						>
						<span class="ov-marks" class:said={!!r.line}
							>{#each countsByMark(r.marks) as m (m.mark)}<button
									type="button"
									data-row-wish={m.wish}
									data-mark={m.mark}
									aria-label={`${m.wish}: ${label(ROW_MARK[m.mark])}`}
									title={`${m.wish}: ${label(ROW_MARK[m.mark])}`}
									onclick={() => openMark(m, r.id)}><Mark m={ROW_MARK[m.mark]} />{m.count}</button
								>{/each}{#if r.line}<button
									type="button"
									class="ov-line"
									title={r.line}
									onclick={() => openMark(r.marks[0], r.id)}>{r.line}</button
								>{/if}</span
						>
					</li>
				{/each}
			</ul>
			<div class="ov-fold">
				<button
					type="button"
					class="ov-fold-line"
					aria-expanded={fold}
					title="the threads the filters leave out: open the filters"
					onclick={() => (fold = !fold)}
					>{#if hidden.length}{hidden.map((s) => `${STATE_LABEL[s]} ${counts[s]}`).join(' · ')} not shown{:else}every
						thread shown{/if}
					{fold ? '▾' : '▸'}</button
				>
				{#if fold}
					<div class="ov-filters" role="group" aria-label="show threads">
						{#each BOARD_STATES as s (s)}<button
								type="button"
								data-state={s}
								aria-pressed={b.filters.has(s)}
								onclick={() => b.filter(s)}>{STATE_LABEL[s]} {counts[s]}</button
							>{/each}
					</div>
				{/if}
			</div>
		</div>
	{/if}
</section>
