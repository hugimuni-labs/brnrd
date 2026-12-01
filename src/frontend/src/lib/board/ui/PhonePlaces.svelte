<script lang="ts">
	import Mark from '../../Mark.svelte';
	import { kindWord, placeWord, WORDS, type PlaceMark } from '../../marks.ts';
	import { strip } from '../calls.ts';
	import ResultStrip from './ResultStrip.svelte';
	import { judgedDeliveries } from '../item.ts';
	import type { Wish } from '../types.ts';
	import { hm } from '../text.ts';
	import { board } from './board.svelte.ts';

	let { place = $bindable() }: { place: PlaceMark } = $props();
	const b = board();
	let picked = $state<string | null>(null);
	let newestFirst = $state(false);
	let deferred = $state<string[]>([]);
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
				rows: cards.filter((c) => (c.goal ?? null) === goal && !deferred.includes(c.call.wish))
			}))
			.filter(({ rows }) => rows.length)
	);

	const count = (goal: string) => cards.filter((c) => c.goal === goal).length;
	const current = $derived(picked ? count(picked) : cards.length);
	const made = $derived(judgedDeliveries(wishes, b.letters));
	const days = $derived([...new Set(made.map((x) => x.at.slice(0, 10)))]);
	const tabs = $derived<PlaceMark[]>(
		made.length || place === 'made' ? ['yours', 'work', 'made'] : ['yours', 'work']
	);
	const colours = ['#566d35', '#79498a', '#31725e', '#665346', '#58636a'];
	function threadColour(thread: string) {
		let hash = 0;
		for (const c of thread) hash = (hash * 31 + c.charCodeAt(0)) >>> 0;
		return colours[hash % colours.length];
	}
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
	function age(moved: string) {
		const n = Math.max(0, Math.floor((Date.now() - Date.parse(moved)) / 86_400_000));
		return n ? `${n} ${n === 1 ? 'day' : 'days'} still` : 'moved today';
	}
</script>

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
			onclick={() => {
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
		{#if picked}
			<button type="button" class="clear" onclick={() => (picked = null)}
				>Clear goal · {picked}</button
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
			{#each newestFirst ? [...rows].reverse() : rows as { call, thread } (call.wish + ':' + (call.delivery_id ?? ''))}
				{@const ask = call.kind === 'ask'}
				{@const own = byWish.get(call.wish)}
				{@const w = (ask && call.parent ? byWish.get(call.parent) : undefined) ?? own}
				{@const name = own?.thread || thread}
				{@const artifact = strip(call, wishes)}
				<article class:ask style:--thread-colour={threadColour(name)} data-yours-wish={call.wish}>
					<div class="card-head">
						<span
							><Mark
								m={ask ? { kind: 'ask', state: 'open' } : { kind: 'delivery', state: 'open' }}
							/>
							<span>{ask ? kindWord('ask') : WORDS.judge}</span></span
						>
						<button type="button" class="thread-name" onclick={() => b.go(name)}
							>{name === 'inbox' ? 'conversation' : name}</button
						>
					</div>
					{@render trail(w, ask ? 'ask' : 'delivery', () => b.openCall(call, thread))}
					<p>{call.line}</p>
					{#if call.result && call.result !== call.line && !artifact}<p class="support">
							{call.result}
						</p>{/if}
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
					<div class="actions">
						{#if ask}
							<button
								type="button"
								onclick={() => {
									b.fresh = null;
									b.startAnswer(call.wish);
								}}>Answer</button
							>
							<button
								type="button"
								onclick={() => {
									if (b.fresh === call.wish) b.fresh = null;
									deferred = [...deferred, call.wish];
								}}>Not now</button
							>
						{:else}
							<button
								type="button"
								data-act="agree"
								disabled={b.sending.has(call.wish)}
								onclick={() => b.answer(call.wish, 'agree', call.delivery_id)}>Agree</button
							>
							<button type="button" onclick={() => b.answer(call.wish, 'correct', call.delivery_id)}
								>Correct</button
							>
						{/if}
					</div>
				</article>
			{/each}
		{/each}
		{#if !current}<p>Nothing waiting for you.</p>{/if}
		{#if deferred.some((id) => cards.some((c) => c.call.wish === id))}
			<button type="button" class="clear" onclick={() => (deferred = [])}>Show deferred asks</button
			>
		{/if}
	</div>
{:else if place === 'made'}
	<div class="messages phone-feed" aria-label="Made">
		{#each days as day (day)}
			<h3>{day}</h3>
			{#each made.filter( (x) => x.at.startsWith(day) ) as { w, result } (result.delivery_id ?? result)}
				<article style:--thread-colour={threadColour(w.thread ?? 'inbox')}>
					<div class="card-head">
						<span><Mark m={{ kind: 'delivery', state: 'done' }} /> delivery · judged</span>
						{#if w.thread}
							{@const thread = w.thread}
							<button type="button" class="thread-name" onclick={() => b.go(thread)}
								>{thread === 'inbox' ? 'conversation' : thread}</button
							>
						{/if}
					</div>
					{@render trail(w, 'delivery', () =>
						b.openThing(w.wish, undefined, result.delivery_id ?? w.wish + ':delivery')
					)}
					<p>{result.line || w.line}</p>
				</article>
			{/each}
		{:else}
			<p>No judged deliveries available.</p>
		{/each}
	</div>
{/if}

<style>
	.phone-places,
	.phone-feed {
		display: none;
	}
	@media (max-width: 799px) {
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
		.phone-result :global(.rs-go) {
			margin-left: auto;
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
	}
</style>
