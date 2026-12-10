<script lang="ts">
	// One card of Yours: an ask or a delivery to judge, its trail (the letter it came from, the wish it moves) and its
	// buttons. The places list draws it; a desktop draws the same card in the thread column when the picked one
	// belongs to no thread (`pane`). The tag names the thread a card lives in, so a card with none carries no tag.
	import Mark from '../../Mark.svelte';
	import { kindWord, WORDS } from '../../marks.ts';
	import { callKey, strip } from '../calls.ts';
	import ResultStrip from './ResultStrip.svelte';
	import Linked from './Linked.svelte';
	import Rounds from './Rounds.svelte';
	import type { Call, Wish } from '../types.ts';
	import { hm, threadColour } from '../text.ts';
	import { board } from './board.svelte.ts';

	let {
		call,
		thread,
		pane = false,
		onCopy,
		onPick = undefined
	}: {
		call: Call;
		thread: string;
		// drawn in the thread column, not in the list: no list key, so the desktop's keys stay on the list
		pane?: boolean;
		onCopy: (step: string) => void;
		onPick?: (e: MouseEvent, key: string, thread: string) => void;
	} = $props();
	const b = board();
	const wishes = $derived(b.model?.wishes ?? []);
	const byWish = $derived(new Map(wishes.map((w) => [w.wish, w])));
	const byLetter = $derived(new Map(b.letters.map((l) => [l.id, l])));
	function source(w: Wish | undefined) {
		// Prefer a person's source, and keep the cited letter if only the resident's words gave rise to the wish.
		const cited = (w?.says ?? []).map((s) => byLetter.get(s.id)).filter((l) => l != null);
		const roots = cited.map((l) => (l.re ? (byLetter.get(l.re) ?? l) : l));
		return (
			roots.find((l) => l.person) ??
			cited.find((l) => l.person) ??
			cited[0] ??
			w?.letters?.map((id) => byLetter.get(id)).find((l) => l?.person)
		);
	}
	const ask = $derived(call.kind === 'ask');
	const receipt = $derived(ask ? b.askReceipt(call.wish) : '');
	const own = $derived(byWish.get(call.wish));
	const w = $derived((ask && call.parent ? byWish.get(call.parent) : undefined) ?? own);
	const name = $derived(own?.thread || thread);
	const artifact = $derived(strip(call, wishes));
	const key = $derived(callKey(call));
</script>

{#snippet trail(w: Wish | undefined, item: string, open: () => void)}
	{@const letter = source(w)}
	<div class="trail">
		{#if letter}
			<button type="button" onclick={() => b.openThing(letter.id)}>letter {hm(letter.at)}</button>
			<span aria-hidden="true">·</span>
		{/if}
		{#if w}
			<button type="button" class="trail-wish" title={w.line} onclick={() => b.openThing(w.wish)}
				>wish “{w.line}”</button
			>
			<span aria-hidden="true">·</span>
		{/if}
		<button type="button" onclick={open}>{item}</button>
	</div>
{/snippet}

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
<article
	class:ask
	class:selected={!pane && b.selected === key}
	class:pane
	class:about-on={b.answering === call.wish || b.armed === call.wish}
	style:--thread-colour={threadColour(name)}
	data-yours-wish={pane ? undefined : call.wish}
	data-picked-wish={pane ? call.wish : undefined}
	data-key={pane ? undefined : key}
	onclick={(e) => onPick?.(e, key, name)}
>
	{#if b.answering === call.wish || b.armed === call.wish}<span
			class="about-dot"
			data-about-dot
			style:--dot={b.aboutColour}
			aria-hidden="true"
		></span>{/if}
	<div class="card-head">
		<span
			><Mark m={ask ? { kind: 'ask', state: 'open' } : { kind: 'delivery', state: 'open' }} />
			<span>{ask ? kindWord('ask') : WORDS.judge}</span></span
		>
		{#if name !== 'inbox'}<button
				type="button"
				class="thread-name"
				onclick={() => b.choose(key, name)}>{name}</button
			>{/if}
	</div>
	{@render trail(w, ask ? 'ask' : 'delivery', () => {
		if (!ask) b.choose(key, name);
		else void b.openCall(call, thread);
	})}
	<p><Linked text={call.line} /></p>
	{#if pane && call.why}<p class="support"><Linked text={call.why} /></p>{/if}
	{#if call.result && call.result !== call.line && !artifact}<p class="support">
			{call.result}
		</p>{/if}
	{#if !ask}<Rounds w={own} />{/if}
	{#if artifact}
		<div class="phone-result">
			<ResultStrip
				strip={artifact}
				onOpen={() => {
					b.sheetWish = call.wish;
					b.go(name);
				}}
			/>
		</div>
	{/if}
	{#if call.ask_type === 'action'}
		<ol class="ask-steps">
			{#each call.steps ?? [] as step, index (index)}
				<li>
					<pre>{step}</pre>
					<button type="button" aria-label="Copy step {index + 1}" onclick={() => onCopy(step)}
						>Copy</button
					>
				</li>
			{/each}
		</ol>
	{:else if call.ask_type === 'choice'}
		<p class="support">brnrd recommends {call.rec}</p>
	{/if}
	<div class="actions">
		{#if receipt}
			<p class="ask-feedback" role="status">{receipt}</p>
		{:else if ask}
			{#if call.actionable && call.ask_type === 'action'}
				<button
					type="button"
					disabled={b.sending.has(call.wish)}
					onclick={() => b.actOnAsk(call.wish, name, 'done', call.presentation)}>Done</button
				>
				<button
					type="button"
					disabled={b.sending.has(call.wish)}
					onclick={() => b.actOnAsk(call.wish, name, 'decline', call.presentation)}
					>Not doing it</button
				>
			{:else}
				<button
					type="button"
					data-act="answer"
					title="Answer (r)"
					disabled={b.sending.has(call.wish)}
					onclick={() => b.startPhoneAnswer(call.wish)}>Answer</button
				>
				{#if call.actionable && call.ask_type === 'choice'}
					<button
						type="button"
						disabled={b.sending.has(call.wish)}
						onclick={() => b.actOnAsk(call.wish, name, 'your-call', call.presentation)}
						>Your call</button
					>
				{/if}
			{/if}
			{#if call.actionable}
				<button
					type="button"
					disabled={b.sending.has(call.wish)}
					onclick={() => b.actOnAsk(call.wish, name, 'later')}>Later</button
				>
			{/if}
		{:else}
			<button
				type="button"
				data-act="agree"
				title="Agree (a)"
				disabled={b.sending.has(call.wish)}
				onclick={() => b.answer(call.wish, 'agree', call.delivery_id)}>Agree</button
			>
			<button
				type="button"
				data-act="correct"
				title="Correct (c)"
				onclick={() => b.answer(call.wish, 'correct', call.delivery_id)}>Correct</button
			>
		{/if}
	</div>
	{#if ask && b.askErrors.get(call.wish)}
		<p class="ask-feedback ask-error" role="alert">{b.askErrors.get(call.wish)}</p>
	{/if}
</article>

<style>
	article {
		border: 1px solid #ddd;
		border-left: 4px solid var(--thread-colour);
		padding: 10px;
		margin: 0 0 9px;
		overflow-wrap: anywhere;
	}
	article.ask {
		background: #fdeeec;
		--mark-paper: #fdeeec;
	}
	/* in the thread column the question is read in full, at reading size */
	article.pane {
		margin: 0;
	}
	article.pane > p:not(.support, .ask-feedback) {
		font-size: 16px;
		line-height: 1.45;
	}
	article p {
		margin: 8px 0;
		white-space: pre-wrap;
	}
	.support {
		color: #555;
	}
	.ask-steps {
		margin: 8px 0;
		padding-inline-start: 1.5em;
	}
	.ask-steps pre {
		margin: 4px 0;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		user-select: text;
	}
	.ask-steps button {
		min-height: 36px;
		text-decoration: underline;
	}
	.card-head {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
		flex-wrap: wrap;
		gap: 4px 10px;
		font-size: 12px;
	}
	.card-head .thread-name {
		color: var(--thread-colour);
		font-weight: 700;
	}
	.card-head button {
		min-height: 28px;
	}
	.trail {
		display: flex;
		align-items: baseline;
		gap: 2px 6px;
		margin-top: 6px;
		font-size: 11px;
		color: #555;
	}
	.trail button {
		min-height: 34px;
		white-space: nowrap;
		text-decoration: underline;
	}
	.trail .trail-wish {
		overflow: hidden;
		text-overflow: ellipsis;
		min-width: 0;
	}
	.phone-result :global(.result-strip) {
		display: flex;
		width: 100%;
		gap: 5px;
		align-items: baseline;
		padding: 6px;
		margin-bottom: 8px;
		border: 1px solid #ccc;
		color: inherit;
		font-size: 11px;
	}
	/* The card breaks long words anywhere, so the two labels must not shrink to a letter a line. */
	.phone-result :global(.rs-kind),
	.phone-result :global(.rs-go) {
		flex: none;
		white-space: nowrap;
	}
	.phone-result :global(.rs-line) {
		min-width: 0;
		text-align: left;
	}
	.phone-result :global(.rs-go) {
		margin-left: auto;
	}
	.ask-feedback {
		margin: 0;
		font-weight: 600;
	}
	.ask-error {
		margin-top: 8px;
		color: #a5221b;
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
	}
	.actions button {
		padding: 6px 9px;
		border: 1px solid #aaa;
	}
	.actions button:first-child {
		border-color: #171717;
		background: #171717;
		color: white;
		font-weight: 700;
	}
	.ask .actions button:first-child {
		border-color: #a5221b;
		background: #a5221b;
	}
	/* the item he picked on a desktop: its thread stands in the thread column */
	article.selected {
		outline: 2px solid #1f5fd1;
		outline-offset: 1px;
	}
	@media (min-width: 800px) {
		article:not(.selected, .pane) {
			cursor: pointer;
		}
	}
</style>
