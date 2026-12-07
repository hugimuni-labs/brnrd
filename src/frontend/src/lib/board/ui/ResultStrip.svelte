<script lang="ts">
	import type { Strip } from '../calls.ts';
	let { strip, onOpen }: { strip: Strip; onOpen?: () => void } = $props();
</script>

{#if strip.kind === 'link'}
	<!-- an outbound link opens in the browser, so there is no sheet to roll up -->
	<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- an external link -->
	<a class="result-strip" data-strip="link" href={strip.ref} target="_blank" rel="noopener"
		><span class="rs-kind">{strip.label}</span><span class="rs-line"
			>{strip.detail ? strip.detail + ' · ' : ''}{strip.host}</span
		><span class="rs-go">↗</span></a
	>
{:else if onOpen}
	<button type="button" class="result-strip" data-strip={strip.kind} onclick={() => onOpen()}
		><span class="rs-kind">{strip.label}</span><span class="rs-line"
			>{strip.detail || strip.ref}</span
		><span class="rs-go">open ▸</span></button
	>
{/if}
