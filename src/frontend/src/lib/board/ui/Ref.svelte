<script lang="ts">
	// A result's or call's ref: a forge link when it names one (forgeHref), plain text otherwise. Its new tab is also
	// the layout's rule for every outbound link (outbound.ts).
	import { board } from './board.svelte.ts';
	import { forgeHref } from '../bead.ts';
	let { ref }: { ref?: string | null } = $props();
	const b = board();
	const ledger = $derived(ref && /^(?:w-[a-z0-9]+$|letter:|thread:|s-[a-z0-9-]+\/)/.test(ref));
	const href = $derived(forgeHref(ref));
</script>

{#if b.demo && ref?.startsWith('demo/')}
	<button class="ref" type="button" onclick={() => (b.demoResult = ref ?? null)}>Open result</button
	>
{:else if href && !b.demo}
	<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- an external link -->
	<a {href} target="_blank" rel="noopener">{ref}</a>{:else if ledger}<button
		class="ref"
		type="button"
		onclick={(event) => {
			event.stopPropagation();
			void b.openThing(ref!);
		}}
		>{ref}{#if b.missed === ref}<span class="missed"> · not on the board</span>{/if}</button
	>{:else}{ref || ''}{/if}
