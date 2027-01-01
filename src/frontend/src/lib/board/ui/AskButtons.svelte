<script lang="ts">
	// An ask's buttons, the same in Yours, the popup and the chat (board-lens rule 3): the replies the resident named,
	// then the answer button (other, or reply when none are named), which puts the box's dot on the ask; a press is
	// one button named by what it does. No done. The popup can supply its own later handler. A sending button (a choice, a
	// press) is drawn only while the ask is actionable, as the old ones were; the answer button always is.
	import { askButtons } from '../calls.ts';
	import { board } from './board.svelte.ts';
	import type { Call } from '../types.ts';

	let {
		call,
		thread,
		onLater,
		onReply
	}: { call: Call; thread: string; onLater?: () => void; onReply?: () => void } = $props();
	const b = board();
	const buttons = $derived(askButtons(call).filter((x) => x.kind === 'answer' || call.actionable));
	const busy = $derived(b.sending.has(call.wish));
	function send(label: string, kind: string) {
		// an action ask's press is the loom's own done, scoped to the steps it showed; a named choice is its words
		if (call.ask_type === 'action' && kind === 'press')
			void b.actOnAsk(call.wish, thread, 'done', call.presentation);
		else void b.replyAsk(call.wish, label, thread);
	}
</script>

{#if b.deskMode && b.askErrors.get(call.wish)}<p role="alert">{b.askErrors.get(call.wish)}</p>{/if}
{#if (b.demo || b.deskMode) && b.askReceipt(call.wish)}
	<p role="status">{b.askReceipt(call.wish)}</p>
{:else}
	<div class="ask-buttons">
		{#each buttons as x (x.kind + ':' + x.label)}
			{#if x.kind === 'answer'}
				<button
					type="button"
					data-act="answer"
					title="Answer (r)"
					onclick={() => (onReply ? onReply() : b.startPhoneAnswer(call.wish))}>{x.label}</button
				>
			{:else}
				<button
					type="button"
					class:p={x.kind === 'press' || x.first}
					data-act={x.kind}
					disabled={busy}
					onclick={() => send(x.label, x.kind)}>{x.label}</button
				>
			{/if}
		{/each}
		{#if onLater || call.actionable}
			<button
				type="button"
				data-act="later"
				disabled={busy}
				onclick={() => (onLater ? onLater() : b.actOnAsk(call.wish, thread, 'later'))}>later</button
			>
		{/if}
	</div>
{/if}

<style>
	.ask-buttons {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	:global(.brd) .ask-buttons > button[data-act] {
		font: inherit;
		font-size: 12.5px;
		line-height: 1.4;
		padding: 4px 10px;
		background: #fff;
		color: #171717;
		border: 1px solid #171717;
		cursor: pointer;
	}
	:global(.brd) .ask-buttons > button[data-act].p {
		background: #171717;
		color: #fff;
	}
	:global(.brd) .ask-buttons > button[data-act]:disabled {
		opacity: 0.55;
		cursor: default;
	}
</style>
