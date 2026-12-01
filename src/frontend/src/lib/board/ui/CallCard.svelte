<script lang="ts">
	// One card for an ask and a verdict: mark, time, thread tag, optional goal
	// star, one sentence, the resident's why, then the buttons. The first button
	// is the resident's pick. The last is write…, which is the correct path.
	// A tap on the tag opens the thread. There is no open button.
	import type { Snippet } from 'svelte';
	import Mark from '../../Mark.svelte';
	import { callMark } from '../calls.ts';
	import { hm, hue } from '../text.ts';
	import type { Strip } from '../calls.ts';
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
		strip = null,
		onStrip = undefined,
		pinned = false,
		result = undefined,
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
		// a verdict's result as one strip; a tap rolls it up in the thread's sheet
		strip?: Strip | null;
		onStrip?: () => void;
		// in the sheet the buttons stay at the bottom while the result scrolls
		pinned?: boolean;
		result?: Snippet;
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
		if ((e.target as HTMLElement).closest('button, a')) return;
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
	{#if strip && strip.kind === 'link'}
		<!-- an outbound link opens in the browser, so there is no sheet to roll up -->
		<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- an external link -->
		<a class="result-strip" data-strip="link" href={strip.ref} target="_blank" rel="noopener"
			><span class="rs-kind">{strip.label}</span><span class="rs-line"
				>{strip.detail ? strip.detail + ' · ' : ''}{strip.host}</span
			><span class="rs-go">↗</span></a
		>
	{:else if strip && onStrip}
		<button type="button" class="result-strip" data-strip={strip.kind} onclick={() => onStrip()}
			><span class="rs-kind">{strip.label}</span><span class="rs-line"
				>{strip.detail || strip.ref}</span
			><span class="rs-go">open ▸</span></button
		>
	{/if}
	{@render result?.()}
	<div class="btns" class:pinned-btns={pinned}>
		<button
			type="button"
			class="p"
			data-act={ask ? 'done' : 'agree'}
			disabled={sending}
			onclick={() => onPick()}>{sending ? 'sending…' : ask ? 'done' : 'accept'}</button
		>
		<button type="button" data-act="correct" onclick={() => onWrite()}
			>{ask ? 'write…' : 'correct'}</button
		>
	</div>
	{@render children?.()}
</div>
