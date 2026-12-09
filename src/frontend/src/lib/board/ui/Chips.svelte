<script lang="ts">
	// A text with its &refs and bare ids as chips; each opens its bead; its http(s) addresses as links. Runs, never HTML.
	import { chips } from '../text.ts';
	import { board } from './board.svelte.ts';
	import Linked from './Linked.svelte';
	let { text }: { text: string } = $props();
	const b = board();
</script>

{#each chips(text) as r, i (i)}{#if 'bead' in r}<button
			type="button"
			class="ref"
			title={r.amp ? `trace ${r.text}` : `open ${r.bead}`}
			onclick={(e) => {
				e.stopPropagation();
				b.openThing(r.bead);
			}}
			>{r.text}{#if b.missed === r.bead}<span class="missed"> · not on the board</span>{/if}</button
		>{:else}<Linked text={r.text} />{/if}{/each}
