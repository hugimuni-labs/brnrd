<script lang="ts">
	// A person's letter with each `&w-<id>` tag shown as a link to the ask it answers: the ask's own first words, and a
	// press opens it on the board (its question, its choices, the one picked). A tag no ask line is known for reads "ask" and still opens it: the raw id is never shown.
	import { askRuns } from '../text.ts';
	import { allCalls } from '../calls.ts';
	import { board } from './board.svelte.ts';
	import Linked from './Linked.svelte';
	let { text = '' }: { text?: string } = $props();
	const b = board();
	const clip = (s: string) => (s.length > 48 ? s.slice(0, 47).trimEnd() + '…' : s);
	const words = (wish: string) => {
		const line = b.model?.wishes.find((w) => w.wish === wish)?.line;
		return line ? clip(line.replace(/\s+/g, ' ').trim()) : null;
	};
	function open(wish: string) {
		const call = allCalls(b.model?.threads ?? []).find((c) => c.kind === 'ask' && c.wish === wish);
		void (call ? b.openCall(call, 'inbox') : b.openThing(wish));
	}
</script>

{#each askRuns(text) as r, i (i)}{#if 'wish' in r}{@const line = words(r.wish)}<button
			type="button"
			class="ask-ref"
			data-ask-ref={r.wish}
			title={'open the ask ' + r.wish}
			onclick={(e) => {
				e.stopPropagation();
				open(r.wish);
			}}>{line ? 'ask · ' + line : 'ask'}</button
		>{:else}<Linked text={r.text} />{/if}{/each}

<style>
	.ask-ref {
		font: inherit;
		color: inherit;
		background: none;
		border: 0;
		border-bottom: 1px solid currentColor;
		padding: 0;
		cursor: pointer;
		text-align: left;
	}
</style>
