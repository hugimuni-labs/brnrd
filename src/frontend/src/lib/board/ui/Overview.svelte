<script lang="ts">
	// The first column. The switch and its two card lists, and under work the
	// thread tree: one line per thread that still has unfinished work, under the
	// goal of its oldest open wish. A tap on a goal name opens that goal the way
	// the old goal line did. A tap on a thread's tag opens the thread.
	import { tick } from 'svelte';
	import type { FocusCard } from '../focus.ts';
	import { landAt } from '../place.ts';
	import { board } from './board.svelte.ts';
	import FocusCards from './FocusCards.svelte';
	import WorkTree from './WorkTree.svelte';

	let {
		onCalls
	}: {
		onCalls: (view: 'goals' | 'needs' | 'ready') => void;
	} = $props();
	const b = board();
	const answerCard = (card: FocusCard, act: 'pick' | 'write') => {
		if (b.fresh === card.call.wish) b.fresh = null;
		const ask = card.call.kind === 'ask';
		void b.answer(
			card.call.wish,
			act === 'write' ? 'correct' : ask ? 'done' : 'agree',
			card.call.delivery_id
		);
	};
	// A goal on a desktop is picked like a name: the middle shows it and its wishes. A phone opens the goals view.
	const pickGoal = (id: string) => {
		if (matchMedia('(min-width: 800px)').matches) b.opened = 'goal:' + id;
		else onCalls('goals');
	};

	let pane: HTMLElement | undefined = $state();
	let landed = false;
	$effect(() => {
		if (landed || !pane || !b.work.count) return;
		landed = true;
		const at = landAt(b.place.y.overview);
		if (at != null) tick().then(() => pane && (pane.scrollTop = at));
	});
</script>

<section class="overview" id="overview" aria-label="overview">
	<FocusCards
		place={b.lens}
		work={b.work.count}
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
			<WorkTree
				groups={b.work.groups}
				opened={b.opened}
				onOpen={(id) => b.go(id)}
				onGoal={pickGoal}
			/>
		</div>
	{/if}
</section>
