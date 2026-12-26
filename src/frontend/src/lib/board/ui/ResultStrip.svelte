<script lang="ts">
	import { board } from './board.svelte.ts';
	import { selfFileHref } from '../bead.ts';
	import type { Strip } from '../calls.ts';
	let { strip, onOpen }: { strip: Strip; onOpen?: () => void } = $props();
	const b = board();
	const file = $derived(
		!b?.demo && strip.kind === 'file' ? selfFileHref(strip.ref, b?.model?.threads ?? []) : null
	);
</script>

{#if b?.demo && strip.ref.startsWith('demo/')}
	<button
		type="button"
		class="result-strip"
		data-strip={strip.kind}
		onclick={() => (b.demoResult = strip.ref)}
	>
		<span class="rs-kind">{strip.kind === 'change' ? 'Pull request' : strip.label}</span>
		<span class="rs-line">{strip.detail || strip.label}</span>
		<span class="rs-go">open ▸</span>
	</button>
{:else if file}
	<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- an external file reader -->
	<a class="result-strip" data-strip="file" href={file} target="_blank" rel="noopener noreferrer"
		><span class="rs-kind">{strip.label}</span><span class="rs-line">{strip.ref}</span><span
			class="rs-go">open ▸</span
		></a
	>
{:else if strip.kind === 'link' && !b?.demo}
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
