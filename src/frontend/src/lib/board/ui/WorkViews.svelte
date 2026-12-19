<script lang="ts">
	import { page } from '$app/state';
	import { replaceState } from '$app/navigation';
	import { onMount, untrack } from 'svelte';
	import { allCalls, answered, callKey } from '../calls.ts';
	import { attemptLines } from '../overview.ts';
	import type { Call, Goal, GoalAsk, Letter } from '../types.ts';
	import { board } from './board.svelte.ts';
	import { wishWord } from '../item.ts';
	import { mark } from '../../marks.ts';
	import Ref from './Ref.svelte';
	import AskButtons from './AskButtons.svelte';
	import { placesOrder } from '../focus.ts';

	let {
		view = $bindable(null),
		openConversation
	}: { view: 'goals' | 'needs' | 'ready' | null; openConversation: () => void } = $props();
	const b = board();
	const calls = $derived(
		allCalls(b.model?.threads ?? []).filter((call) => !call.stale && !answered(call, b.pending))
	);
	const asks = $derived(calls.filter((call) => call.kind === 'ask'));
	const reviews = $derived(calls.filter((call) => call.kind === 'verdict'));
	const views = $derived([
		{ id: 'goals', label: 'Goals' },
		{ id: 'needs', label: 'Asks', count: asks.length },
		{ id: 'ready', label: 'To judge', count: reviews.length }
	] as const);
	let selectedCall = $state<Call | null>(null);
	const ranked = $derived(placesOrder(b.lists, !!b.model?.yours));
	const lead = $derived(ranked.find(({ call }) => call.kind === 'ask'));
	let askTarget = $state<string | null>(null);
	let conversationLetter = $state.raw<Letter>();
	const conversationHead = $derived(b.model?.conversation?.at(-1));
	const newestInboxLetter = $derived(
		b.letters.findLast(
			(letter) => !letter.person && !letter.notice && letter.threads?.includes('inbox')
		)
	);
	const latestLetter = $derived(
		conversationLetter && (!newestInboxLetter || conversationLetter.at >= newestInboxLetter.at)
			? conversationLetter
			: newestInboxLetter
	);
	$effect(() => {
		const head = conversationHead;
		if (!view || !head) return;
		let current = true;
		void b.store.conversationPage(head[0]).then(
			(letters) => {
				if (!current) return;
				const incoming = letters.findLast((letter) => !letter.person && !letter.notice);
				if (incoming) conversationLetter = incoming;
			},
			() => {
				// Keep the last available letter while a changed page is unavailable.
			}
		);
		return () => {
			current = false;
		};
	});
	let target = $state<string | null>(null);
	const historical = $derived.by((): Call | undefined => {
		if (!target) return;
		for (const wish of b.model?.wishes ?? []) {
			const result = wish.results?.find((entry) => entry.delivery_id === target);
			if (result)
				return {
					kind: 'verdict',
					wish: wish.wish,
					delivery_id: target,
					line: wish.line,
					at: result.at || '',
					ref: result.ref,
					result: result.line
				};
		}
	});
	const selected = $derived(
		target
			? (reviews.find((call) => call.delivery_id === target) ?? historical ?? selectedCall)
			: askTarget
				? (asks.find((call) => call.wish === askTarget) ?? selectedCall)
				: selectedCall
	);
	const selectedThread = $derived(
		b.model?.wishes.find((wish) => wish.wish === selected?.wish)?.thread ??
			ranked.find(({ call }) => selected && callKey(call) === callKey(selected))?.thread ??
			'inbox'
	);
	const askReceipt = $derived(selected?.kind === 'ask' ? b.askReceipt(selected.wish) : '');
	const current = $derived(
		selected &&
			calls.find(
				(c) =>
					c.wish === selected?.wish &&
					c.delivery_id === selected?.delivery_id &&
					c.at === selected?.at
			)
	);
	const decision = $derived.by(() => {
		if (!selected?.delivery_id) return;
		const id = selected.delivery_id;
		const wish = b.model?.wishes.find((w) => w.wish === selected?.wish);
		if (wish?.verdict?.delivery_id === id) return wish.verdict.as;
		const letter = [...b.letters]
			.reverse()
			.find((row) => row.person && row.delivery_id === id && row.verdict);
		if (letter?.pendingNote) return 'sent';
		return letter?.verdict === 'correct' ? 'correction recorded' : undefined;
	});

	// A backlink names the wish (a PR footer, a message): once the board has loaded, it opens the review
	// waiting on that wish's current delivery, or the wish's history when nothing waits. A cold load's first
	// model is not loaded: the calls ride on the thread parts, so resolving then opens the bead and never
	// looks again.
	let linkedWish = $state<string | null>(null);
	let linkResolved = false;
	$effect(() => {
		const wish = linkedWish;
		if (linkResolved || !wish || target || askTarget || !b.model || b.model.partial) return;
		linkResolved = true;
		const review = reviews.find((call) => call.wish === wish && call.delivery_id);
		untrack(() => {
			if (!review) return b.openThing(wish);
			view = 'ready';
			select(review);
		});
	});

	onMount(() => {
		const url = new URL(location.href);
		askTarget = url.searchParams.get('ask');
		target = url.searchParams.get('delivery');
		linkedWish = url.searchParams.get('wish');
		if (target) view = 'ready';
		else if (askTarget) view = 'needs';
	});

	function select(call: Call | null) {
		selectedCall = call;
		const url = new URL(location.href);
		askTarget = call?.kind === 'ask' ? call.wish : null;
		target = call?.delivery_id ?? null;
		if (askTarget) url.searchParams.set('ask', askTarget);
		else url.searchParams.delete('ask');
		if (target) url.searchParams.set('delivery', target);
		else url.searchParams.delete('delivery');
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- change only the current page's query
		if (url.href !== location.href) replaceState(url, page.state);
	}

	function openAsk(ask: GoalAsk) {
		const call = asks.find((c) => c.wish === ask.wish);
		if (!call) return b.openThing(ask.wish);
		view = 'needs';
		select(call);
	}

	function openDelivery(goal: Goal) {
		const d = goal.delivery;
		if (!d) return;
		if (!d.delivery_id) return b.openThing(d.wish);
		view = 'ready';
		// The live review when it is still waiting, so Accept and Correct act on it; else the record.
		const live = reviews.find((c) => c.delivery_id === d.delivery_id);
		if (live) return select(live);
		select({
			kind: 'verdict',
			wish: d.wish,
			delivery_id: d.delivery_id,
			line: d.line,
			at: d.at,
			ref: d.ref
		});
	}

	function tally(goal: Goal): string {
		const entries = Object.entries(goal.progress ?? {});
		if (!entries.length) return 'No work linked yet';
		// the wish's three words, in the order of its life; the stages stay in the outline's history
		const words = ['open', 'work', 'done'].map(
			(s) => mark('wish', s as 'open' | 'work' | 'done').word
		);
		const by: Record<string, number> = {};
		for (const [state, n] of entries) {
			const word = wishWord({ state, verdict: null });
			by[word] = (by[word] ?? 0) + n;
		}
		return words
			.filter((w) => by[w])
			.map((w) => `${by[w]} ${w}`)
			.join(' · ');
	}

	function switchView(next: typeof view) {
		select(null);
		view = next;
	}
</script>

{#if lead}
	<button
		type="button"
		class="current-decision"
		onclick={() => {
			view = 'needs';
			select(lead.call);
		}}>Current decision · {lead.call.line}</button
	>
{/if}

<nav aria-label="Work views" class:idle={!view}>
	{#each views as item (item.id)}
		<button
			type="button"
			aria-pressed={view === item.id}
			onclick={() => switchView(view === item.id ? null : item.id)}
		>
			{item.label}{'count' in item && item.count ? ' ' + item.count : ''}
		</button>
	{/each}
</nav>

{#if view}
	<div class="review-conversation">
		<div role="status">
			{#if latestLetter?.body}<span>Latest letter · {latestLetter.body}</span>{/if}
		</div>
		<button type="button" onclick={openConversation}>Conversation</button>
	</div>
	<section aria-label={views.find((item) => item.id === view)?.label}>
		<button type="button" onclick={() => switchView(null)}>‹ Board</button>
		{#if !b.model}
			<p>{b.error || 'Loading work…'}</p>
		{:else if view === 'goals'}
			<h2>Goals</h2>
			{#each b.model.goals ?? [] as goal (goal.id)}
				<details>
					<summary>
						<strong>{goal.id.replaceAll('-', ' ')}</strong> · {goal.stands}
						{#if goal.blocked}<em> · waits for you</em>{:else if goal.stalled}<em>
								· stalled</em
							>{/if}
						{#if goal.trying?.some((t) => t.overdue)}<em> · attempt overdue</em>{/if}
					</summary>
					<p>
						{tally(goal)}{#if goal.moved}
							· last moved {goal.moved.slice(0, 16).replace('T', ' ')}Z{/if}
					</p>
					{#each attemptLines(goal) as line, i (i)}
						<p class="attempt" data-attempt={line.kind}>{line.text}</p>
					{/each}
					{#if goal.move}
						<p>My move · {goal.move.step}</p>
					{/if}
					{#each goal.asks ?? [] as ask (ask.wish)}
						<p>
							<button type="button" onclick={() => openAsk(ask)}>Ask · {ask.line}</button>
						</p>
					{/each}
					{#if goal.delivery}
						<p>
							<button type="button" onclick={() => openDelivery(goal)}
								>Latest delivery · {goal.delivery.line}</button
							>
						</p>
					{/if}
					<dl>
						<dt>Now</dt>
						<dd>{goal.now}</dd>
						<dt>Next</dt>
						<dd>{goal.next}</dd>
						<dt>What’s at stake</dt>
						<dd>{goal.stake}</dd>
					</dl>
				</details>
			{:else}
				<p>
					{b.model.goals ? 'No active goals.' : 'Goals are unavailable from this board connection.'}
				</p>
			{/each}
		{:else if askTarget && !selected}
			<h2>Decision unavailable</h2>
			<p>This ask is no longer waiting for a decision.</p>
		{:else if target && !selected}
			<h2>Delivery unavailable</h2>
			<p>This board has no record of the linked delivery.</p>
		{:else if selected}
			<button
				type="button"
				onclick={() => {
					select(null);
				}}>‹ {view === 'needs' ? 'Asks' : 'To judge'}</button
			>
			<h2>{selected.line}</h2>
			{#if selected.why}<p>{selected.why}</p>{/if}
			{#if selected.rec}<p><strong>Recommendation</strong> · {selected.rec}</p>{/if}
			{#if selected.letter}
				<p>Evidence · <Ref ref={selected.letter} /></p>
				{#if b.model.byId.get(selected.letter)?.body}
					<blockquote>{b.model.byId.get(selected.letter)?.body}</blockquote>
				{/if}
			{/if}
			{#if selected.blocks}<p><strong>Holds up</strong> · {selected.blocks}</p>{/if}
			{#if selected.next}<p><strong>Next</strong> · {selected.next}</p>{/if}
			{#if selected.meanwhile?.length}
				<p><strong>Continues meanwhile</strong></p>
				{#each selected.meanwhile as other (other.wish)}
					<p>
						<button type="button" onclick={() => b.openThing(other.wish)}
							>{other.line} · {wishWord(other)}</button
						>
					</p>
				{/each}
			{/if}
			{#if selected.parent}
				<button type="button" onclick={() => b.openThing(selected!.parent!)}>Related work</button>
			{/if}
			{#if selected.result}<p>{selected.result}</p>{/if}
			{#if selected.ref && selected.ref !== selected.letter}<p><Ref ref={selected.ref} /></p>{/if}
			{#if selected.steps?.length}
				<ol>
					{#each selected.steps as step, index (index)}
						<li><pre>{step}</pre></li>
					{/each}
				</ol>
			{/if}
			<button type="button" onclick={() => b.openThing(selected!.wish)}>Wish history</button>
			{#if askReceipt}
				<p role="status">{askReceipt}</p>
			{:else if current?.kind === 'ask'}
				<AskButtons call={current} thread={selectedThread} />
			{:else if current?.delivery_id}
				<button
					type="button"
					disabled={b.sending.has(current.wish)}
					onclick={() => b.answer(current!.wish, 'agree', current!.delivery_id)}
				>
					Accept
				</button>
				<button
					type="button"
					onclick={() => {
						b.answer(current!.wish, 'correct', current!.delivery_id);
					}}>Correct</button
				>
			{:else if current}
				<p>Review actions require an updated board connection.</p>
			{:else if decision}
				<p>Decision · {decision}</p>
			{:else}
				<p>This item is no longer waiting for a decision.</p>
			{/if}
		{:else}
			<h2>{view === 'needs' ? 'Asks' : 'To judge'}</h2>
			{#each view === 'needs' ? asks : reviews as call (call.wish)}
				<article>
					<button type="button" onclick={() => select(call)}>{call.line}</button>
					{#if call.next || call.result}<p>{call.next || call.result}</p>{/if}
				</article>
			{:else}
				<p>
					{view === 'needs' ? 'No decisions waiting for you.' : 'No deliveries awaiting review.'}
				</p>
			{/each}
		{/if}
	</section>
{/if}

<style>
	.current-decision {
		max-width: calc(100% - 2rem);
		margin: 0.25rem 1rem;
		align-self: flex-start;
		text-align: left;
		overflow-wrap: anywhere;
	}
	.review-conversation {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.75rem;
		padding-inline: 1rem;
		border-bottom: 1px solid #ddd;
	}
	.review-conversation [role='status'] {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: 0.875rem;
	}
	section :global(.ask-buttons button),
	section :global(button.ref) {
		min-height: 44px;
		min-width: 44px;
	}
	.attempt[data-attempt='overdue'] {
		font-weight: 600;
	}
	nav {
		display: flex;
		gap: 0.5rem;
		flex-wrap: wrap;
		padding: 0.4rem 1rem;
		border-bottom: 1px solid #aaa;
	}
	button {
		min-height: 44px;
		padding: 0.4rem 0.75rem;
		font: inherit;
		color: inherit;
		border: 1px solid #aaa;
		background: white;
		border-radius: 0.25rem;
		cursor: pointer;
	}
	button[aria-pressed='true'] {
		color: white;
		background: #171717;
		border-color: #171717;
	}
	section {
		flex: 1;
		min-height: 0;
		overflow: auto;
		padding: 1rem;
		font-size: 14px;
	}
	blockquote,
	pre {
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	h2 {
		margin-block: 1rem;
		overflow-wrap: anywhere;
	}
	article,
	details {
		max-width: 64ch;
		padding-block: 0.75rem;
		border-bottom: 1px solid #ddd;
		overflow-wrap: anywhere;
	}
	article button {
		text-align: left;
	}
	summary {
		min-height: 44px;
		cursor: pointer;
	}
	dt {
		font-weight: bold;
	}
	dd {
		margin: 0 0 0.75rem;
	}
</style>
