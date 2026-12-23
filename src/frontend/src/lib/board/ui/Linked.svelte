<script lang="ts">
	import { board } from './board.svelte.ts';
	import { links, formattedRuns, type FormattedRun } from '../text.ts';
	let { text = '', markdown = false }: { text?: string; markdown?: boolean } = $props();
	const b = board();
</script>

{#snippet words(run: FormattedRun)}
	{#if run.kind === 'code'}<code>{run.text}</code>{:else if run.kind === 'bold'}<strong
			>{run.text}</strong
		>{:else}{run.text}{/if}
{/snippet}
<!-- eslint-disable svelte/no-navigation-without-resolve -- validated external message links -->
{#each markdown ? formattedRuns(text) : links(text).map( (r) => ({ ...r, kind: 'text' as const }) ) as run, i (i)}
	{#if run.href && !b?.demo}<a
			class="msg-link"
			href={run.href}
			target="_blank"
			rel="noopener noreferrer"
			onclick={(e) => e.stopPropagation()}
			onkeydown={(e) => e.stopPropagation()}>{@render words(run)}</a
		>{:else}{@render words(run)}{/if}
{/each}
