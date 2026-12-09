<script lang="ts">
	// A message's text with its http(s) addresses as links that open in a new tab (his draft-bae96b7f). Runs, never
	// HTML. A press on a link opens it and nothing else: the message it sits in keeps its own press.
	import { links } from '../text.ts';
	let { text }: { text: string } = $props();
</script>

{#each links(text) as r, i (i)}{#if r.href}<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- an address in a message, outside the app --><a
			class="msg-link"
			href={r.href}
			target="_blank"
			rel="noopener noreferrer"
			onclick={(e) => e.stopPropagation()}
			onkeydown={(e) => e.stopPropagation()}>{r.text}</a
		>{:else}{r.text}{/if}{/each}
