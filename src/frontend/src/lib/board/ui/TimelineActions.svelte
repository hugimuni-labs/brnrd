<script lang="ts">
	import AskButtons from './AskButtons.svelte';
	import type { Call } from '../types.ts';
	import { board } from './board.svelte.ts';
	let { call, thread }: { call: Call; thread: string } = $props();
	const b = board();
</script>

<div class="actions">
	{#if call.kind === 'ask'}
		<AskButtons
			{call}
			thread={b.model?.wishes.find((w) => w.wish === call.wish)?.thread ?? thread}
		/>
	{:else}
		<button
			type="button"
			data-act="agree"
			disabled={b.sending.has(call.wish)}
			onclick={() => b.answer(call.wish, 'agree', call.delivery_id)}
			>{call.delivery_id && b.alertDelivery === call.delivery_id ? 'Accept' : 'agree'}</button
		>
		<button
			type="button"
			data-act="correct"
			onclick={() => b.answer(call.wish, 'correct', call.delivery_id)}>correct</button
		>
	{/if}
</div>

<style>
	.actions {
		display: flex;
		gap: 6px;
		margin-top: 6px;
	}
	.actions > button {
		padding: 5px 8px;
		border: 1px solid #aaa;
	}
</style>
