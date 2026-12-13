<script lang="ts">
	import Mark from '../../Mark.svelte';
	import { placeWord, type PlaceMark } from '../../marks.ts';
	import { placesOrder } from '../focus.ts';
	import { attemptSummary } from '../overview.ts';
	import YoursCard from './YoursCard.svelte';
	import Made from './Made.svelte';
	import { isSent, madeFromView, madeRows, type MadeRow } from '../made.ts';
	import { board } from './board.svelte.ts';

	let { place = $bindable(), picked = $bindable() }: { place: PlaceMark; picked: string | null } =
		$props();
	const b = board();
	// Inside the iPhone app (apps/ios BoardWeb.swift) the board is the whole app: the app's own settings (alerts,
	// sign-out) open from the first screen. A browser has no `brnrdApp` and shows no such button.
	const app = (globalThis as unknown as { brnrdApp?: { settings: () => void } }).brnrdApp;
	let oldestFirst = $state(false);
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
	const cards = $derived(placesOrder(b.lists, !!b.model?.yours));
	// The tab in front of the person is seen: its badge clears on every screen (server-ui design §4).
	$effect(() => {
		if (b.counts[place] && b.visible) void b.seen(place);
	});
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
	// With view/made held, the loom's rows and order (server-ui step 6); without, the web's own.
	const made = $derived(madeFromView(madeRows(wishes, b.letters), b.model?.made, wishes));
	// News on Yours stays what was judged; a thing sent to read is in Made only.
	const judged = $derived(made.filter((r): r is MadeRow => !isSent(r)));
	const tabs = $derived<PlaceMark[]>(
		made.length || place === 'made' ? ['yours', 'work', 'made'] : ['yours', 'work']
	);
	// A desktop picks a card by a click anywhere on it that is not one of its buttons or links (desk-flow §3).
	const onCard = (e: MouseEvent, key: string, thread: string, wish: string) => {
		if ((e.target as Element).closest('button, a, input, textarea, select, label')) return;
		b.choose(key, thread, wish);
	};
	function age(moved: string) {
		const n = Math.max(0, Math.floor((Date.now() - Date.parse(moved)) / 86_400_000));
		return n ? `${n} ${n === 1 ? 'day' : 'days'} still` : 'moved today';
	}
</script>

{#snippet callRows(rows: typeof cards)}
	{#each rows as { call, thread } (call.wish + ':' + (call.delivery_id ?? ''))}
		<YoursCard {call} {thread} onCopy={copyStep} onPick={onCard} />
	{/each}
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
				if (tab !== 'yours') oldestFirst = false;
				place = tab;
			}}
		>
			<Mark m={{ place: tab }} />
			{placeWord(tab)}
			{#if tab === 'yours'}<strong>{current}</strong>{/if}
			{#if tab !== place && b.counts[tab]}<em class="new">{b.counts[tab]} new</em>{/if}
		</button>
	{/each}
	{#if app}<button type="button" class="app-settings" onclick={() => app.settings()}
			>Settings</button
		>{/if}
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
				onclick={() => {
					picked = goal.id;
					b.choose('goal:' + goal.id, null);
				}}
			>
				<b><Mark m={{ kind: 'goal', state: 'one' }} /> {goal.id}</b>
				<span class="goal-stands">{goal.stands || goal.now}</span>
				<small>{goal.moved ? age(goal.moved) + ' · ' : ''}you {count(goal.id)}</small>
				{#if attemptSummary(goal)}<span class="goal-attempts">{attemptSummary(goal)}</span>{/if}
			</button>
		{/each}
		{#each visibleGroups as { goal, rows }, index (goal)}
			<div class="list-heading">
				<h3>{goal ?? 'No goal'}</h3>
				{#if index === 0}
					<button type="button" class="order-toggle" onclick={() => (oldestFirst = !oldestFirst)}>
						{oldestFirst ? 'oldest first' : 'newest first'}
					</button>
				{/if}
			</div>
			{#each ['verdict', 'ask'] as kind (kind)}
				{@const lane = (oldestFirst ? [...rows].reverse() : rows).filter(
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
		{#if judged.length}
			<div class="list-heading">
				<h3>News</h3>
				<button type="button" class="order-toggle" onclick={() => (place = 'made')}>See Made</button
				>
			</div>
			{#each judged.slice(0, 3) as row (row.w.wish + row.at + (row.result.delivery_id ?? ''))}
				{@const key = 'news:' + row.w.wish + ':' + row.at}
				<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
				<p
					class="news-line"
					class:selected={b.selected === key}
					data-key={key}
					onclick={() => b.choose(key, row.w.thread ?? 'inbox', row.w.wish)}
				>
					{row.resident ? 'brnrd closed' : 'Made'} ·{#if row.w.thread && row.w.thread !== 'inbox'}
						{row.w.thread} ·{/if}
					{row.result.line || row.w.line}
				</p>
			{/each}
		{/if}
	</div>
{:else if place === 'made'}
	<Made {made} />
{/if}

<style>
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
	.phone-places .app-settings {
		flex: 0 0 auto;
		border-color: transparent;
		color: #666;
	}
	@media (max-width: 799px) {
		.phone-places {
			flex-wrap: wrap;
			gap: 4px;
			padding: 6px;
		}
		.phone-places button {
			flex: 1 0 auto;
		}
		.phone-places .app-settings {
			flex: 1 0 auto;
		}
	}
	.phone-places .new {
		font-style: normal;
		font-size: 12px;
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
	.phone-goal small {
		color: #555;
	}
	.goal-attempts {
		grid-row: 3;
		grid-column: 1 / -1;
		font-size: 12px;
		color: #555;
	}
	.phone-feed .clear {
		padding: 6px 9px;
		border: 1px solid #aaa;
	}
	.news-line.selected {
		background: #eef3fc;
		color: #171717;
	}
	@media (min-width: 800px) {
		.news-line {
			cursor: pointer;
		}
	}
</style>
