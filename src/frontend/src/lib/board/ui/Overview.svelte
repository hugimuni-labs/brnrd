<script lang="ts">
	// The first column. The switch and its two card lists, and under work the
	// thread tree: one line per thread that still has unfinished work, under the
	// goal of its oldest open wish. A tap on a goal name opens that goal. A tap
	// on a thread's tag opens the thread. Under the tree, the fold from main:
	// the threads the filters leave out, and the same six filters. Open, it also
	// lists every thread the filters show that the tree does not.
	import { onMount, tick } from 'svelte';
	import type { FocusCard } from '../focus.ts';
	import { BOARD_STATES, SETTLED, STATE_LABEL } from '../order.ts';
	import { landAt } from '../place.ts';
	import { hue } from '../text.ts';
	import type { BoardState } from '../types.ts';
	import { board } from './board.svelte.ts';
	import FocusCards from './FocusCards.svelte';
	import WorkTree from './WorkTree.svelte';
	import PhonePlaces from './PhonePlaces.svelte';
	import type { PlaceMark } from '../../marks.ts';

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
	const treeIds = $derived(new Set(b.work.groups.flatMap((g) => g.threads.map((t) => t.id))));
	const aside = $derived(order.filter((id) => id !== 'inbox' && !treeIds.has(id)));
	const hidden = $derived(BOARD_STATES.filter((s) => !b.filters.has(s) && counts[s]));
	let fold = $state(false);
	const asideName = (id: string) => (id === SETTLED ? `${STATE_LABEL.settled} ${settled}` : id);

	let pane: HTMLElement | undefined = $state();
	let place = $state<PlaceMark>('yours');
	let phone = $state(false);
	onMount(() => {
		const width = matchMedia('(max-width: 799px)');
		const update = () => (phone = width.matches);
		update();
		width.addEventListener('change', update);
		return () => width.removeEventListener('change', update);
	});
	let phonePlaces: { swipe: (direction: -1 | 1) => void } | undefined = $state();
	let touch: { id: number; x: number; y: number } | null = null;
	function beginSwipe(event: TouchEvent) {
		const finger = event.touches[0];
		touch =
			phonePlaces && !b.sheet && event.touches.length === 1
				? { id: finger.identifier, x: finger.clientX, y: finger.clientY }
				: null;
	}
	function endSwipe(event: TouchEvent) {
		const start = touch;
		touch = null;
		if (!start || event.touches.length || b.sheet) return;
		const finger = Array.from(event.changedTouches).find((t) => t.identifier === start.id);
		if (!finger) return;
		const dx = finger.clientX - start.x;
		const dy = finger.clientY - start.y;
		if (Math.abs(dx) < 48 || Math.abs(dx) < 1.5 * Math.abs(dy)) return;
		event.preventDefault();
		phonePlaces?.swipe(dx < 0 ? 1 : -1);
	}

	$effect(() => {
		if (!b.sheet) b.sheetWish = null;
	});
	let landed = false;
	$effect(() => {
		if (landed || !pane || !b.work.count) return;
		landed = true;
		const at = landAt(b.place.y.overview);
		if (at != null) tick().then(() => pane && (pane.scrollTop = at));
	});
</script>

<section
	class="overview"
	id="overview"
	aria-label="overview"
	ontouchstart={beginSwipe}
	ontouchend={endSwipe}
	ontouchcancel={() => (touch = null)}
>
	{#if phone}
		<PhonePlaces bind:this={phonePlaces} bind:place />
	{:else}
		<FocusCards
			place={b.lens}
			work={b.work.count}
			asks={b.lists.asks}
			judge={b.lists.judge}
			wishes={b.model?.wishes ?? []}
			fresh={!!b.fresh}
			onPlace={(place) => (b.lens = place)}
			onPick={(card) => answerCard(card, 'pick')}
			onWrite={(card) => answerCard(card, 'write')}
			onTag={(card) => {
				b.sheetWish = null;
				b.go(card.thread);
			}}
			onStrip={(card) => {
				// the result opens in its own thread's sheet, though the loom may have raised the call in the inbox
				b.sheetWish = card.call.wish;
				b.go(b.model?.wishes.find((w) => w.wish === card.call.wish)?.thread || card.thread);
			}}
			onOpen={(card) => b.openCall(card.call, card.thread)}
		/>
	{/if}
	{#if phone || b.lens === 'work'}
		<div class="messages overview-work" class:phone-work={place === 'work'} bind:this={pane}>
			<WorkTree
				groups={b.work.groups}
				opened={b.opened}
				onOpen={(id) => {
					b.sheetWish = null;
					b.go(id);
				}}
				onGoal={pickGoal}
			/>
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
					<div class="aside">
						{#each aside as id (id)}
							<div class="tl" class:opened={b.opened === id} data-thread={id}>
								<button
									type="button"
									class="chip"
									data-tag={id}
									style:--h={hue(id)}
									onclick={() => b.go(id)}>{asideName(id)}</button
								>
							</div>
						{/each}
					</div>
				{/if}
			</div>
		</div>
	{/if}
</section>

<style>
	@media (max-width: 799px) {
		.overview {
			touch-action: pan-y pinch-zoom;
		}
		.overview-work:not(.phone-work) {
			display: none;
		}
	}
</style>
