<script lang="ts">
	// An ask's buttons, the same in Yours, the popup and the chat (board-lens rule 3): the replies the resident named,
	// then the answer button (other, or reply when none are named), which puts the box's dot on the ask; a press is
	// one button named by what it does. No done. later stays where the card asks for it. A sending button (a choice, a
	// press) is drawn only while the ask is actionable, as the old ones were; the answer button always is.
	import { askButtons } from '../calls.ts';
	import { board } from './board.svelte.ts';
	import type { Call } from '../types.ts';

	let { call, thread, later = true }: { call: Call; thread: string; later?: boolean } = $props();
	const b = board();
	const buttons = $derived(askButtons(call).filter((x) => x.kind === 'answer' || call.actionable));
	const busy = $derived(b.sending.has(call.wish));
	function send(label: string) {
		// an action ask's press is the loom's own done, scoped to the steps it showed
		if (call.ask_type === 'action') void b.actOnAsk(call.wish, thread, 'done', call.presentation);
		else void b.replyAsk(call.wish, label, thread);
	}
</script>

{#each buttons as x (x.kind + ':' + x.label)}
	{#if x.kind === 'answer'}
		<button
			type="button"
			data-act="answer"
			title="Answer (r)"
			onclick={() => b.startPhoneAnswer(call.wish)}>{x.label}</button
		>
	{:else}
		<button
			type="button"
			class:p={x.kind === 'press' || x.first}
			data-act={x.kind}
			disabled={busy}
			onclick={() => send(x.label)}>{x.label}</button
		>
	{/if}
{/each}
{#if later && call.actionable}
	<button
		type="button"
		data-act="later"
		disabled={busy}
		onclick={() => b.actOnAsk(call.wish, thread, 'later')}>later</button
	>
{/if}
