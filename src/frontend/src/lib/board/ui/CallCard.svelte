<script lang="ts">
	// One card for an ask and a verdict: mark, time, thread tag, optional goal
	// star, one sentence, the resident's why, then the buttons. A verdict has
	// accept and correct; an ask has its own (AskButtons), never a done.
	// A tap on the tag opens the thread. There is no open button.
	import type { Snippet } from 'svelte';
	import Mark from '../../Mark.svelte';
	import ResultStrip from './ResultStrip.svelte';
	import AskButtons from './AskButtons.svelte';
	import { askButtons, callMark } from '../calls.ts';
	import { hm, hue } from '../text.ts';
	import { board } from './board.svelte.ts';
	import type { Strip } from '../calls.ts';
	import type { Call } from '../types.ts';

	let {
		call,
		thread,
		colour = undefined,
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
		strip = null,
		onStrip = undefined,
		pinned = false,
		result = undefined,
		children
	}: {
		call: Call;
		thread: string;
		colour?: string;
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
		// a verdict's result as one strip; a tap rolls it up in the thread's sheet
		strip?: Strip | null;
		onStrip?: () => void;
		// in the sheet the buttons stay at the bottom while the result scrolls
		pinned?: boolean;
		result?: Snippet;
		children?: Snippet;
	} = $props();

	const ask = $derived(call.kind === 'ask');
	// the box's dot is on this card (board-lens): its answer or its correction is being written; a card drawn outside
	// a board (a test, a page) has no box
	const b = board() as ReturnType<typeof board> | undefined;
	const dotted = $derived(!!b && (b.answering === call.wish || b.armed === call.wish));
	const name = $derived(thread === 'inbox' ? 'conversation' : thread);
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
<div
	class="call fcard"
	class:ask
	class:open={opened}
	class:linked
	class:desk-call={desk}
	class:about-on={dotted}
	data-wish={call.wish}
	data-kind={call.kind}
	data-thread={thread}
	style:--h={colour ?? hue(thread)}
	title={call.line}
	onclick={(e) => {
		if ((e.target as HTMLElement).closest('button, a')) return;
		onOpen?.();
	}}
>
	{#if dotted}<span class="about-dot" data-about-dot style:--dot={b?.aboutColour} aria-hidden="true"
		></span>{/if}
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
	{#if strip}<ResultStrip {strip} onOpen={onStrip} />{/if}
	{@render result?.()}
	{#if !ask}
		<div class="btns" class:pinned-btns={pinned}>
			<button
				type="button"
				class="p"
				data-act="agree"
				disabled={sending}
				onclick={() => onPick()}>{sending ? 'sending…' : 'accept'}</button
			>
			<button type="button" data-act="correct" onclick={() => onWrite()}>correct</button>
		</div>
	{:else if b && askButtons(call).length}
		<!-- board-lens rule 3: the ask's own buttons, the set Yours draws; later sits in the head -->
		<div class="btns" class:pinned-btns={pinned}><AskButtons {call} {thread} later={false} /></div>
	{/if}
	{@render children?.()}
</div>
