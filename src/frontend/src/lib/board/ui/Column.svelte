<script lang="ts">
	import CallCard from './CallCard.svelte';
	import { bst, STATE_LABEL } from '../order.ts';
	import { WORDS } from '../../marks.ts';
	import RenderScope from './RenderScope.svelte';
	import Mark from '../../Mark.svelte';
	// One column. The inbox: heading, the call stack, every letter. A thread (6lozd 3, 4958) has no mode: its ledger pinned
	// on top (a press on the heading grows it over the column), the history with its tapes, the now-line while a body runs.
	import { tick } from 'svelte';
	import type { Letter, Thread } from '../types.ts';
	import { dur, hue, secs, short, stepText, threadColour } from '../text.ts';
	import { liveOf, what } from '../tape.ts';

	import LetterTree from './LetterTree.svelte';
	import Ledger from './Ledger.svelte';
	import Calls from './Calls.svelte';
	import Ref from './Ref.svelte';
	import { strip } from '../calls.ts';
	import { rowsTitle, threadRows } from '../needs.ts';

	import { board, WINDOW } from './board.svelte.ts';
	import { landAt } from '../place.ts';
	let { t, inbox = false, letters }: { t: Thread; inbox?: boolean; letters: Letter[] } = $props();
	const b = board();
	const B = $derived(t.board || {});
	// A thread drawn as the phone's thread screen: rolled up over the first screen on a phone, the thread column on a
	// desktop (desk-flow: the same chronological timeline at every width).
	const chatSheet = $derived(!inbox && (b.sheet === t.id || b.third === t.id));
	// the box's dot on this thread's title (board-lens): pressed, or the box stands under this thread and nothing
	// more specific holds the dot
	const titleDot = $derived(
		!inbox &&
			!b.replying &&
			!b.answering &&
			!b.armed &&
			(b.draftThread === t.id ||
				(b.draftThread === undefined &&
					(b.sheet === t.id || (!b.phone && !b.wide && b.third === t.id))))
	);
	const colour = $derived(chatSheet ? threadColour(t.id) : hue(t.id));
	const sheeted = $derived(chatSheet);
	const sheetCard = $derived.by(() => {
		if (!sheeted || (chatSheet && !b.sheetWish)) return;
		const wishes = new Set(b.model?.wishes.filter((w) => w.thread === t.id).map((w) => w.wish));
		const mine = [...b.lists.asks, ...b.lists.judge].filter(
			(card) =>
				card.thread === t.id ||
				(card.thread === 'inbox' &&
					(wishes.has(card.call.wish) || wishes.has(card.call.parent ?? '')))
		);
		return mine.find((card) => card.call.wish === b.sheetWish) ?? mine[0];
	});
	const strand = $derived((t.strands || []).slice(-1)[0]);
	const rows = $derived(inbox ? null : threadRows(b.model?.wishes ?? [], t.id));
	const now = $derived(
		strand && strand.state === 'working' ? liveOf(strand, b.model?.live || {}) : null
	);
	// One line under the name says the strongest thing in plain words (his 12076): what waits for him, then a thread
	// that is stuck, then its body at work, else its state. The body's id is for the title, not the line.
	const waiting = $derived(!!(B.open || B.waits));
	const say = (head: string) =>
		!B.why
			? head
			: B.why.toLowerCase().startsWith(head.toLowerCase())
				? B.why
				: `${head}: ${B.why}`;
	const line = $derived.by(() => {
		if (!inbox && t.work)
			return { text: t.work.line, kind: t.work.kind || (t.work.owner === 'nobody' ? 'mine' : '') };
		if (t.blocked_on) return { text: t.blocked_on, kind: 'mine' };
		if (waiting && B.ready) return { text: `${WORDS.waits}: to settle`, kind: 'due' };
		if (waiting) return { text: say(WORDS.waits), kind: 'due' };
		const ready = B.ready ? ' · to settle' : '';
		if (B.state === 'mine')
			return { text: say(B.stall ? 'no body' : STATE_LABEL.mine) + ready, kind: 'mine' };
		if (strand?.state === 'working')
			return { text: `${strand.body || 'its body'} is working${ready}`, kind: 'work' };
		if (strand?.state === 'holding')
			return { text: `${strand.body || 'its body'} is paused${ready}`, kind: 'hold' };
		return { text: (inbox ? '' : STATE_LABEL[bst(t)]) + (inbox ? '' : ready), kind: '' };
	});
	const folded = $derived(waiting || B.state === 'mine');
	const steps = $derived(t.steps || []);
	const ai = $derived(steps.findIndex((s) => !s.receipt));

	let pane: HTMLElement | undefined = $state();
	let openedChat = false;
	let first = true,
		landing = true;
	// Stick to the bottom when the reader is there (or on first paint); a reader scrolled up keeps the place. A thread's
	// very first paint lands where the last page's reader stood in it (place.ts), when that was not the bottom. The
	// conversation always opens at its newest: its column holds every letter (5271 of them, 650,000 px on the live
	// board at 390 px), so a saved pixel offset landed weeks back in the middle of a chain (his phone, 2026-11-30).
	$effect.pre(() => {
		void letters.length;
		if (!pane) return;
		/* a cold paint before this column's part arrived is not its first paint */
		if (b.model?.partial && !b.store.threads.has(t.id)) return;
		const at = landing && !inbox ? landAt(b.place.y[t.id]) : null;
		landing = false;
		/* only the inbox reads in time and sticks to its newest; a thread opens at its top, the wish that waits first */
		const bottom = inbox && (first || pane.scrollHeight - pane.clientHeight - pane.scrollTop < 40);
		first = false;
		if (at != null && !chatSheet) tick().then(() => pane && (pane.scrollTop = at));
		else if (bottom) tick().then(() => pane && (pane.scrollTop = pane.scrollHeight));
	});
	// A sheet opens at its newest, or where its reader left it for the conversation (Board keeps that in returnTop).
	// When an item was opened directly, openThing scrolls to it after this paint.
	$effect.pre(() => {
		void letters.length;
		if (!chatSheet || !pane) {
			openedChat = false;
			return;
		}
		if (b.model?.partial && !b.store.threads.has(t.id)) return;
		const scroll = pane;
		const near = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 50;
		const back = openedChat ? undefined : b.returnTop.get(t.id);
		if (back !== undefined) {
			b.returnTop.delete(t.id);
			tick().then(() => (scroll.scrollTop = back));
		} else if (!sheetCard && (!openedChat || (near && !fetchingOlder)))
			tick().then(() => (scroll.scrollTop = scroll.scrollHeight));
		openedChat = true;
	});
	// A pane that shrinks (the plan grows over the column, the composer grows) keeps a reader at the bottom there, rather
	// than cutting the last letter mid-sentence (wvut8 4).
	let low = true;
	// Two small jumps in the conversation, to the top of what is held and to the newest, each while its end is out of
	// sight.
	let atTop = $state(false),
		atEnd = $state(true);
	$effect(() => {
		if (!pane || !inbox) return;
		const p = pane;
		const keep = () => {
			low = p.scrollHeight - p.clientHeight - p.scrollTop < 40;
			atEnd = low;
			atTop = p.scrollTop < 40 && !hidden;
			// back at the newest, the window shrinks to it again: what unmounts is far above, out of sight
			if (low && (b.shown.has(t.id) || b.reach.has(t.id))) {
				b.shown.delete(t.id);
				b.reach.delete(t.id);
			}
			if (low) b.away.delete(t.id);
			else if (!b.away.has(t.id)) b.away.add(t.id);
		};
		const ro = new ResizeObserver(() => low && (p.scrollTop = p.scrollHeight));
		p.addEventListener('scroll', keep, { passive: true });
		ro.observe(p);
		return () => (ro.disconnect(), p.removeEventListener('scroll', keep));
	});
	// Near the top, the older letters mount above (held ones first, then the server's); the reader stays on the letter
	// they were reading.
	let hidden = $state(0);
	const more = $derived(!!hidden || (!!b.model && !!b.store.threads.get(t.id)?.more));
	// A jump to the top lands on the oldest letter held; only a reader's own scroll there loads the ones before it.
	let jumped = false;
	let fetchingOlder = false;
	async function previous() {
		if (!pane || fetchingOlder || !b.store.threads.get(t.id)?.more) return;
		const scroll = pane;
		const height = scroll.scrollHeight;
		const top = scroll.scrollTop;
		fetchingOlder = true;
		try {
			if (!(await b.older(t.id))) return;
			await tick();
			scroll.scrollTop = top + scroll.scrollHeight - height;
		} finally {
			fetchingOlder = false;
		}
	}
	async function onscroll() {
		if (chatSheet && pane && pane.scrollTop < 80 && pane.scrollHeight > pane.clientHeight) {
			await previous();
			return;
		}
		if (jumped) return void (jumped = false);
		if (!pane || !inbox || !more || pane.scrollTop > 200) return;
		const h = pane.scrollHeight;
		if (hidden) b.shown.set(t.id, (b.shown.get(t.id) ?? WINDOW) + WINDOW);
		else if (!(await b.older(t.id))) return;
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
	class:red={B.red || (!inbox && (t.work?.red || t.work?.owner === 'nobody'))}
	class:stall={B.stall}
	data-column={t.id}
	data-b={inbox ? '' : bst(t)}
	style:--h={colour}
	onmouseenter={() => !inbox && (b.hovered = t.id)}
	onmouseleave={() => b.hovered === t.id && (b.hovered = null)}
>
	<div class="heading">
		<h2>
			<button type="button" class="home" aria-label="back to the overview" onclick={() => b.home()}
				>‹</button
			>{#if !inbox}<Mark m={{ kind: 'thread', state: 'one' }} />{/if}<span class="name"
				>{inbox ? 'conversation' : t.id}</span
			>{#if !inbox}<button
					type="button"
					class="about-title"
					data-about-thread={t.id}
					aria-pressed={titleDot}
					aria-label={titleDot ? 'Drop: what you write is about ' + t.id : 'Write about ' + t.id}
					title={titleDot ? 'what you write is about this thread' : 'write about this thread'}
					onclick={() => (titleDot ? b.dropAbout() : b.talkAbout(t.id))}><i></i></button
				>{/if}{#if B.state === 'settled'}<button
					type="button"
					class="unsettle"
					title="back into the settled stack"
					onclick={() => (b.settledOpen.delete(t.id), b.persist())}>×</button
				>{/if}{#if b.third === t.id}<button
					type="button"
					class="shut"
					aria-label="close the thread"
					title="close the thread"
					onclick={() => {
						b.opened = null;
						b.selected = null;
						b.selectedThread = null;
					}}>×</button
				>{/if}{#if t.url}<a
					class="forge"
					href={t.url}
					target="_blank"
					rel="noopener"
					title="open on the forge"
					aria-label="open on the forge">↗</a
				>{/if}
		</h2>
		<div
			class="state"
			data-say={line.kind || undefined}
			title={!inbox && t.work?.title
				? t.work.title
				: strand
					? `${strand.id.slice(-6)} ${strand.body || ''} ${strand.state || ''}`
					: undefined}
		>
			{#if strand?.state === 'working' || strand?.state === 'holding'}<span
					class="pulse"
					class:hold={strand.state === 'holding'}
				></span>{/if}<span class="say">{line.text}</span>{#if !inbox && t.work?.plan}
				· <span class="plan">{t.work.plan}</span>
			{:else if (inbox || !t.work) && t.plan?.total}
				{line.text ? ' · ' : ''}<span class="plan">plan {t.plan.done}/{t.plan.total}</span
				>{/if}{#if rows}
				{line.text || t.plan?.total ? ' · ' : ''}<span
					class="rows"
					class:due={rows.met < rows.total}
					title={rowsTitle(rows)}
					style:--met="{(100 * rows.checked) / rows.total}%"
					style:--word="{(100 * rows.met) / rows.total}%"
					>rows {rows.met}/{rows.total}<i class="rows-bar" aria-hidden="true"></i></span
				>{#if rows.yours}
					· <span class="rows-yours" title="proposed rows: each waits on your word"
						>{rows.yours} waits on you</span
					>{/if}{/if}{#if inbox && t.plan?.bytes != null && t.plan?.cap}
				· <span
					class="bytes"
					class:over={t.plan.bytes > t.plan.cap * 0.9}
					title="Plan bytes, carried at every wake; the conversation's README keeps it under {t.plan
						.cap}">{t.plan.bytes}/{t.plan.cap} B</span
				>{/if}
		</div>
		{#if B.why && !folded}<div class="why {B.state === 'waiting' ? 'waiting' : 'mine'}">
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
	</div>
	{#if inbox}<RenderScope name="Calls"><Calls calls={B.calls || []} /></RenderScope>{/if}
	<div class="messages" bind:this={pane} {onscroll}>
		{#if sheetCard}
			{@const sheetCall = sheetCard.call}
			{@const sheetResult = strip(sheetCall, b.model?.wishes ?? [])}
			<div class="sheet-call">
				<CallCard
					call={sheetCall}
					thread={t.id}
					{colour}
					goal={sheetCard.goal}
					sending={b.sending.has(sheetCall.wish)}
					onPick={() =>
						b.answer(
							sheetCall.wish,
							sheetCall.kind === 'ask' ? 'done' : 'agree',
							sheetCall.delivery_id
						)}
					onWrite={() => b.answer(sheetCall.wish, 'correct', sheetCall.delivery_id)}
					onTag={() => b.go(t.id)}
					pinned
				>
					{#snippet result()}
						{#if sheetResult}
							<div class="opened-result" data-result={sheetResult.kind}>
								<b>{sheetResult.label}</b>
								{#if sheetResult.detail}<p>{sheetResult.detail}</p>{/if}
								{#if sheetResult.kind === 'picture' && /^https?:/.test(sheetResult.ref)}
									<img src={sheetResult.ref} alt={sheetResult.detail || sheetResult.label} />
								{/if}
								<p class="ref-line"><Ref ref={sheetResult.ref} /></p>
							</div>
						{/if}
					{/snippet}
				</CallCard>
			</div>
		{/if}
		{#if !inbox}
			{#if chatSheet}
				{#if b.store.threads.get(t.id)?.more}
					<button type="button" class="chat-page" onclick={previous} disabled={b.loading.has(t.id)}>
						{b.loading.has(t.id) ? 'Loading…' : 'Older messages'}
					</button>
				{/if}
				<RenderScope name="Ledger"><Ledger {t} {letters} chronological /></RenderScope>
			{:else}
				<RenderScope name="Ledger"><Ledger {t} {letters} /></RenderScope>
			{/if}
			{#if !chatSheet && b.store.threads.get(t.id)?.more}<button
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
			<div class="chat"><LetterTree {letters} col={t.id} {inbox} bind:hidden /></div>
			{#if !atTop || !atEnd}<div class="jumps">
					<div>
						{#if !atTop}<button
								type="button"
								aria-label="to the top"
								onclick={async () => {
									// the top of what is held: every held letter mounts first
									b.shown.set(t.id, Infinity);
									await tick();
									jumped = true;
									if (pane) pane.scrollTop = 0;
								}}>▴ top</button
							>{/if}
						{#if !atEnd}<button
								type="button"
								aria-label="to the newest letter"
								onclick={() => pane && (pane.scrollTop = pane.scrollHeight)}>▾ newest</button
							>{/if}
					</div>
				</div>{/if}
		{/if}
	</div>
	{#if now && !chatSheet}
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
