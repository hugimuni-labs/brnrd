<script lang="ts">
	import Mark from '../../Mark.svelte';
	import type { DraftComment } from '../types.ts';

	let { comments }: { comments: DraftComment[] } = $props();
</script>

{#each comments as comment (comment.id)}
	<div class="draft-comment outline-row">
		<Mark m={{ kind: 'letter', state: 'res' }} title="Draft comment" />
		<span>{comment.body}</span>
	</div>
{/each}

<style>
	.draft-comment {
		display: flex;
		align-items: baseline;
		gap: 0.55em;
		padding: 4px 8px;
		overflow-wrap: anywhere;
		white-space: pre-wrap;
		max-height: 8rem;
		overflow: auto;
	}
</style>
