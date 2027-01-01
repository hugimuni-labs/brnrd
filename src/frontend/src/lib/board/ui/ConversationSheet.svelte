<script lang="ts">
	import { tick, untrack } from 'svelte';
	import { isChatQueued } from '../outbox.ts';
	import type { Letter } from '../types.ts';
	import { board } from './board.svelte.ts';
	import YouAndMe from './YouAndMe.svelte';

	let { onTimelineLetters }: { onTimelineLetters?: (letters: Letter[]) => void } = $props();
	const b = board();
	const pages = $derived(b.model?.conversation ?? []);
	let first = $state<number | null>(null);
	let loaded = $state.raw(new Map<string, { hash: string; letters: Letter[] }>());
	let pane = $state<HTMLElement>();
	let error = $state(false);
	let retry = $state(0);
	let older = $state(false);
	let landed = $state(false);
	let bottomOpening = $state(false);

	// A letter sent to brnrd while the chat is open stays until its page brings it back: the board drops it from
	// `pending` once the inbox echoes it, and the changed page loads a moment later.
	let sent = $state.raw(new Map<string, Letter>());
	$effect(() => {
		const mine = b.pending.filter((l) => l.threads?.includes('inbox'));
		const held = untrack(() => sent);
		if (mine.some((l) => !held.has(l.id)))
			sent = new Map([...held, ...mine.map((l) => [l.id, l] as const)]);
	});
	const letters = $derived.by(() => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- temporary deduplication for this derivation
		const rows = new Map<string, Letter>();
		for (const [name] of pages)
			for (const letter of loaded.get(name)?.letters ?? []) rows.set(letter.id, letter);
		const ids = [...rows.keys()];
		// a letter a trail led to (Board.openThing) is shown at its time even when its page is not loaded
		const traced = b.reach.get('inbox');
		const tracedLetter = traced ? b.model?.byId.get(traced) : undefined;
		if (tracedLetter && !ids.includes(tracedLetter.id)) rows.set(tracedLetter.id, tracedLetter);
		for (const letter of [...sent.values(), ...b.pending])
			if (
				letter.threads?.includes('inbox') &&
				!ids.some((id) => id === letter.id || id.endsWith(':' + letter.id))
			)
				rows.set(letter.id, letter);
		const echoed = new Set(
			[...rows.values()].flatMap((letter) =>
				letter.from_draft ? [letter.from_draft + ':' + (letter.body ?? '')] : []
			)
		);
		for (const q of b.outbox) {
			if (!isChatQueued(q) || echoed.has(q.id + ':' + q.body)) continue;
			rows.set(q.id, {
				id: q.id,
				from_draft: q.id,
				at: q.at,
				from: 'person:' + (b.model?.person ?? ''),
				person: true,
				threads: ['inbox'],
				body: q.body,
				desk: q.extra.desk,
				re: q.extra.re,
				wish: q.extra.wish,
				verdict: q.extra.verdict
			});
		}
		return [...rows.values()];
	});
	$effect(() => {
		onTimelineLetters?.(letters);
	});
	const earliest = $derived(first ?? pages.length - 1);
	// a traced letter belongs to the visit that traced it; a conversation column, where one stands, keeps its own
	$effect(
		() => () =>
			untrack(() => {
				if (!document.querySelector('[data-column="inbox"]')) b.reach.delete('inbox');
			})
	);

	$effect(() => {
		void retry;
		const from = Math.max(0, earliest);
		const held = untrack(() => loaded);
		const missing = pages.slice(from).filter(([name, hash]) => held.get(name)?.hash !== hash);
		if (!missing.length) return;
		let current = true;
		Promise.all(
			missing.map(
				async ([name, hash]) =>
					[name, { hash, letters: await b.store.conversationPage(name) }] as const
			)
		).then(
			async (entries) => {
				if (!current || !pane) return;
				const scroll = pane;
				const height = scroll.scrollHeight;
				const top = scroll.scrollTop;
				const pin = !landed || height - top - scroll.clientHeight < 60;
				if (!landed) bottomOpening = earliest > 0;
				loaded = new Map([...held, ...entries]);
				error = false;
				landed = true;
				await tick();
				if (older) scroll.scrollTop = top + scroll.scrollHeight - height;
				else if (pin) scroll.scrollTop = scroll.scrollHeight;
				older = false;
			},
			() => {
				if (current) error = true;
			}
		);
		return () => {
			current = false;
		};
	});
	// After opening a page, keep that window when a newer page appears.
	$effect(() => {
		if (first === null && pages.length) first = pages.length - 1;
	});

	// Layout can settle after a page arrives (fonts, images, expanded text).
	// Remember the reader's intent before growth changes the bottom gap.
	$effect(() => {
		if (!pane) return;
		const scroll = pane;
		let pinned = true;
		let anchor: Element | null = null;
		let anchorTop = 0;
		const remember = () => {
			pinned = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 60;
			const top = scroll.getBoundingClientRect().top;
			anchor =
				[...scroll.querySelectorAll('.chat-page, [data-letter], [data-ask-letter]')].find(
					(row) => row.getBoundingClientRect().bottom > top
				) ?? null;
			anchorTop = anchor?.getBoundingClientRect().top ?? 0;
		};
		let pressVersion = 0;
		const press = (event: Event) => {
			if (event instanceof KeyboardEvent && !['Enter', ' '].includes(event.key)) return;
			const row =
				event.target instanceof Element
					? event.target.closest('[data-letter], [data-ask-letter]')
					: null;
			if (!row || !scroll.contains(row)) return;
			anchor = row;
			anchorTop = row.getBoundingClientRect().top;
			pinned = false;
			const version = ++pressVersion;
			requestAnimationFrame(() =>
				requestAnimationFrame(() => {
					if (version === pressVersion) remember();
				})
			);
		};
		const resize = new ResizeObserver(() => {
			pressVersion++;

			if (pinned) scroll.scrollTop = scroll.scrollHeight;
			else if (anchor?.isConnected)
				scroll.scrollTop += anchor.getBoundingClientRect().top - anchorTop;
			remember();
		});
		const observe = () => {
			for (const child of scroll.children) resize.observe(child);
		};
		observe();
		const changes = new MutationObserver(observe);
		changes.observe(scroll, { childList: true });
		scroll.addEventListener('scroll', remember);
		scroll.addEventListener('click', press, true);
		scroll.addEventListener('keydown', press, true);
		return () => {
			resize.disconnect();
			changes.disconnect();
			scroll.removeEventListener('scroll', remember);
			scroll.removeEventListener('click', press, true);
			scroll.removeEventListener('keydown', press, true);
			pressVersion++;
		};
	});

	function previous() {
		if (earliest <= 0 || older || !landed) return;
		older = true;
		first = earliest - 1;
	}
</script>

<div
	class="conversation-messages messages"
	class:bottom-opening={bottomOpening}
	bind:this={pane}
	onscroll={() => {
		if (pane && pane.scrollTop < 80 && pane.scrollHeight > pane.clientHeight) previous();
	}}
>
	{#if error}
		<button
			class="chat-page"
			type="button"
			onclick={() => {
				error = false;
				retry++;
			}}>Couldn’t load messages. Try again</button
		>
	{:else if older || (!landed && pages.length)}
		<div class="chat-page history-loading" role="status">
			<span class="spinner" aria-hidden="true"></span>
			{older ? 'Loading older messages…' : 'Loading messages…'}
		</div>
	{:else if earliest > 0}
		<button class="chat-page" type="button" onclick={previous}>Older messages</button>
	{/if}
	<YouAndMe {letters} loading={!landed && !!pages.length && !error} />
</div>

<style>
	.conversation-messages {
		display: flex;
		flex-direction: column;
	}
	:global(.brd) .conversation-messages > :global(.you) {
		flex: 1 0 auto;
		justify-content: flex-start;
		margin-block-start: 0;
		width: 100%;
		box-sizing: border-box;
	}
	:global(.brd) .conversation-messages.bottom-opening > :global(.you) {
		justify-content: flex-end;
	}
	.conversation-messages > :global(.chat-page) {
		flex: none;
	}

	.history-loading {
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 0.5rem;
	}
	.spinner {
		width: 0.875rem;
		height: 0.875rem;
		border: 2px solid currentColor;
		border-inline-end-color: transparent;
		border-radius: 50%;
		animation: spin 0.8s linear infinite;
	}
	@keyframes spin {
		to {
			transform: rotate(1turn);
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.spinner {
			animation: none;
		}
	}
</style>
