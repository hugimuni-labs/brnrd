<script lang="ts">
	import { tick, untrack } from 'svelte';
	import type { Letter } from '../types.ts';
	import { board } from './board.svelte.ts';
	import YouAndMe from './YouAndMe.svelte';

	const b = board();
	const pages = $derived(b.model?.conversation ?? []);
	let first = $state<number | null>(null);
	let loaded = $state.raw(new Map<string, { hash: string; letters: Letter[] }>());
	let pane = $state<HTMLElement>();
	let error = $state(false);
	let retry = $state(0);
	let older = $state(false);
	let landed = $state(false);

	const letters = $derived.by(() => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- temporary deduplication for this derivation
		const rows = new Map<string, Letter>();
		for (const [name] of pages)
			for (const letter of loaded.get(name)?.letters ?? []) rows.set(letter.id, letter);
		for (const letter of b.pending) if (!rows.has(letter.id)) rows.set(letter.id, letter);
		return [...rows.values()];
	});
	const earliest = $derived(first ?? pages.length - 1);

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

	function previous() {
		if (earliest <= 0 || older || !landed) return;
		older = true;
		first = earliest - 1;
	}
</script>

<div
	class="conversation-messages messages"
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
	{:else if earliest > 0}
		<button class="chat-page" type="button" onclick={previous} disabled={older}>
			{older ? 'Loading…' : 'Older messages'}
		</button>
	{/if}
	<YouAndMe {letters} loading={!landed && !!pages.length && !error} />
</div>
