<script lang="ts">
	// Made on a phone: finished things by day, newest day first, with a search and one row of chips that scrolls
	// sideways. A row is its title and one meta line; a tap opens the rest (verdict, cost, trail, Correct). The title of
	// a thing sent to read (a page, a doc, a picture) opens the thing itself; its trail is the letter that carried it.
	import { iosApp } from '$lib/iosApp';
	import { verdictWord } from '../item.ts';
	import { costKinds, costMissing, costShort } from '../cost.ts';
	import Mark from '../../Mark.svelte';
	import { hm, threadColour } from '../text.ts';
	import {
		dayWord,
		isSent,
		kindName,
		madeChips,
		madeFilter,
		madeKey,
		madeKind,
		type Chip,
		type Made,
		type Sent
	} from '../made.ts';
	import { BASE } from '../parts.ts';
	import type { Wish } from '../types.ts';
	import { board } from './board.svelte.ts';
	import Rounds from './Rounds.svelte';

	let { made, decision }: { made: Made[]; decision: import('svelte').Snippet } = $props();
	const b = board();
	let query = $state('');
	let chip = $state<Chip | null>(null);
	const byLetter = $derived(new Map(b.letters.map((l) => [l.id, l])));
	const chips = $derived(madeChips(made));
	const rows = $derived(madeFilter(made, query, chip));
	const days = $derived([...new Set(rows.map((x) => x.at.slice(0, 10)))]);

	function source(w: Wish) {
		// A person's letter first: the root of a cited reply, else a cited letter, else one he wrote on the wish.
		const cited = (w.says ?? []).map((s) => byLetter.get(s.id)).filter((l) => l != null);
		const roots = cited.map((l) => (l.re ? (byLetter.get(l.re) ?? l) : l));
		return (
			roots.find((l) => l.person) ??
			cited.find((l) => l.person) ??
			cited[0] ??
			w.letters?.map((id) => byLetter.get(id)).find((l) => l?.person)
		);
	}
	// The thing itself: its page or file, else the file the letter attached; none when a page is gone.
	const hrefOf = (s: Sent) => s.url ?? (s.sha ? `${BASE}/file/${s.sha}` : undefined);
	// A tap opens the row's rest under it (verdict, cost, trail, Correct) and closes it again; it stays open when he
	// follows a trail and comes back. On a desktop it also opens the thread beside, as before.
	function tap(e: MouseEvent, key: string, thread: string, wish?: string) {
		if ((e.target as Element).closest('button, a, input')) return;
		b.madeOpen = b.madeOpen === key ? null : key;
		if (!b.phone) b.choose(key, thread, wish);
	}
</script>

<div class="messages phone-feed made" aria-label="Made">
	{@render decision()}
	<input
		class="search"
		type="search"
		aria-label="Search Made"
		placeholder="search made…"
		bind:value={query}
	/>
	{#if chips.length}
		<div class="chips" role="group" aria-label="Filter Made">
			<button type="button" aria-pressed={!chip} onclick={() => (chip = null)}>all</button>
			{#each chips as c (c.axis + c.id)}
				<button
					type="button"
					data-made-chip={c.id}
					aria-pressed={chip?.id === c.id && chip.axis === c.axis}
					onclick={() => (chip = chip?.id === c.id && chip.axis === c.axis ? null : c)}
				>
					{#if c.axis === 'verdict'}<Mark
							m={{ kind: 'verdict', state: c.id as 'agree' | 'correct' | 'drop' }}
						/>{/if}{c.word}</button
				>
			{/each}
		</div>
	{/if}
	{#each days as day (day)}
		<h3 class="day">{dayWord(day)}</h3>
		{#each rows.filter((x) => x.at.startsWith(day)) as row (madeKey(row))}
			{@const key = madeKey(row)}
			{@const shown = b.madeOpen === key}
			{#if isSent(row)}
				{@const s = row.sent}
				{@const href = hrefOf(s)}
				<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
				<article
					class="made-row sent"
					class:open={shown}
					class:selected={b.selected === key}
					data-key={key}
					data-made-sent={s.kind}
					onclick={(e) => tap(e, key, s.thread)}
					style:--thread-colour={threadColour(s.thread)}
				>
					<Mark m={{ kind: 'delivery', state: 'done' }} />
					<div class="made-body">
						{#if href}
							<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- the thing itself, outside the app -->
							<a
								class="title"
								{href}
								target="_blank"
								rel="external noopener"
								onclick={(e) => {
									if (iosApp() && s.sha && !s.url && s.kind === 'file') {
										e.preventDefault();
										const file = byLetter.get(s.letter)?.blobs?.find((f) => f.sha === s.sha);
										b.attachment = { url: href, name: file?.name || s.title };
									}
								}}>{s.title}</a
							>
						{:else}
							<b class="title">{s.title}</b>
						{/if}
						<div class="meta">
							<span class="kind">{kindName(s.kind)}</span>
							<span aria-hidden="true">·</span>
							<button type="button" class="thread-name" onclick={() => b.choose(key, s.thread)}
								>{s.thread === 'inbox' ? 'conversation' : s.thread}</button
							>
							<span aria-hidden="true">·</span>
							<time datetime={row.at}>{row.at.slice(11, 16)}</time>
						</div>
						{#if shown}
							<div class="details">
								{#if s.gone}<div class="closure">{s.gone}</div>{/if}
								<div class="trail" role="group" aria-label="Trace this work">
									<button type="button" data-trail="letter" onclick={() => b.openThing(s.letter)}
										>letter {hm(row.at)}</button
									>
								</div>
							</div>
						{/if}
					</div>
				</article>
			{:else}
				{@const { w, result, at, as, resident, evidence } = row}
				{@const kind = kindName(madeKind(result))}
				{@const letter = source(w)}
				{@const open = () =>
					b.openThing(w.wish, undefined, result.delivery_id ?? w.wish + ':delivery')}
				<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
				<article
					class="made-row"
					class:open={shown}
					class:selected={b.selected === key}
					data-key={key}
					onclick={(e) => tap(e, key, w.thread ?? 'inbox', w.wish)}
					data-made-wish={w.wish}
					style:--thread-colour={threadColour(w.thread ?? 'inbox')}
				>
					<Mark m={{ kind: 'delivery', state: 'done' }} />
					<div class="made-body">
						<b class="title">{result.line || w.line}</b>
						<div class="meta">
							{#if result.kind}<span class="kind">{kind}</span>
								<span aria-hidden="true">·</span>{/if}
							{#if w.thread}
								{@const thread = w.thread}
								<button
									type="button"
									class="thread-name"
									onclick={() => b.choose(key, thread, w.wish)}
									>{thread === 'inbox'
										? 'conversation'
										: b.demo
											? (b.model?.threads.find((t) => t.id === thread)?.title ?? thread)
											: thread}</button
								>
								<span aria-hidden="true">·</span>
							{/if}
							<time datetime={at}>{at.slice(11, 16)}</time>
						</div>
						{#if shown}
							<div class="details">
								{#if resident}
									<div class="closure">
										<Mark m={{ kind: 'letter', state: 'res' }} /> brnrd closed it
										{#if evidence}<span class="evidence">{evidence}</span>{/if}
									</div>
								{:else if as}
									<div class="closure">{verdictWord(as)}</div>
								{/if}
								{#if result.cost}
									{@const cost = result.cost}
									{@const missing = costMissing(cost)}
									<div class="cost" data-cost>
										cost {costShort(cost)}
										<span>{costKinds(cost)}</span>
										{#if missing}<span>{missing}</span>{/if}
									</div>
								{/if}
								<div class="trail" role="group" aria-label="Trace this work">
									{#if letter}
										<button type="button" data-trail="letter" onclick={() => b.openThing(letter.id)}
											>letter {hm(letter.at)}</button
										>
										<span aria-hidden="true">·</span>
									{/if}
									<button
										type="button"
										data-trail="wish"
										class="trail-wish"
										title={w.line}
										onclick={() => b.openThing(w.wish)}>wish “{w.line}”</button
									>
									{#if b.demo && result.ref?.startsWith('demo/')}
										<button
											type="button"
											class="demo-open-result"
											onclick={() => (b.demoResult = result.ref ?? null)}>Open result</button
										>
									{/if}
									{#if result.kind}
										<span aria-hidden="true">·</span>
										<button type="button" data-trail="this" onclick={open}>{kind}</button>
									{/if}
								</div>
								<Rounds {w} />
								{#if resident}
									{#if b.askReceipt(w.wish)}
										<p role="status">{b.askReceipt(w.wish)}</p>
									{:else}
										<button
											type="button"
											class="correct"
											disabled={b.sending.has(w.wish)}
											onclick={() =>
												b.actOnAsk(w.wish, w.thread ?? 'inbox', 'reopen', w.verdict?.id)}
											>Reopen</button
										>
									{/if}
									{#if b.askErrors.get(w.wish)}<p role="alert">{b.askErrors.get(w.wish)}</p>{/if}
								{:else}
									<button
										type="button"
										class="correct"
										onclick={() => b.answer(w.wish, 'correct', result.delivery_id)}>Correct</button
									>
								{/if}
							</div>
						{/if}
					</div>
				</article>
			{/if}
		{/each}
	{:else}
		<p>{made.length ? 'Nothing made matches.' : 'Nothing made yet.'}</p>
	{/each}
</div>

<style>
	/* Made stands at every width, as on the phone */
	.made {
		display: block;
		padding: 8px 10px 16px;
	}
	.made > * {
		flex: none;
	}
	.search {
		width: 100%;
		min-height: 44px;
		border: 1px solid #ccc;
		padding: 0 9px;
		font: inherit;
	}
	.chips {
		display: flex;
		gap: 6px;
		margin: 8px -10px 0;
		padding: 0 10px 4px;
		overflow-x: auto;
		white-space: nowrap;
		scrollbar-width: none;
	}
	/* .brd .overview button clears borders and colours on every button; these read as buttons */
	.made .chips button {
		display: inline-flex;
		min-height: 32px;
		flex: none;
		align-items: center;
		gap: 3px;
		border: 1px solid #ccc;
		padding: 3px 7px;
		font-size: 12px;
	}
	.made .chips button[aria-pressed='true'] {
		background: #171717;
		color: #fff;
		border-color: #222;
	}
	.day {
		margin: 14px 0 2px;
		font-size: 13px;
		font-weight: 600;
	}
	/* A row is its title (two lines at most) and one meta line: kind, thread, time. A tap opens the rest under it:
	   the verdict, cost, trail and Correct. self threads/made-shelf, step 2. */
	.made-row {
		display: grid;
		grid-template-columns: 14px minmax(0, 1fr);
		column-gap: 6px;
		align-items: start;
		border-bottom: 1px solid #ddd;
		border-left: 3px solid var(--thread-colour);
		padding: 7px 8px 6px 7px;
		font-size: 13px;
	}
	.made-row > :global(:first-child) {
		margin-top: 3px;
	}
	.made-body {
		min-width: 0;
	}
	.title {
		display: -webkit-box;
		overflow: hidden;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		font-weight: 700;
		line-height: 1.3;
		overflow-wrap: anywhere;
		color: inherit;
		text-decoration: none;
	}
	.made-row.open .title {
		display: block;
	}
	.kind {
		color: #666;
		flex: none;
	}
	.closure,
	.evidence {
		font-size: 12px;
		color: #666;
		overflow-wrap: anywhere;
	}
	.evidence {
		display: block;
	}
	.meta {
		display: flex;
		align-items: center;
		gap: 5px;
		min-width: 0;
		color: #666;
		font-size: 12px;
		white-space: nowrap;
	}
	.meta button {
		min-height: 26px;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.made .meta .thread-name {
		flex: 0 1 auto;
		min-width: 0;
		color: var(--thread-colour);
		font-weight: 600;
	}
	.details {
		display: grid;
		gap: 2px;
		padding: 2px 0 4px;
	}
	.cost {
		color: #666;
		font-size: 12px;
		overflow-wrap: anywhere;
	}
	.cost span {
		display: block;
	}
	.trail button {
		min-height: 30px;
	}
	.trail {
		display: flex;
		flex-wrap: nowrap;
		align-items: center;
		min-width: 0;
		column-gap: 4px;
		font-size: 12px;
	}
	.trail > * {
		flex: none;
	}
	.trail button {
		text-decoration: underline;
		text-underline-offset: 2px;
	}
	.made .trail .trail-wish {
		flex: 0 1 auto;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.made .made-row .correct {
		justify-self: start;
		min-height: 36px;
		border: 1px solid #ccc;
		padding: 0 9px;
		font-size: 12px;
	}
	.made .made-row.selected {
		outline: 2px solid #1f5fd1;
		outline-offset: -2px;
		background: #f4f7fd;
	}
	.made-row {
		cursor: pointer;
	}
</style>
