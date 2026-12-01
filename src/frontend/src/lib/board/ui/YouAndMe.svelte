<script lang="ts">
	import { tick } from 'svelte';
	import { SvelteSet } from 'svelte/reactivity';
	import { board } from './board.svelte.ts';
	import { CLAMP_LINES, conversation, timeLabel } from '../youandme.ts';

	const b = board();
	const says = $derived(conversation(b.letters));
	// each opened message stays open until tapped again; a reload starts them all closed
	const opened = new SvelteSet<string>();
	let root = $state<HTMLElement>();
	let lastId = '';

	const long = (body: string) => body.split('\n').length > CLAMP_LINES || body.length > 320;
	const toggle = (id: string) => (opened.has(id) ? opened.delete(id) : opened.add(id));

	// Like a chat: it opens at the bottom, and a new message at the bottom takes the reader there unless they have
	// scrolled up to read.
	$effect(() => {
		const id = says.at(-1)?.letter.id ?? '';
		if (!root || id === lastId) return;
		const first = !lastId;
		lastId = id;
		const scroller = root.parentElement;
		if (!scroller) return;
		const near = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 160;
		if (first || near) tick().then(() => (scroller.scrollTop = scroller.scrollHeight));
	});
</script>

<div class="you" bind:this={root} aria-label="You and me">
	{#each says as { letter, his } (letter.id)}
		{@const open = opened.has(letter.id)}
		<article class:his class:open>
			<button
				type="button"
				class="say"
				aria-expanded={open}
				onclick={() => toggle(letter.id)}
				title="Tap for details"
			>
				<span class="body" class:clamp={!open}>{letter.body}</span>
				<span class="at"
					>{timeLabel(letter.at, b.now)}{#if !open && long(letter.body)}<span class="more"
							>&ensp;· more</span
						>{/if}</span
				>
			</button>
			{#if open}
				<dl>
					{#if letter.threads?.length}<dt>Thread</dt>
						<dd>{letter.threads.join(', ')}</dd>{/if}
					<dt>Letter</dt>
					<dd>{letter.id}</dd>
					{#if letter.to}<dt>To</dt>
						<dd>{letter.to}</dd>{/if}
					{#each letter.wishes ?? [] as wish (wish.wish)}
						<dt>Wish</dt>
						<dd>{wish.line} · {wish.state}</dd>
					{/each}
				</dl>
			{/if}
		</article>
	{:else}
		<p class="none">
			{b.model ? 'No messages yet.' : 'Loading…'}
		</p>
	{/each}
</div>

<style>
	.you {
		display: flex;
		flex-direction: column;
		gap: 0.6rem;
		max-width: 64ch;
		margin: 0 auto;
		font-size: 16px;
		line-height: 1.45;
	}
	article {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		max-width: 88%;
		overflow-wrap: anywhere;
	}
	article.his {
		align-self: flex-end;
		align-items: flex-end;
	}
	.say {
		display: block;
		width: 100%;
		min-height: 44px;
		padding: 0.5rem 0.75rem;
		text-align: left;
		border: 1px solid #ccc;
		border-radius: 0.75rem 0.75rem 0.75rem 0.2rem;
		background: #f4f4f4;
	}
	.his .say {
		color: white;
		border-color: #171717;
		border-radius: 0.75rem 0.75rem 0.2rem 0.75rem;
		background: #171717;
	}
	.body {
		display: block;
		white-space: pre-wrap;
	}
	.body.clamp {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 6;
		line-clamp: 6;
		overflow: hidden;
	}
	.at {
		display: block;
		margin-top: 0.25rem;
		font-size: 12px;
		opacity: 0.7;
	}
	dl {
		margin: 0.25rem 0.5rem 0;
		font-size: 12px;
		color: #555;
	}
	dt {
		font-weight: bold;
	}
	dd {
		margin: 0 0 0.3rem;
	}
	.none {
		color: #666;
	}
</style>
