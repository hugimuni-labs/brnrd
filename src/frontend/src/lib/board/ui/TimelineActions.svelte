<script lang="ts">
	import type { Call } from '../types.ts';
	import { board } from './board.svelte.ts';
	let { call }: { call: Call } = $props();
	const b = board();
</script>

<div class="actions">
	{#if call.kind === 'ask'}
		<button type="button" data-act="answer" onclick={() => b.startPhoneAnswer(call.wish)}
			>answer</button
		>
	{:else}
		<button
			type="button"
			data-act="agree"
			disabled={b.sending.has(call.wish)}
			onclick={() => b.answer(call.wish, 'agree', call.delivery_id)}>agree</button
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
	button {
		padding: 5px 8px;
		border: 1px solid #aaa;
	}
</style>
