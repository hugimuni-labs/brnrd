<script lang="ts">
	import Mark from '../../Mark.svelte';
	import { allCalls, callsForThread } from '../calls.ts';
	import { threadWishes } from '../ledger.ts';
	import { timeline, timelineLetters, timelineWishes, type TimelineNode } from '../timeline.ts';
	import { bst, byThread, sortThreads } from '../order.ts';
	import { hm, threadColour } from '../text.ts';
	import { board } from './board.svelte.ts';
	import type { Thread } from '../types.ts';

	let {
		picked = $bindable(),
		onGoalDetails
	}: { picked: string | null; onGoalDetails: () => void } = $props();
	const b = board();
	let showQuiet = $state(false);
	const threads = $derived(sortThreads(b.model?.threads ?? [], new Map()));
	const wishes = $derived(b.model?.wishes ?? []);
	const byWish = $derived(new Map(wishes.map((w) => [w.wish, w])));
	const boardCalls = $derived(allCalls(b.model?.threads ?? []));
	const lettersByThread = $derived(byThread(b.letters));
	const calls = $derived([...b.lists.judge, ...b.lists.asks]);
	const callThreads = $derived(
		new Set(
			calls
				.filter(({ goal }) => goal === picked)
				.map(
					({ thread, call }) =>
						byWish.get(call.wish)?.thread || byWish.get(call.parent ?? '')?.thread || thread
				)
		)
	);
	const judging = $derived(
		new Set(b.lists.judge.map(({ thread, call }) => byWish.get(call.wish)?.thread || thread))
	);
	const related = (t: Thread) => threadWishes(t, lettersByThread.get(t.id) ?? [], wishes).W;
	const beads = (t: Thread) => {
		const own = related(t);
		const history = timelineWishes(own, wishes);
		const letters = timelineLetters(
			history,
			lettersByThread.get(t.id) ?? [],
			b.model?.byId ?? new Map()
		);
		return timeline(t, history, letters, callsForThread(t, own, boardCalls), b.pending)
			.filter((n): n is TimelineNode => 'mark' in n)
			.slice(-6)
			.reverse();
	};
	const visible = $derived(
		threads.filter(
			(t) => !picked || callThreads.has(t.id) || related(t).some((w) => w.goal === picked)
		)
	);
	const stateWord = (t: Thread) => {
		const status = bst(t);
		if (status === 'settled') return 'done';
		if (judging.has(t.id) || t.row?.some(([, mark]) => mark === 'due')) return 'to judge';
		if (status === 'seated') return 'working';
		if (status === 'quiet') return 'quiet';
		return 'waiting';
	};
	const active = $derived(visible.filter((t) => stateWord(t) !== 'quiet'));
	const quiet = $derived(visible.filter((t) => stateWord(t) === 'quiet'));
</script>

{#snippet row(t: Thread)}
	{@const marks = beads(t)}
	{@const headline = marks[0]?.line || t.activity?.[0]?.line || t.title || t.board?.why}
	{@const at = [t.last_at, t.letter_at, t.board?.since, t.opened_at, t.activity?.[0]?.at]
		.filter(Boolean)
		.sort()
		.at(-1)}

	<button
		type="button"
		class="work-row"
		style:--thread-colour={threadColour(t.id)}
		data-thread={t.id}
		data-tag={t.id}
		data-key={'thread:' + t.id}
		class:selected={b.selected === 'thread:' + t.id}
		onclick={() => {
			b.sheetWish = null;
			b.choose('thread:' + t.id, t.id);
		}}
	>
		<span class="row-head">
			<b>{t.id}</b>
			<span>{stateWord(t)}</span>
			{#if at}<time datetime={at}>{hm(at)}</time>{/if}
		</span>
		<span class="row-detail">
			<span class="headline">{headline}</span>
		</span>
		{#if marks.length}
			<span class="beads">
				{#each marks as { id, mark } (id)}
					<span><Mark m={mark} /></span>
				{/each}
			</span>
		{/if}
	</button>
{/snippet}

<div class="messages phone-work" aria-label="Work" data-work-rows>
	{#if picked}
		<div class="goal-filter">
			<button
				type="button"
				class="clear"
				aria-label="Clear goal · {picked}"
				onclick={() => (picked = null)}>{picked} ×</button
			>
			<button type="button" class="clear" onclick={onGoalDetails}>Goal details</button>
		</div>
	{/if}
	{#each active as t (t.id)}{@render row(t)}{/each}
	{#if quiet.length}
		<button
			type="button"
			class="quiet-toggle"
			aria-expanded={showQuiet}
			onclick={() => (showQuiet = !showQuiet)}>{showQuiet ? '−' : '+'} {quiet.length} quiet</button
		>
		{#if showQuiet}{#each quiet as t (t.id)}{@render row(t)}{/each}{/if}
	{/if}
	{#if !visible.length}<p>No threads here.</p>{/if}
</div>

<style>
	.phone-work {
		display: block;
	}
	.phone-work .work-row {
		display: grid;
		width: 100%;
		gap: 4px;
		min-height: 48px;
		padding: 7px 8px;
		border-bottom: 1px solid #ddd;
		border-left: 3px solid var(--thread-colour);
	}
	.phone-work .work-row.selected {
		outline: 2px solid #1f5fd1;
		outline-offset: -2px;
		background: #f4f7fd;
	}
	.goal-filter {
		display: flex;
		justify-content: space-between;
	}
	.row-head,
	.row-detail {
		display: flex;
		gap: 6px;
		align-items: baseline;
		min-width: 0;
	}
	.row-head {
		color: #555;
		font-size: 11px;
	}
	.row-head b,
	.headline {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.row-head b {
		color: var(--thread-colour);
		font-size: 14px;
	}
	time {
		margin-left: auto;
		white-space: nowrap;
	}
	.headline {
		font-size: 13px;
	}
	.beads {
		display: flex;
		gap: 13px;
		align-items: center;
		min-height: 16px;
		background: linear-gradient(to right, #d0d0d0 45%, transparent) center / 100% 1px no-repeat;
	}
	.beads > span {
		display: flex;
		background: #fff;
	}
	.phone-work .quiet-toggle,
	.phone-work .clear {
		min-height: 44px;
		padding: 0 8px;
		text-decoration: underline;
	}
</style>
