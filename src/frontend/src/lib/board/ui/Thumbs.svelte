<script lang="ts">
	// The pictures a letter sent from this page carried: a thumbnail that opens the picture, a name for any other file.
	import { thumbsFor } from '../files.ts';
	import { board } from './board.svelte.ts';
	let { id }: { id: string } = $props();
	const b = board();
	const thumbs = $derived(b.sentFiles.size ? thumbsFor(b.sentFiles, id) : []);
</script>

{#if thumbs.length}<span class="thumbs">
		<!-- eslint-disable svelte/no-navigation-without-resolve -- a blob: URL of this page's own file -->
		{#each thumbs as t (t.url)}
			<a
				href={t.url}
				target="_blank"
				rel="noopener"
				title={t.name}
				onclick={(e) => e.stopPropagation()}
				>{#if t.image}<img src={t.url} alt={t.name} />{:else}{t.name}{/if}</a
			>{/each}
		<!-- eslint-enable svelte/no-navigation-without-resolve -->
	</span>{/if}

<style>
	.thumbs {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: 6px;
		margin: 4px 0;
	}
	a {
		display: block;
		max-width: 100%;
		font-size: 12px;
		color: inherit;
	}
	img {
		display: block;
		max-width: 180px;
		max-height: 180px;
		border-radius: 10px;
		object-fit: cover;
	}
</style>
