<script lang="ts">
	import Mark from '../../Mark.svelte';
	import { kindWord, placeWord, WORDS, type PlaceMark } from '../../marks.ts';
	import { strip } from '../calls.ts';
	import ResultStrip from './ResultStrip.svelte';
	import Made from './Made.svelte';
	import Rounds from './Rounds.svelte';
	import { judgedDeliveries } from '../item.ts';
	import type { Wish } from '../types.ts';
	import { hm, threadColour } from '../text.ts';
	import { board } from './board.svelte.ts';

	let { place = $bindable(), picked = $bindable() }: { place: PlaceMark; picked: string | null } =
		$props();
	const b = board();
	let newestFirst = $state(false);
	let copyStatus = $state('');
	async function copyStep(step: string) {
		try {
			await navigator.clipboard.writeText(step);
			copyStatus = 'Step copied';
		} catch {
			copyStatus = 'Copy failed. Select the step text to copy it.';
		}
	}
	const goals = $derived(b.model?.goals ?? []);
	const wishes = $derived(b.model?.wishes ?? []);
	const byWish = $derived(new Map(wishes.map((w) => [w.wish, w])));
	const byLetter = $derived(new Map(b.letters.map((l) => [l.id, l])));
	// How long a thing has sat: since it arrived, or since his last letter about it when that came later.
	// A letter of his from before it arrived is not a touch of it.
	const sat = (c: { at: string; touched_at?: string }) =>
		c.touched_at && c.touched_at > c.at ? c.touched_at : c.at;
	const cards = $derived(
		[...b.lists.asks, ...b.lists.judge].sort(
			({ call: a }, { call: b }) =>
				sat(a).localeCompare(sat(b)) || a.at.localeCompare(b.at) || a.wish.localeCompare(b.wish)
		)
	);
	const groups = $derived([
		...new Set([...goals.map((g) => g.id), ...cards.flatMap((c) => (c.goal ? [c.goal] : []))]),
		null
	]);
	const visibleGroups = $derived(
		groups
			.filter((g) => !picked || g === picked)
			.map((goal) => ({
				goal,
				rows: cards.filter((c) => (c.goal ?? null) === goal)
			}))
			.filter(({ rows }) => rows.length)
	);

	const count = (goal: string) => cards.filter((c) => c.goal === goal).length;
	const current = $derived(picked ? count(picked) : cards.length);
	const made = $derived(judgedDeliveries(wishes, b.letters));
	const tabs = $derived<PlaceMark[]>(
		made.length || place === 'made' ? ['yours', 'work', 'made'] : ['yours', 'work']
	);
	function source(w: Wish | undefined) {
		// Prefer a person's source, and keep the cited letter if only the resident's words gave rise to the wish.
		const cited = (w?.says ?? []).map((s) => byLetter.get(s.id)).filter((l) => l != null);
		const roots = cited.map((l) => (l.re ? (byLetter.get(l.re) ?? l) : l));
		return (
			roots.find((l) => l.person) ??
			cited.find((l) => l.person) ??
			cited[0] ??
			w?.letters?.map((id) => byLetter.get(id)).find((l) => l?.person)
		);
	}
	// A desktop picks a card by a click anywhere on it that is not one of its buttons or links (desk-flow §3).
	const onCard = (e: MouseEvent, key: string, thread: string) => {
		if (b.phone || (e.target as Element).closest('button, a, input, textarea, select, label'))
			return;
		b.choose(key, thread);
	};
	function age(moved: string) {
		const n = Math.max(0, Math.floor((Date.now() - Date.parse(moved)) / 86_400_000));
		return n ? `${n} ${n === 1 ? 'day' : 'days'} still` : 'moved today';
	}
</script>

{#snippet callRows(rows: typeof cards)}
	{#each rows as { call, thread } (call.wish + ':' + (call.delivery_id ?? ''))}
		{@const ask = call.kind === 'ask'}
		{@const receipt = ask ? b.askReceipt(call.wish) : ''}
		{@const own = byWish.get(call.wish)}
		{@const w = (ask && call.parent ? byWish.get(call.parent) : undefined) ?? own}
		{@const name = own?.thread || thread}
		{@const artifact = strip(call, wishes)}
		{@const key = 'call:' + call.wish + ':' + (call.delivery_id ?? '')}
		<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
		<article
			class:ask
			class:selected={b.selected === key}
			style:--thread-colour={threadColour(name)}
			data-yours-wish={call.wish}
			data-key={key}
			onclick={(e) => onCard(e, key, name)}
		>
			<div class="card-head">
				<span
					><Mark m={ask ? { kind: 'ask', state: 'open' } : { kind: 'delivery', state: 'open' }} />
					<span>{ask ? kindWord('ask') : WORDS.judge}</span></span
				>
				<button type="button" class="thread-name" onclick={() => b.choose(key, name)}
					>{name === 'inbox' ? 'conversation' : name}</button
				>
			</div>
			{@render trail(w, ask ? 'ask' : 'delivery', () => b.openCall(call, thread))}
			<p>{call.line}</p>
			{#if call.result && call.result !== call.line && !artifact}<p class="support">
					{call.result}
				</p>{/if}
			{#if !ask}<Rounds w={own} />{/if}
			{#if artifact}
				<div class="phone-result">
					<ResultStrip
						strip={artifact}
						onOpen={() => {
							b.sheetWish = call.wish;
							b.go(name);
						}}
					/>
				</div>
			{/if}
			{#if call.ask_type === 'action'}
				<ol class="ask-steps">
					{#each call.steps ?? [] as step, index (index)}
						<li>
							<pre>{step}</pre>
							<button
								type="button"
								aria-label="Copy step {index + 1}"
								onclick={() => copyStep(step)}>Copy</button
							>
						</li>
					{/each}
				</ol>
			{:else if call.ask_type === 'choice'}
				<p class="support">brnrd recommends {call.rec}</p>
			{/if}
			<div class="actions">
				{#if receipt}
					<p class="ask-feedback" role="status">{receipt}</p>
				{:else if ask}
					{#if call.actionable && call.ask_type === 'action'}
						<button
							type="button"
							disabled={b.sending.has(call.wish)}
							onclick={() => b.actOnAsk(call.wish, name, 'done', call.presentation)}>Done</button
						>
						<button
							type="button"
							disabled={b.sending.has(call.wish)}
							onclick={() => b.actOnAsk(call.wish, name, 'decline', call.presentation)}
							>Not doing it</button
						>
					{:else}
						<button
							type="button"
							data-act="answer"
							title="Answer (r)"
							disabled={b.sending.has(call.wish)}
							onclick={() => b.startPhoneAnswer(call.wish)}>Answer</button
						>
						{#if call.actionable && call.ask_type === 'choice'}
							<button
								type="button"
								disabled={b.sending.has(call.wish)}
								onclick={() => b.actOnAsk(call.wish, name, 'your-call', call.presentation)}
								>Your call</button
							>
						{/if}
					{/if}
					{#if call.actionable}
						<button
							type="button"
							disabled={b.sending.has(call.wish)}
							onclick={() => b.actOnAsk(call.wish, name, 'later')}>Later</button
						>
					{/if}
				{:else}
					<button
						type="button"
						data-act="agree"
						title="Agree (a)"
						disabled={b.sending.has(call.wish)}
						onclick={() => b.answer(call.wish, 'agree', call.delivery_id)}>Agree</button
					>
					<button
						type="button"
						data-act="correct"
						title="Correct (c)"
						onclick={() => b.answer(call.wish, 'correct', call.delivery_id)}>Correct</button
					>
				{/if}
			</div>
			{#if ask && b.askErrors.get(call.wish)}
				<p class="ask-feedback ask-error" role="alert">{b.askErrors.get(call.wish)}</p>
			{/if}
		</article>
	{/each}
{/snippet}

{#snippet trail(w: Wish | undefined, item: string, open: () => void)}
	{@const letter = source(w)}
	<div class="trail">
		{#if letter}
			<button type="button" onclick={() => b.openThing(letter.id)}>letter {hm(letter.at)}</button>
			<span aria-hidden="true">·</span>
		{/if}
		{#if w}
			<button type="button" class="trail-wish" title={w.line} onclick={() => b.openThing(w.wish)}
				>wish “{w.line}”</button
			>
			<span aria-hidden="true">·</span>
		{/if}
		<button type="button" onclick={open}>{item}</button>
	</div>
{/snippet}

<nav class="phone-places" aria-label="Board places">
	{#each tabs as tab (tab)}
		<button
			type="button"
			data-phone-place={tab}
			aria-pressed={place === tab}
			onclick={(e) => {
				// A tap on the place he is already in takes its list back to the top.
				if (place === tab)
					e.currentTarget
						.closest('#overview')
						?.querySelector('.messages')
						?.scrollTo({ top: 0, behavior: 'smooth' });
				if (tab !== 'yours') newestFirst = false;
				place = tab;
			}}
		>
			<Mark m={{ place: tab }} />
			{placeWord(tab)}
			{#if tab === 'yours'}<strong>{current}</strong>{/if}
		</button>
	{/each}
</nav>
{#if place === 'yours'}
	<div class="messages phone-feed" aria-label="Yours">
		{#if copyStatus}<p role="status">{copyStatus}</p>{/if}
		{#if picked}
			<button
				type="button"
				class="clear"
				onclick={() => (picked = null)}
				aria-label="Clear goal · {picked}">{picked} ×</button
			>
		{/if}
		{#each goals.filter((g) => !picked || g.id === picked) as goal (goal.id)}
			<button
				type="button"
				class="phone-goal"
				data-phone-goal={goal.id}
				aria-pressed={picked === goal.id}
				onclick={() => (picked = goal.id)}
			>
				<b><Mark m={{ kind: 'goal', state: 'one' }} /> {goal.id}</b>
				<span class="goal-stands">{goal.stands || goal.now}</span>
				<small>{goal.moved ? age(goal.moved) + ' · ' : ''}you {count(goal.id)}</small>
			</button>
		{/each}
		{#each visibleGroups as { goal, rows }, index (goal)}
			<div class="list-heading">
				<h3>{goal ?? 'No goal'}</h3>
				{#if index === 0}
					<button type="button" class="order-toggle" onclick={() => (newestFirst = !newestFirst)}>
						{newestFirst ? 'newest first' : 'oldest first'}
					</button>
				{/if}
			</div>
			{#each ['verdict', 'ask'] as kind (kind)}
				{@const lane = (newestFirst ? [...rows].reverse() : rows).filter(
					({ call }) => call.kind === kind
				)}
				{#if lane.length}
					<h4 class="call-group">
						{kind === 'verdict' ? 'Work to judge' : 'Things only you have'}
					</h4>
					{@render callRows(lane)}
				{/if}
			{/each}
		{/each}
		{#if !current}<p>Nothing waiting for you.</p>{/if}
		{#if made.length}
			<div class="list-heading">
				<h3>News</h3>
				<button type="button" class="order-toggle" onclick={() => (place = 'made')}>See Made</button
				>
			</div>
			{#each made.slice(0, 3) as row (row.w.wish + row.at + (row.result.delivery_id ?? ''))}
				{@const key = 'news:' + row.w.wish + ':' + row.at}
				<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
				<p
					class="news-line"
					class:selected={b.selected === key}
					data-key={key}
					onclick={() => !b.phone && b.choose(key, null)}
				>
					{row.resident ? 'brnrd closed' : 'Made'} · {row.w.thread ?? 'conversation'} · {row.result
						.line || row.w.line}
				</p>
			{/each}
		{/if}
	</div>
{:else if place === 'made'}
	<Made {made} />
{/if}

<style>
	.ask-steps {
		margin: 8px 0;
		padding-inline-start: 1.5em;
	}
	.ask-steps pre {
		margin: 4px 0;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		user-select: text;
	}
	.ask-steps button {
		min-height: 36px;
		text-decoration: underline;
	}
	/* The phone's places stand at every width: the first screen on a phone, the first column on a desktop. */
	.call-group,
	.news-line {
		margin: 8px 0 4px;
		color: #666;
		font-size: 13px;
	}
	.phone-places {
		display: flex;
		padding: 8px 10px;
		gap: 8px;
		border-bottom: 1px solid #ccc;
	}
	.phone-places button {
		display: flex;
		flex: 1;
		align-items: center;
		justify-content: center;
		gap: 5px;
		border: 1px solid #ccc;
		padding: 8px 4px;
		white-space: nowrap;
	}
	.phone-places button[aria-pressed='true'] {
		background: #171717;
		color: #fff;
		border-color: #222;
		font-weight: 700;
	}
	.phone-feed.messages {
		display: block;
	}
	.phone-feed h3 {
		font-size: 13px;
		margin: 14px 0 7px;
	}
	.list-heading {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin: 8px 0 2px;
	}
	.list-heading h3 {
		margin: 0;
	}
	.list-heading .order-toggle {
		min-height: 28px;
		color: #555;
		font-size: 11px;
		text-decoration: underline;
	}
	.phone-feed .phone-goal {
		display: grid;
		width: 100%;
		grid-template-columns: minmax(0, 1fr) auto;
		gap: 4px 8px;
		padding: 9px 0;
		border-bottom: 1px solid #ddd;
	}
	.goal-stands {
		grid-row: 2;
		grid-column: 1 / -1;
		font-size: 13px;
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		overflow: hidden;
	}
	.phone-goal small {
		grid-column: 2;
		grid-row: 1;
		align-self: center;
	}
	.phone-goal small,
	.trail {
		color: #555;
	}
	.phone-feed article {
		border: 1px solid #ddd;
		border-left: 4px solid var(--thread-colour);
		padding: 10px;
		margin: 0 0 9px;
		overflow-wrap: anywhere;
	}
	.card-head {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
		flex-wrap: wrap;
		gap: 4px 10px;
		font-size: 12px;
	}
	.card-head .thread-name {
		color: var(--thread-colour);
		font-weight: 700;
	}
	.trail {
		display: flex;
		align-items: baseline;
		gap: 2px 6px;
		margin-top: 6px;
		font-size: 11px;
	}
	.trail button {
		min-height: 34px;
		white-space: nowrap;
		text-decoration: underline;
	}
	.trail .trail-wish {
		overflow: hidden;
		text-overflow: ellipsis;
		min-width: 0;
	}
	.card-head button {
		min-height: 28px;
	}
	.phone-feed article p {
		margin: 8px 0;
		white-space: pre-wrap;
	}
	.phone-feed article.ask {
		background: #fdeeec;
		--mark-paper: #fdeeec;
	}
	.phone-feed .support {
		color: #555;
	}
	.phone-result :global(.result-strip) {
		display: flex;
		width: 100%;
		gap: 5px;
		align-items: baseline;
		padding: 6px;
		margin-bottom: 8px;
		border: 1px solid #ccc;
		color: inherit;
		font-size: 11px;
	}
	/* The card breaks long words anywhere, so the two labels must not shrink to a letter a line. */
	.phone-result :global(.rs-kind),
	.phone-result :global(.rs-go) {
		flex: none;
		white-space: nowrap;
	}
	.phone-result :global(.rs-line) {
		min-width: 0;
		text-align: left;
	}
	.phone-result :global(.rs-go) {
		margin-left: auto;
	}
	.ask-feedback {
		margin: 0;
		font-weight: 600;
	}
	.ask-error {
		margin-top: 8px;
		color: #a5221b;
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
	}
	.actions button,
	.phone-feed .clear {
		padding: 6px 9px;
		border: 1px solid #aaa;
	}
	.actions button:first-child {
		border-color: #171717;
		background: #171717;
		color: white;
		font-weight: 700;
	}
	.ask .actions button:first-child {
		border-color: #a5221b;
		background: #a5221b;
	}
	/* the item he picked on a desktop: its thread stands in the thread column */
	.phone-feed article.selected {
		outline: 2px solid #1f5fd1;
		outline-offset: 1px;
	}
	.news-line.selected {
		background: #eef3fc;
		color: #171717;
	}
	@media (min-width: 800px) {
		.phone-feed article:not(.selected),
		.news-line {
			cursor: pointer;
		}
	}
</style>
