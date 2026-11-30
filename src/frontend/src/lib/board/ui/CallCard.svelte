<script lang="ts">
	// One card for an ask and a verdict: mark, time, thread tag, optional goal
	// star, one sentence, the resident's why, then the buttons. The first button
	// is the resident's pick. The last is write…, which is the correct path.
	// A tap on the tag opens the thread. There is no open button.
	import type { Snippet } from 'svelte';
	import Mark from '../../Mark.svelte';
	import { callMark } from '../calls.ts';
	import { hm, hue } from '../text.ts';
	import type { Call } from '../types.ts';

	let {
		call,
		thread,
		goal = undefined,
		sending = false,
		opened = false,
		linked = false,
		desk = false,
		later = undefined,
		onPick,
		onWrite,
		onTag,
		onOpen = undefined,
		children
	}: {
		call: Call;
		thread: string;
		goal?: string;
		sending?: boolean;
		opened?: boolean;
		linked?: boolean;
		desk?: boolean;
		later?: () => void;
		onPick: () => void;
		onWrite: () => void;
		onTag: () => void;
		onOpen?: () => void;
		children?: Snippet;
	} = $props();

	const ask = $derived(call.kind === 'ask');
	const name = $derived(thread === 'inbox' ? 'conversation' : thread);
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
<div
	class="call fcard"
	class:ask
	class:open={opened}
	class:linked
	class:desk-call={desk}
	data-wish={call.wish}
	data-kind={call.kind}
	data-thread={thread}
	style:--h={hue(thread)}
	title={call.line}
	onclick={(e) => {
		if ((e.target as HTMLElement).closest('button')) return;
		onOpen?.();
	}}
>
	<div class="k">
		<span>
			{#if call.rank != null}<span class="rank">{call.rank}</span>{/if}
			<Mark m={callMark(call, false)} />
			{hm(call.at)} ·
			<button type="button" class="chip" data-tag={thread} onclick={() => onTag()}>{name}</button>
			{#if goal}<span class="goal"><Mark m={{ kind: 'goal', state: 'one' }} /> {goal}</span>{/if}
		</span>
		{#if later}<button type="button" class="later" onclick={() => later()}>later ▴</button>{/if}
	</div>
	<p class="sentence">{call.line}</p>
	{#if call.why}<div class="why" class:desk-why={desk} data-rank={call.rank}>{call.why}</div>{/if}
	<div class="btns">
		<button
			type="button"
			class="p"
			data-act={ask ? 'done' : 'agree'}
			disabled={sending}
			onclick={() => onPick()}>{sending ? 'sending…' : ask ? 'done' : 'accept'}</button
		>
		<button type="button" data-act="correct" onclick={() => onWrite()}>write…</button>
	</div>
	{@render children?.()}
</div>
