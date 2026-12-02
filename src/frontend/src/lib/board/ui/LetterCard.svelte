<script lang="ts">
	// One letter in a column: a one-line head and two lines of body until a press selects it (wvut8 2). On the inbox an
	// internal letter folds to one line until opened (or "show internal"); a press focuses the letter in its thread.
	import type { Letter } from '../types.ts';
	import { hm, hue, splitQuote } from '../text.ts';
	import { inSide, internal, letterMark, ME, routes, sender } from '../sides.ts';
	import { stamps } from '../stamps.ts';
	import { wishWord } from '../item.ts';
	import Mark from '../../Mark.svelte';
	import Chips from './Chips.svelte';
	import Thumbs from './Thumbs.svelte';
	import { board } from './board.svelte.ts';
	import { replyGesture } from './reply.ts';
	let { l, col, inbox }: { l: Letter; col: string; inbox: boolean } = $props();
	const b = board();
	const who = $derived(sender(l, b.model?.person_names));
	const mark = $derived(letterMark(l, col, b.model?.threads || []));
	const q = $derived(splitQuote(l, b.model?.byId || new Map()));
	const shut = $derived(inbox && !l.re && internal(l) && !b.showAll && !b.open.has('l:' + l.id));
	const line = $derived(
		String(l.body ?? '')
			.replace(/\s+/g, ' ')
			.trim()
	);
	const dis = $derived(l.person && b.open.has('d:' + l.id));
	const st = $derived(stamps(l));
	// a press moves sel and linked on every card: each is its own derived, so only the cards whose answer changed
	// re-run their class effect (it held `in` too, and ran inSide on every card of the board at each press)
	const side = $derived(!inbox && inSide(l, col, b.model?.threads || []));
	const isSel = $derived(b.isSel(l.id, col));
	const isLinked = $derived(b.linked.has(l.id) && b.sel !== l.id);
	// a message of mine he can answer: a long press or a swipe on it, or its control on hover or focus (reply.ts)
	const mine = $derived(!l.person && !l.notice && l.from !== 'loom' && !l.pendingNote);
	const reply = () => b.startReply(l);
	let quoteOpen = $state(false);
	function press() {
		if (shut || (internal(l) && inbox && !l.re)) return b.toggle(b.open, 'l:' + l.id);
		if (isSel) return b.select(null);
		b.openThing(l.id, col);
	}
	// Keep the previous disposition and route action on an explicit secondary control.
	function disposition() {
		if (!dis) return b.toggle(b.open, 'd:' + l.id);
		const r = routes(l, b.model!.byId, (t) => b.model!.threads.some((x) => x.id === t))[0];
		if (r) b.go(r);
		else b.open.delete('d:' + l.id);
		return;
	}
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
<article
	data-letter={l.id}
	class="letter {l.person ? 'person' : 'resident'}"
	class:in={side}
	class:notice={l.notice}
	class:internal={internal(l)}
	class:collapsed={shut}
	class:pending={l.pendingNote}
	class:sel={isSel}
	class:highlight={b.highlight === l.id}
	class:linked={isLinked}
	style:--h={mark.thread ? hue(mark.thread) : ME}
	style:--line={mark.line}
	onclick={press}
	use:replyGesture={mine ? reply : () => {}}
>
	<!-- his letter: processed once the loom says so (board.py's one rule), sent until then and while it is pending -->
	<Mark
		m={{
			kind: 'letter',
			state: l.person
				? l.processed && !l.pendingNote
					? 'processed'
					: 'sent'
				: l.notice || l.from === 'loom'
					? 'loom'
					: 'res'
		}}
	/>
	{#if shut}
		<b>{who} to {String(l.to || '').replace(/^thread:/, '')}</b>
		{line.slice(0, 80)}{line.length > 80 ? '…' : ''}
	{:else}
		{#if inbox}{#each l.threads || [] as t, i (t)}{i ? ', ' : ''}<button
					type="button"
					class="thread-chip"
					style:--t={hue(t)}
					onclick={(e) => {
						e.stopPropagation();
						b.openThing('thread:' + t);
					}}>{t === 'inbox' ? 'conversation' : t}</button
				>{/each}{/if}
		{#if l.person}<button
				type="button"
				class="disposition"
				onclick={(e) => {
					e.stopPropagation();
					disposition();
				}}>what came of it</button
			>{/if}
		<small title="{l.at.slice(0, 19).replace('T', ' ')} UTC"
			>{who}{#if l.to && !['thread:inbox', 'inbox'].includes(l.to)}
				to {l.to}{/if}{#if l.typed_by}
				· <span class="typed">typed by {l.typed_by}</span>{/if} · {hm(l.at)}</small
		>
		{#if q[0] != null}<!-- svelte-ignore a11y_no_static_element_interactions -->
			<span
				class="quote"
				class:open={quoteOpen}
				title="quoted"
				onclick={(e) => {
					e.stopPropagation();
					quoteOpen = !quoteOpen;
				}}>{q[0]}</span
			>{/if}
		{#if l.person}<Thumbs id={l.id} />{/if}
		<div class="body"><Chips text={q[1]} /></div>
		{#if l.page}
			<!-- eslint-disable svelte/no-navigation-without-resolve -- an external page: the link is the key -->
			<a
				class="page"
				href={l.page.url}
				target="_blank"
				rel="noopener noreferrer"
				title={l.page.name}
				onclick={(e) => e.stopPropagation()}>open page</a
			>
			<!-- eslint-enable svelte/no-navigation-without-resolve -->
		{/if}
		{#if mine}<button
				type="button"
				class="reply-to"
				aria-label="Reply to this message"
				title="Reply to this message"
				onclick={(e) => {
					e.stopPropagation();
					reply();
				}}>↩</button
			>{/if}
		{#if st.length}<div class="stamps">
				{#each st as s, i (i)}<span class="stamp {s.cls}" title={s.title}>{s.text}</span>{/each}
			</div>{/if}
		{#if dis}
			<div class="dissect">
				<h4>what came of it · {(l.wishes || []).length} wishes{l.chatter ? ' · chatter' : ''}</h4>
				{#each l.wishes || [] as w, i (i)}<div class="row" style:--t={hue(w.thread || 'inbox')}>
						<b>{w.wish}</b> · {wishWord(w)}{w.thread ? ' · ' + w.thread : ''}<br />{w.line}
					</div>{:else}<div class="dim warn">nothing came of it yet</div>{/each}
				<h4>letters answering it · {(l.answers || []).length}</h4>
				{#each (l.answers || [])
					.map((id) => b.model?.byId.get(id))
					.filter(Boolean) as x (x!.id)}<div class="row">
						<b
							>{sender(x!, b.model?.person_names)} to {String(x!.to || '').replace(
								/^thread:/,
								''
							)}</b
						>
						{hm(x!.at)}<br />{String(x!.body).replace(/\s+/g, ' ').slice(0, 140)}
					</div>{:else}<div class="dim">none yet</div>{/each}
			</div>
		{/if}
	{/if}
</article>

<style>
	article {
		position: relative;
	}
	/* a desktop pointer: the reply control shows on hover or keyboard focus; a phone has the press and the swipe */
	.reply-to {
		position: absolute;
		top: 4px;
		right: 4px;
		width: 26px;
		height: 26px;
		padding: 0;
		border: 1px solid #c9c1b5;
		border-radius: 13px;
		background: #fff;
		color: #60584d;
		opacity: 0;
	}
	article:hover .reply-to,
	.reply-to:focus-visible {
		opacity: 1;
	}
	@media not ((hover: hover) and (pointer: fine)) {
		.reply-to:not(:focus-visible) {
			width: 1px;
			height: 1px;
			overflow: hidden;
			clip-path: inset(50%);
		}
	}
</style>
