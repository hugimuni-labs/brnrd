<script lang="ts">
	// The desktop's middle (board-focus design, the desktop): with no name picked, what waits for him, open and
	// answerable where it stands (asks with done and correct, deliveries with agree and correct); with a goal picked,
	// that goal and its wishes in the names column's marks. A thread picked is its own column, not this.
	import type { Call } from '../types.ts';
	import { answered, callMark } from '../calls.ts';
	import { marksByWish, ROW_MARK } from '../overview.ts';
	import { wishMark } from '../item.ts';
	import Mark from '../../Mark.svelte';
	import { hm, hue } from '../text.ts';
	import { board } from './board.svelte.ts';
	import Ref from './Ref.svelte';

	let { goal = null }: { goal?: string | null } = $props();
	const b = board();
	const threads = $derived(b.model?.threads ?? []);
	// each call with the thread whose part carries it; the unmarked ones (stale) wait behind their own count
	const all = $derived(
		threads.flatMap((t) => (t.board?.calls ?? []).map((c) => ({ c, thread: t.id })))
	);
	const live = $derived(all.filter(({ c }) => !c.stale && !c.closed));
	const unmarked = $derived(all.filter(({ c }) => c.stale && !answered(c, b.pending)).length);
	const asks = $derived(live.filter(({ c }) => c.kind === 'ask'));
	const verdicts = $derived(live.filter(({ c }) => c.kind === 'verdict'));

	// an ask is one sentence out of its conversation: the line of the wish it serves (its parent) says what it is about
	const lineOf = $derived(new Map((b.model?.wishes ?? []).map((w) => [w.wish, w.line])));
	const g = $derived(goal ? b.model?.goals?.find((x) => x.id === goal) : undefined);
	const marks = $derived(marksByWish(threads));
	const wishes = $derived(goal ? (b.model?.wishes ?? []).filter((w) => w.goal === goal) : []);
	const ORDER = ['asked', 'due', 'open', 'agreed'];
	const rank = (wish: string) => {
		const m = marks.get(wish);
		return m ? ORDER.indexOf(m) : ORDER.length;
	};
	const listed = $derived([...wishes].sort((x, y) => rank(x.wish) - rank(y.wish)));
	const goalCalls = $derived(
		live.filter(({ c }) => wishes.some((w) => w.wish === c.wish || w.wish === c.parent))
	);
</script>

{#snippet card(c: Call, thread: string)}
	{@const a = answered(c, b.pending)}
	{@const ask = c.kind === 'ask'}
	{@const serves = ask && c.parent ? lineOf.get(c.parent) : undefined}
	<!-- a delivery is one line (its words, agree, correct) and a tap opens its detail; an ask stands open (jrq6p, grotq) -->
	{@const line = !ask && !a}
	{@const detail = !line || b.open.has('dk:' + c.wish)}
	<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
	<div
		class="call open desk-call"
		class:ask
		class:shut={!!a}
		class:line
		class:detail={line && detail}
		data-wish={c.wish}
		style:--h={hue(thread)}
		onclick={() => (line ? b.toggle(b.open, 'dk:' + c.wish) : b.openBead(c.wish, 'keep'))}
	>
		<Mark m={callMark(c, !!a)} />
		{#if a}
			<span class="k">{ask && a.verdict === 'agree' ? 'done' : a.verdict}</span><span class="q"
				>{c.line}</span
			><span class="dim">{a.pending ? 'sending' : hm(a.at)}</span>
			{#if serves}<div class="desk-serves" data-serves={c.parent}>for: {serves}</div>{/if}
		{:else}
			<span class="k">{ask ? 'asks you' : 'verdict'}</span><span class="q">{c.line}</span>
			<button
				type="button"
				data-act={ask ? 'done' : 'agree'}
				disabled={b.sending.has(c.wish)}
				onclick={(e) => (e.stopPropagation(), b.answer(c.wish, ask ? 'done' : 'agree'))}
				>{b.sending.has(c.wish) ? 'sending…' : ask ? 'done' : 'agree'}</button
			>
			<button
				type="button"
				data-act="correct"
				onclick={(e) => (e.stopPropagation(), b.answer(c.wish, 'correct'))}>correct</button
			>
			{#if serves}<div class="desk-serves" data-serves={c.parent}>for: {serves}</div>{/if}
			{#if detail}<div class="more">
					<button
						type="button"
						class="desk-thread"
						onclick={(e) => (e.stopPropagation(), b.go(thread))}>{thread}</button
					>
					·
					<button
						type="button"
						class="desk-thread"
						onclick={(e) => (e.stopPropagation(), b.openBead(c.wish, 'keep'))}>{c.wish}</button
					>
					· {ask ? 'asked' : 'delivered'}
					{hm(c.at)}{#if ask}{#if c.next}<br />next: {c.next}{/if}{:else}<br /><Ref ref={c.ref} />
						{c.result || ''}{/if}
				</div>{/if}
		{/if}
	</div>
{/snippet}

<section class="desk" id="desk" aria-label={goal ? `goal ${goal}` : 'what waits for you'}>
	<div class="messages">
		{#if goal}
			<h2 class="desk-h">
				<Mark m={{ kind: 'goal', state: 'one' }} />
				{goal.replaceAll('-', ' ')}
			</h2>
			{#if g}
				<p class="desk-stands">{g.stands}</p>
				<dl class="desk-goal">
					<dt>now</dt>
					<dd>{g.now}</dd>
					<dt>next</dt>
					<dd>{g.next}</dd>
					<dt>stake</dt>
					<dd>{g.stake}</dd>
				</dl>
			{/if}
			{#each goalCalls as { c, thread } (c.wish + (c.delivery_id ?? ''))}{@render card(
					c,
					thread
				)}{/each}
			<ul class="desk-wishes">
				{#each listed as w (w.wish)}
					{@const m = marks.get(w.wish)}
					<li data-goal-wish={w.wish}>
						<button type="button" onclick={() => b.openBead(w.wish)}
							><span class="desk-mark" data-mark={m ?? ''}
								><Mark m={m ? ROW_MARK[m] : wishMark(w)} /></span
							>
							<span class="desk-line">{w.line}</span>
							<span class="dim">{w.thread || ''}{w.yours ? '' : ' · its own move'}</span></button
						>
					</li>
				{:else}
					<li class="dim">no wish names this goal yet</li>
				{/each}
			</ul>
		{:else}
			<h2 class="desk-h">
				what waits for you{#if !live.length}: nothing{/if}
			</h2>
			{#if asks.length}
				<h3 class="desk-sub">asks you {asks.length}</h3>
				{#each asks as { c, thread } (c.wish)}{@render card(c, thread)}{/each}
			{/if}
			{#if verdicts.length}
				<h3 class="desk-sub">ready to judge {verdicts.length}</h3>
				{#each verdicts as { c, thread } (c.wish + (c.delivery_id ?? ''))}{@render card(
						c,
						thread
					)}{/each}
			{/if}
			{#if unmarked}<p class="dim desk-unmarked">
					{unmarked} older deliveries not marked: they stay in their threads
				</p>{/if}
		{/if}
	</div>
</section>
