<script lang="ts">
	import { bst, STATE_LABEL } from '../order.ts';
	import { WORDS } from '../../marks.ts';
	import RenderScope from './RenderScope.svelte';
	// One column. The inbox: heading, the call stack, every letter. A thread (6lozd 3, 4958) has no mode: its ledger pinned
	// on top (a press on the heading grows it over the column), the history with its tapes, the now-line while a body runs.
	import { tick } from 'svelte';
	import type { Letter, Thread } from '../types.ts';
	import { dur, hue, secs, short, stepText } from '../text.ts';
	import { liveOf, what } from '../tape.ts';

	import LetterTree from './LetterTree.svelte';
	import Ledger from './Ledger.svelte';
	import Calls from './Calls.svelte';

	import { board } from './board.svelte.ts';
	import { landAt } from '../place.ts';
	let { t, inbox = false, letters }: { t: Thread; inbox?: boolean; letters: Letter[] } = $props();
	const b = board();
	const B = $derived(t.board || {});
	const strand = $derived((t.strands || []).slice(-1)[0]);
	const now = $derived(
		strand && strand.state === 'working' ? liveOf(strand, b.model?.live || {}) : null
	);
	const steps = $derived(t.steps || []);
	const ai = $derived(steps.findIndex((s) => !s.receipt));

	let pane: HTMLElement | undefined = $state();
	let first = true,
		landing = true;
	// Stick to the bottom when the reader is there (or on first paint); a reader scrolled up keeps the place. The very
	// first paint lands where the last page's reader stood in this column (place.ts), when that was not the bottom.
	$effect.pre(() => {
		void letters.length;
		if (!pane) return;
		/* a cold paint before this column's part arrived is not its first paint */
		if (b.model?.partial && !b.store.threads.has(t.id)) return;
		const at = landing ? landAt(b.place.y[t.id]) : null;
		landing = false;
		/* only the inbox reads in time and sticks to its newest; a thread opens at its top, the wish that waits first */
		const bottom = inbox && (first || pane.scrollHeight - pane.clientHeight - pane.scrollTop < 40);
		first = false;
		if (at != null) tick().then(() => pane && (pane.scrollTop = at));
		else if (bottom) tick().then(() => pane && (pane.scrollTop = pane.scrollHeight));
	});
	// A pane that shrinks (the plan grows over the column, the composer grows) keeps a reader at the bottom there, rather
	// than cutting the last letter mid-sentence (wvut8 4).
	let low = true;
	$effect(() => {
		if (!pane || !inbox) return;
		const p = pane;
		const keep = () => (low = p.scrollHeight - p.clientHeight - p.scrollTop < 40);
		const ro = new ResizeObserver(() => low && (p.scrollTop = p.scrollHeight));
		p.addEventListener('scroll', keep, { passive: true });
		ro.observe(p);
		return () => (ro.disconnect(), p.removeEventListener('scroll', keep));
	});
	// Near the top, the older letters load above; the reader stays on the letter they were reading.
	const more = $derived(!!b.model && !!b.store.threads.get(t.id)?.more);
	async function onscroll() {
		if (!pane || !inbox || !more || pane.scrollTop > 200) return;
		const h = pane.scrollHeight;
		if (!(await b.older(t.id))) return;
		await tick();
		if (pane) pane.scrollTop += pane.scrollHeight - h;
	}
</script>

<!-- eslint-disable svelte/no-navigation-without-resolve -- the forge url -->
<section
	class="column"
	aria-label={inbox ? 'conversation' : t.id}
	class:inbox
	class:threadcol={!inbox}
	class:red={B.red}
	class:stall={B.stall}
	data-column={t.id}
	data-b={inbox ? '' : bst(t)}
	style:--h={hue(t.id)}
	onmouseenter={() => !inbox && (b.hovered = t.id)}
	onmouseleave={() => b.hovered === t.id && (b.hovered = null)}
>
	<div class="heading">
		<h2>
			<button type="button" class="home" aria-label="back to the overview" onclick={() => b.home()}
				>‹ threads</button
			>
			{#if B.state === 'settled'}<button
					type="button"
					class="unsettle"
					title="back into the settled stack"
					onclick={() => (b.settledOpen.delete(t.id), b.persist())}>×</button
				>{/if}
			{inbox ? 'conversation' : t.id}{#if t.url}<a
					class="forge"
					href={t.url}
					target="_blank"
					rel="noopener"
					title="open on the forge">forge</a
				>{/if}
			{#if B.state === 'seated'}<span
					class="pulse"
					class:hold={B.strand === 'holding'}
					title="{STATE_LABEL.seated} · {B.strand}"
				></span>{/if}
			{#if B.open || B.waits}<span class="badge">{WORDS.waits}</span
				>{:else if B.state === 'mine'}<span class="badge mine" class:stall={B.stall}
					>{B.stall ? 'no body' : STATE_LABEL.mine}</span
				>{/if}
			{#if B.ready}<span
					class="badge ready"
					title="every wish on this thread has a delivery or is closed">to settle</span
				>{/if}
		</h2>
		{#if B.why}<div class="why {B.waits ? 'due' : B.state === 'waiting' ? 'waiting' : 'mine'}">
				{B.why}
			</div>{/if}
		{#if (B.unanswered || []).length}<div class="why unans">
				{B.unanswered!.length} letter{B.unanswered!.length > 1 ? 's' : ''} of yours unanswered:
				{#each B.unanswered || [] as id (id)}<button
						type="button"
						class="ref"
						onclick={() => b.openThing(id)}
						>{short(id)}{#if b.missed === id}
							· not on the board{/if}</button
					>
				{/each}
			</div>{/if}
		<div class="state">
			{!inbox ? STATE_LABEL[bst(t)] : ''}{#if strand}
				· {strand.id.slice(-6)} {strand.body || ''} {strand.state || ''}{/if}{#if t.plan?.total}
				· <span class="plan">plan {t.plan.done}/{t.plan.total}</span
				>{/if}{#if inbox && t.plan?.bytes != null && t.plan?.cap}
				· <span
					class="bytes"
					class:over={t.plan.bytes > t.plan.cap * 0.9}
					title="Plan bytes, carried at every wake; the conversation's README keeps it under {t.plan
						.cap}">{t.plan.bytes}/{t.plan.cap} B</span
				>{/if}
		</div>
	</div>
	{#if inbox}<RenderScope name="Calls"><Calls calls={B.calls || []} /></RenderScope>{/if}
	<div class="messages" bind:this={pane} {onscroll}>
		{#if !inbox}<RenderScope name="Ledger"><Ledger {t} {letters} /></RenderScope>
			{#if b.store.threads.get(t.id)?.more}<button
					type="button"
					class="empty older"
					onclick={() => b.older(t.id)}
					>{b.loading.has(t.id) ? 'loading…' : '▾ older letters'}</button
				>{/if}
		{:else if more}<div class="empty older">
				{b.loading.has(t.id) ? 'loading…' : '▴ older'}
			</div>{/if}
		{#if inbox}
			{#if b.conversationWish}<div class="conversation-wish">
					<button
						type="button"
						class="close"
						aria-label="close the wish"
						onclick={() => (b.conversationWish = null)}>×</button
					><Ledger {t} letters={[]} only={b.conversationWish} />
				</div>{/if}
			<div class="chat"><LetterTree {letters} col={t.id} {inbox} /></div>
		{/if}
	</div>
	{#if now}
		<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
		<div class="nowbar" onclick={() => pane && (pane.scrollTop = pane.scrollHeight)}>
			<b
				>now{#if ai >= 0}<span class="stn" title={stepText(steps[ai].text)}
						>{` · step ${ai + 1}`}</span
					>{/if}{now.say ? ' · ' + now.say : ''}<span class="t"
					>{` · ${now.verb}${!now.since ? '' : ' ' + (now.abs ? now.since.slice(11, 16) + 'Z' : dur(secs(now.since, new Date(b.now).toISOString())))}`}</span
				></b
			>{#if now.open[0]}<span class="oc">{` · ${what(now.open[0])}`}</span>{/if}
		</div>
	{/if}
</section>
