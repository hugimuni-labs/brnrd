<script lang="ts">
	import { SvelteSet } from 'svelte/reactivity';
	import { board } from './board.svelte.ts';
	import { CLAMP_LINES, dayLabel, timeLabel } from '../youandme.ts';
	import { byAt, dated } from '../text.ts';
	import Thumbs from './Thumbs.svelte';
	import { replyGesture } from './reply.ts';
	import type { Activity, Letter } from '../types.ts';

	let {
		letters,
		events = [],
		loading = false
	}: { letters: Letter[]; events?: Activity[]; loading?: boolean } = $props();
	const b = board();
	const items = $derived(
		[
			...letters.filter(dated).map((letter) => ({ id: letter.id, at: letter.at, letter })),
			...events.filter(dated).map((event, i) => ({ id: 'event-' + i, at: event.at, event }))
		].sort(byAt)
	);
	const opened = new SvelteSet<string>();
	// the loom sends no `body` for a letter with no words (a picture alone): nothing to clamp
	const long = (body = '') => body.split('\n').length > CLAMP_LINES || body.length > 200;
	const toggle = (id: string) => (opened.has(id) ? opened.delete(id) : opened.add(id));
	const eventLabel: Record<Activity['kind'], string> = {
		delivered: 'Result sent',
		ask: 'Asked you',
		agree: 'You accepted it',
		correct: 'You asked for a change',
		merged: 'Merged',
		opened: 'Pull request opened'
	};
	const day = (at: string) => new Date(at).toDateString();
	// his reply names my message by `re`: its first words, one line above his own
	const answered = (re: string) =>
		(letters.find((l) => l.id === re || l.id === 'letter:' + re) ?? b.model?.byId.get(re))?.body;
	const mine = (l: Letter) => !l.person && !l.notice && l.from !== 'loom';
</script>

<div class="you">
	{#each items as item, i (item.id)}
		{#if i === 0 || day(items[i - 1].at) !== day(item.at)}
			<div class="day">{dayLabel(item.at, b.now)}</div>
		{/if}
		{#if 'letter' in item && item.letter}
			{@const letter = item.letter}
			{@const open = opened.has(letter.id)}
			<article
				class:his={letter.person}
				class:open
				class:highlight={b.highlight === letter.id}
				data-letter={letter.id}
				use:replyGesture={mine(letter) ? () => b.startReply(letter) : null}
			>
				<!-- a div, not a button: a held mouse selects text in a div in every engine, and in no WebKit button -->
				<div
					class="say"
					role="button"
					tabindex="0"
					aria-expanded={open}
					onclick={() => String(getSelection() ?? '') || toggle(letter.id)}
					onkeydown={(e) => {
						if (e.target !== e.currentTarget || (e.key !== 'Enter' && e.key !== ' ')) return;
						e.preventDefault();
						toggle(letter.id);
					}}
				>
					<span class="at">{timeLabel(letter.at, b.now)}</span>
					{#if letter.person && letter.re && answered(letter.re)}<span class="quote-line"
							>{answered(letter.re)}</span
						>{/if}
					{#if letter.body}<span class="body" class:clamp={!open}>{letter.body}</span>{/if}
					{#if !open && long(letter.body)}<span class="more">More</span>{/if}
				</div>
				{#if letter.person}<Thumbs id={letter.id} />{/if}
				{#if mine(letter)}<button
						type="button"
						class="reply-to"
						aria-label="Reply to this message"
						title="Reply to this message"
						onclick={() => b.startReply(letter)}>↩</button
					>{/if}
				{#if open}
					<div class="details">
						{#if letter.threads?.length}<span>{letter.threads.join(', ')}</span>{/if}
						<span>{letter.id}</span>
						{#if letter.re}<span>Reply to {letter.re}</span>{/if}
						{#if letter.page}
							<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- an external live page -->
							<a href={letter.page.url} target="_blank" rel="noopener noreferrer"
								>{letter.page.name}</a
							>
						{/if}
					</div>
				{/if}
			</article>
		{:else if 'event' in item && item.event}
			<div class="event">
				<span class="at">{timeLabel(item.at, b.now)}</span>{eventLabel[item.event.kind]}
			</div>
		{/if}
	{:else}
		<p class="none">{loading ? 'Loading…' : 'No messages yet.'}</p>
	{/each}
</div>

<style>
	.you {
		display: flex;
		flex-direction: column;
		gap: 12px;
		max-width: 62ch;
		margin: 0 auto;
		padding: 10px 22px 16px;
		font-family: system-ui, sans-serif;
		font-size: 15px;
		line-height: 1.4;
	}
	article {
		align-self: flex-start;
		min-width: 0;
		max-width: 86%;
		overflow-wrap: anywhere;
	}
	article.his {
		align-self: flex-end;
		text-align: right;
	}
	article {
		position: relative;
	}
	.quote-line {
		display: block;
		max-width: 100%;
		margin-bottom: 2px;
		padding-left: 7px;
		border-left: 2px solid #bbb;
		color: #60584d;
		font-size: 12px;
		text-align: left;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	/* a desktop pointer: the reply control shows on hover or keyboard focus; a phone has the swipe */
	.reply-to {
		position: absolute;
		top: 0;
		right: -28px;
		width: 26px;
		height: 26px;
		padding: 0;
		border: 1px solid #c9c1b5;
		border-radius: 13px;
		background: #fff;
		color: #60584d;
		opacity: 0;
	}
	article:hover .reply-to,
	.reply-to:focus-visible {
		opacity: 1;
	}
	@media not ((hover: hover) and (pointer: fine)) {
		.reply-to:not(:focus-visible) {
			position: absolute;
			width: 1px;
			height: 1px;
			overflow: hidden;
			clip-path: inset(50%);
		}
	}
	.say {
		display: block;
		min-height: 44px;
		width: 100%;
		padding: 0;
		text-align: inherit;
		font: inherit;
		color: inherit;
		border: 0;
		background: transparent;
		cursor: pointer;
		user-select: text;
		-webkit-user-select: text;
	}
	.at,
	.day,
	.more,
	.details {
		color: #60584d;
		font-size: 11px;
		letter-spacing: 0.08em;
	}
	.at {
		display: block;
		margin-bottom: 2px;
	}
	.day {
		text-align: center;
		text-transform: uppercase;
	}
	.body {
		display: block;
		padding: 2px 0 2px 10px;
		border-left: 2px solid #25211d;
		text-align: left;
		white-space: pre-wrap;
	}
	.his .body {
		padding: 8px 12px;
		background: #ece7df;
		border: 0;
		border-radius: 14px 14px 4px 14px;
	}
	.body.clamp {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 6;
		line-clamp: 6;
		overflow: hidden;
	}
	.more {
		text-transform: uppercase;
	}
	.details,
	.event {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 4px 10px;
		margin-top: 4px;
	}
	.event,
	.none {
		color: #60584d;
		font-size: 13px;
	}
</style>
