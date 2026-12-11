<script lang="ts">
	// one 'N hidden' row: the conversation's fold under a reply, and a thread's fold between a chain's nodes
	let { count, onopen }: { count: number; onopen: () => void } = $props();
</script>

<button type="button" class="fold" onclick={onopen}>{count} hidden</button>

<style>
	.fold {
		align-self: stretch;
		width: 100%;
		margin: 4px 0;
		padding: 4px 0;
		border: 0;
		border-top: 1px dashed #ccc;
		border-bottom: 1px dashed #ccc;
		background: transparent;
		color: #777;
		font: inherit;
		font-size: 12px;
		cursor: pointer;
	}
</style>
