<script lang="ts">
	import Mark from '../../Mark.svelte';
	import { wishMark } from '../item.ts';
	import { bst, sortThreads } from '../order.ts';
	import { ROW_MARK } from '../overview.ts';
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
	const byThread = $derived.by(() => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- assembled as one value
		const grouped = new Map<string, typeof wishes>();
		for (const w of wishes) {
			if (!w.thread) continue;
			const rows = grouped.get(w.thread) ?? [];
			rows.push(w);
			grouped.set(w.thread, rows);
		}
		return grouped;
	});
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
	const related = (t: Thread) => [
		...(byThread.get(t.id) ?? []),
		...(t.opened_for ?? []).flatMap(({ wish }) => {
			const w = byWish.get(wish);
			return w && w.thread !== t.id ? [w] : [];
		})
	];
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
	{@const recent = related(t)
		.slice()
		.sort((a, b) => (b.at ?? '').localeCompare(a.at ?? ''))}
	{@const marks = t.row?.length
		? t.row
				.slice()
				.reverse()
				.map(([wish, mark]) => ({ wish, mark: ROW_MARK[mark] }))
		: recent.slice(0, 5).map((w) => ({ wish: w.wish, mark: wishMark(w) }))}
	{@const headline =
		t.activity?.[0]?.line || byWish.get(marks[0]?.wish)?.line || t.title || t.board?.why}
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
		onclick={() => {
			b.sheetWish = null;
			b.go(t.id);
		}}
	>
		<span class="row-head">
			<b>{t.id}</b>
			<span>{stateWord(t)}</span>
			{#if at}<time datetime={at}>{hm(at)}</time>{/if}
		</span>
		<span class="row-detail">
			<span class="headline">{headline}</span>
			<span class="beads">
				{#each marks as { wish, mark } (wish)}
					<Mark m={mark} />
				{/each}
			</span>
		</span>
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
		margin-left: auto;
		flex: none;
	}
	.phone-work .quiet-toggle,
	.phone-work .clear {
		min-height: 44px;
		padding: 0 8px;
		text-decoration: underline;
	}
</style>
