<script lang="ts">
	import { threadRows, rowsTitle } from '../needs.ts';
	import Mark from '../../Mark.svelte';
	import WorkWishes from './WorkWishes.svelte';
	import { allCalls, callsForThread, callKey } from '../calls.ts';
	import { threadWishes } from '../ledger.ts';
	import { residentClose } from '../item.ts';
	import { timeline, timelineLetters, timelineWishes, type TimelineNode } from '../timeline.ts';
	import { byThread } from '../order.ts';
	import { placesOrder } from '../focus.ts';
	import { judgingThreads, workFromView, workLists, workGroups, workWait } from '../work.ts';
	import { hm, threadColour } from '../text.ts';
	import { board } from './board.svelte.ts';
	import type { Thread } from '../types.ts';

	let {
		picked = $bindable(),
		onGoalDetails,
		onYours,
		decision
	}: {
		picked: string | null;
		onGoalDetails: () => void;
		onYours: (key: string) => void;
		decision: import('svelte').Snippet;
	} = $props();
	const activeGroups = [
		['working', 'Working now'],
		['yours', 'Waiting on you'],
		['waiting', 'Waiting, not on you'],
		['unstarted', 'Not started']
	] as const;
	type ActiveGroup = (typeof activeGroups)[number][0];
	const b = board();
	let showQuiet = $state(false);
	let showSettled = $state(false);
	const threads = $derived(b.model?.threads ?? []);
	const inbox = $derived(threads.find((t) => t.id === 'inbox'));
	const wishes = $derived(b.model?.wishes ?? []);
	// his 12736: the rows as x/y, per thread and in all, with what waits on his word
	const allRows = $derived(threadRows(wishes, null));
	const byWish = $derived(new Map(wishes.map((w) => [w.wish, w])));
	const boardCalls = $derived(allCalls(b.model?.threads ?? []));
	const lettersByThread = $derived(byThread(b.letters));
	const calls = $derived(placesOrder(b.lists, !!b.model?.yours));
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
	const judging = $derived(judgingThreads(b.lists.judge, wishes));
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
	// Live threads first, asides among them; quiet and settled each wait behind a control at the end (design.md §3).
	// With view/work held, the loom's order and sections (server-ui step 5); without, the web's own.
	const lists = $derived(workFromView(workLists(threads, judging), b.model?.work));
	const stateWord = (t: Thread) => lists.word(t);
	const groups = $derived(workGroups(lists, calls, wishes));
	const shown = (rows: Thread[]) => rows.filter((t) => visible.includes(t));
	const quiet = $derived(shown(groups.quiet));
	const quietWishes = $derived(quiet.reduce((total, t) => total + wishRows(t.id).length, 0));
	const settled = $derived(shown(groups.settled));
	const wishRows = (id: string) =>
		(groups.byHome.get(id) ?? []).filter(({ w }) => !picked || w.goal === picked);
	// A settled thread whose last close was the resident's own carries Reopen, as Made does.
	const reopenable = (t: Thread) => related(t).findLast((w) => residentClose(w));
</script>

{#snippet beadTrail(marks: TimelineNode[])}
	<span class="beads">
		{#each marks as { id, mark } (id)}
			<span><Mark m={mark} /></span>
		{/each}
	</span>
{/snippet}

{#snippet row(t: Thread, group?: ActiveGroup)}
	{@const card = groups.byThread.get(t.id)}
	{@const wait = group === 'waiting' ? workWait(t, byWish) : undefined}
	{@const marks = beads(t)}
	{@const work = t.id === 'inbox' || t.work?.owner === 'person' ? undefined : t.work}
	{@const rows = threadRows(wishes, t.id)}
	{@const headline =
		work?.owner === 'nobody'
			? 'no park recorded'
			: group === 'working'
				? t.activity?.[0]?.line
				: t.blocked_on || marks[0]?.line || t.activity?.[0]?.line || t.title || t.board?.why}
	{@const at = [t.last_at, t.letter_at, t.board?.since, t.opened_at, t.activity?.[0]?.at]
		.filter(Boolean)
		.sort()
		.at(-1)}

	<div class="work-block" data-work-state={group}>
		<button
			type="button"
			class="work-row"
			style:--thread-colour={threadColour(t.id)}
			data-thread={t.id}
			data-tag={t.id}
			data-key={'thread:' + t.id}
			class:selected={b.selected === 'thread:' + t.id}
			onclick={() => {
				b.choose('thread:' + t.id, t.id);
			}}
		>
			<span class="row-head">
				<b>{t.id === 'inbox' ? 'Main conversation' : b.demo ? (t.title ?? t.id) : t.id}</b>
				{#if t.computer}<span class="computer"
						>{t.computer.name}{t.computer.status === 'asleep' ? ' · asleep' : ''}</span
					>{/if}
				{#if group === 'waiting'}<span class="wait-word" title={wait}>{wait}</span
					>{@render beadTrail(marks)}{:else if at}<time datetime={at}>{hm(at)}</time>{/if}
			</span>
			{#if !group || group === 'working' || group === 'unstarted'}
				<span class="row-state" title={work?.title}>
					<span
						style:color={work?.red ||
						work?.owner === 'nobody' ||
						(group === 'unstarted' && t.board?.stall)
							? '#a5221b'
							: undefined}
						style:font-weight={work?.owner === 'nobody' ? 'bold' : undefined}
						>{t.id === 'inbox'
							? 'Your letters and my replies'
							: work?.line ||
								(group === 'working'
									? 'working'
									: group === 'unstarted'
										? t.board?.stall
											? 'Nobody has it'
											: 'Not started'
										: stateWord(t))}</span
					>{#if work?.plan}
						<small data-work-plan>{work.plan}</small>{/if}
				</span>
				<span class="row-detail">
					{#if headline && t.id !== 'inbox'}<span class="headline">{headline}</span>{/if}
				</span>
			{/if}
			{#if rows && group !== 'waiting'}
				<span
					class="work-rows"
					title={rowsTitle(rows)}
					style:--h="#555f6b"
					style:--met="{(100 * rows.checked) / rows.total}%"
					style:--word="{(100 * rows.met) / rows.total}%"
					>rows {rows.met}/{rows.total}<i class="rows-bar" aria-hidden="true"
					></i>{#if rows.yours}<span class="rows-yours">{` · ${rows.yours} waits on you`}</span
						>{/if}</span
				>
			{/if}
			{#if marks.length && group !== 'waiting'}
				{@render beadTrail(marks)}
			{/if}
		</button>
		{#if (group === 'yours' || group === 'working' || t.id === 'inbox') && card}
			<a
				class="yours-link"
				href={'#' + encodeURIComponent(callKey(card.call))}
				onclick={(event) => {
					event.preventDefault();
					onYours(callKey(card.call));
				}}
				>{card.call.kind === 'verdict'
					? 'Your verdict'
					: card.call.ask_type === 'choice'
						? 'Your choice'
						: card.call.ask_type === 'action'
							? 'Your action'
							: 'Your answer'} ↗</a
			>
		{/if}
		<WorkWishes rows={wishRows(t.id)} preview={t.id === 'inbox'} />
	</div>
	{#if stateWord(t) === 'settled'}
		{@const w = reopenable(t)}
		{#if w}
			<div class="reopen" data-reopen={t.id}>
				{#if b.askReceipt(w.wish)}
					<p role="status">{b.askReceipt(w.wish)}</p>
				{:else}
					<button
						type="button"
						disabled={b.sending.has(w.wish)}
						onclick={() => b.actOnAsk(w.wish, w.thread ?? t.id, 'reopen', w.verdict?.id)}
						>Reopen</button
					>
				{/if}
				{#if b.askErrors.get(w.wish)}<p role="alert">{b.askErrors.get(w.wish)}</p>{/if}
			</div>
		{/if}
	{/if}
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
	{#if inbox && (!picked || wishRows('inbox').length)}{@render row(
			inbox
		)}{:else if wishRows('inbox').length}
		<div class="work-block">
			<h2>Main conversation</h2>
			<WorkWishes rows={wishRows('inbox')} preview />
		</div>
	{/if}
	{#each activeGroups as [group, label] (group)}
		{@const rows = shown(groups[group])}
		{#if rows.length}
			<section data-work-state={group} aria-label={label}>
				<h2 class="work-caption">{label}</h2>
				{#if group === 'waiting'}
					<details open>
						<summary>{rows.length} waiting</summary>
						{#each rows as t (t.id)}{@render row(t, group)}{/each}
					</details>
				{:else}
					{#each rows as t (t.id)}{@render row(t, group)}{/each}
				{/if}
			</section>
		{/if}
	{/each}
	{@render decision()}
	{#if allRows}
		<p class="work-rows-total" title={rowsTitle(allRows)} style:--h="#8a5a00">
			{`rows ${allRows.met}/${allRows.total} met across threads`}{#if allRows.yours}<span
					class="rows-yours">{` · ${allRows.yours} waits on you`}</span
				>{/if}
		</p>
	{/if}
	{#if quiet.length}
		<button
			type="button"
			class="quiet-toggle"
			data-quiet-toggle
			aria-expanded={showQuiet}
			onclick={() => (showQuiet = !showQuiet)}
			>{showQuiet ? '−' : '+'}
			{quiet.length} quiet{quietWishes
				? ` · ${quietWishes} open ${quietWishes === 1 ? 'wish' : 'wishes'}`
				: ''}</button
		>
		{#if showQuiet}{#each quiet as t (t.id)}{@render row(t)}{/each}{/if}
	{/if}
	{#if settled.length}
		<button
			type="button"
			class="quiet-toggle"
			data-settled-toggle
			aria-expanded={showSettled}
			onclick={() => (showSettled = !showSettled)}
			>{showSettled ? '−' : '+'} {settled.length} settled</button
		>
		{#if showSettled}{#each settled as t (t.id)}{@render row(t)}{/each}{/if}
	{/if}
	{#if !inbox && !wishRows('inbox').length && !visible.length}<p>No work here.</p>{/if}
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
	}
	.phone-work .work-row.selected {
		outline: 2px solid #1f5fd1;
		outline-offset: -2px;
		background: #f4f7fd;
	}
	[data-work-state='working'] {
		--state: #3f7d3a;
	}
	[data-work-state='yours'] {
		--state: #a5221b;
	}
	[data-work-state='waiting'] {
		--state: #8a6a12;
	}
	[data-work-state='unstarted'] {
		--state: #555f6b;
	}
	.work-block {
		border: 1px solid #ddd;
		border-left: 3px solid var(--state, #555f6b);
		margin: 0 6px 6px;
		min-width: 0;
	}
	.yours-link {
		display: block;
		color: #a5221b;
		padding: 4px 8px;
		font-size: 12px;
	}
	[data-work-state='waiting'] .row-head {
		align-items: center;
	}
	.row-head .beads {
		flex: none;
		margin-left: auto;
		gap: 5px;
	}
	.row-head b {
		flex-shrink: 0;
		max-width: 45%;
	}
	.wait-word {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	summary {
		cursor: pointer;
		margin: 0 8px 4px;
		font-size: 12px;
	}
	.work-caption {
		margin: 6px 8px;
		color: var(--state);
		font-size: 11px;
		font-weight: 400;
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
		flex-wrap: wrap;
		color: #555;
		font-size: 11px;
	}
	.row-state {
		min-width: 0;
		overflow-wrap: anywhere;
		color: #222;
		font-size: 12px;
	}
	.row-state small {
		margin-left: 8px;
		color: #777;
		font-size: 10px;
		white-space: nowrap;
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
		min-width: 0;
	}
	time {
		flex-shrink: 0;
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
	.phone-work .reopen {
		display: flex;
		gap: 8px;
		align-items: center;
		padding: 0 8px 7px 11px;
		border-bottom: 1px solid #ddd;
		font-size: 12px;
	}
	.phone-work .reopen button {
		min-height: 32px;
		padding: 0 10px;
		border: 1px solid #bbb;
		border-radius: 4px;
		background: #fff;
	}
	.phone-work .quiet-toggle,
	.phone-work .clear {
		min-height: 44px;
		padding: 0 8px;
		text-decoration: underline;
	}
</style>
