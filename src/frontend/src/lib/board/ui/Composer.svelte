<script lang="ts">
	import { board } from './board.svelte.ts';
	import Mark from '../../Mark.svelte';
	import CallCard from './CallCard.svelte';
	import DraftComments from './DraftComments.svelte';
	import { untrack } from 'svelte';
	let { thread }: { thread?: string } = $props();
	const b = board();
	const freshCard = $derived(
		b.fresh ? (b.lists.asks.find((c) => c.call.wish === b.fresh) ?? null) : null
	);
	const takeFresh = (act: 'pick' | 'write') => {
		const card = freshCard;
		if (!card) return;
		b.fresh = null;
		const ask = card.call.kind === 'ask';
		void b.answer(
			card.call.wish,
			act === 'write' ? 'correct' : ask ? 'done' : 'agree',
			card.call.delivery_id
		);
	};
	// the thread on the screen (Board.onScreen), else the conversation
	const target = $derived(b.draftThread ?? thread ?? b.onScreen ?? undefined);
	let expanded = $state(false);
	let showAll = $state(false);
	// The shelf holds the stashed messages only. The one in the box is saved too, after a pause, but listing it there
	// put a row under his finger and its drop emptied the box (his phone, 2026-11-30 12:17Z).
	const stashed = $derived(b.draftsHere.filter((d) => d.id !== b.draftId));
	const count = $derived(stashed.length);
	const chosen = $derived(b.draftItems.find((d) => d.id === b.draftId));
	const visible = $derived(showAll ? stashed : stashed.slice(-3));
	// The message being typed gets a row of its own while other messages wait on the shelf (his 12089): a one-line
	// preview read from the box, never from the board. It appears on the first key, in a slot above the list, so it
	// moves no stashed row under his finger; its drop is the only control on the shelf that removes typed text.
	const live = $derived(count > 0 && !!b.draft.trim());
	const dropLive = () =>
		b.draftId && b.draftItems.some((d) => d.id === b.draftId)
			? void b.dropDraft(b.draftId)
			: b.clearDraft();
	let ta: HTMLTextAreaElement | undefined = $state();
	let area: HTMLDivElement | undefined = $state();
	// The shelf folds when he presses or focuses something outside the composer. Not on focusout: Safari gives a
	// tapped button no focus, so a tap on a stashed row blurred the box with nowhere to go, the shelf folded under
	// his finger and the row was never picked (his phone, 2026-11-30).
	$effect(() => {
		if (!expanded) return;
		const away = (e: Event) => {
			if (area && !area.contains(e.target as Node)) expanded = showAll = false;
		};
		document.addEventListener('pointerdown', away, true);
		document.addEventListener('focusin', away, true);
		return () => {
			document.removeEventListener('pointerdown', away, true);
			document.removeEventListener('focusin', away, true);
		};
	});
	// A press inside the composer that leaves the box (Safari focuses no button) is not leaving the composer: saving
	// then would add a row and shift the shelf under his finger before the tap lands.
	let pressing = false;
	const press = () => {
		pressing = true;
		addEventListener('pointerup', () => setTimeout(() => (pressing = false)), { once: true });
	};
	const stash = () => {
		expanded = true;
		void b.saveDraft(true);
		ta?.focus();
	};
	// A clear upward swipe that starts on the box stashes it (his ask, 2026-11-30). Only when the box has nothing
	// further down to scroll to, so a swipe that reads a long message is never taken; sideways and slow drags are
	// scrolls too. The button stays for everyone else.
	let swipe: { x: number; y: number; t: number } | null = null;
	const swipeStart = (e: TouchEvent) => {
		const el = e.currentTarget as HTMLTextAreaElement;
		const p = e.touches[0];
		swipe =
			e.touches.length === 1 && el.scrollTop + el.clientHeight >= el.scrollHeight - 1
				? { x: p.clientX, y: p.clientY, t: e.timeStamp }
				: null;
	};
	const swipeEnd = (e: TouchEvent) => {
		const s = swipe,
			p = e.changedTouches[0];
		swipe = null;
		if (!s || !p || !b.draft.trim() || b.sendingMessage) return;
		const up = s.y - p.clientY,
			side = Math.abs(p.clientX - s.x);
		if (up >= 60 && side < up / 2 && e.timeStamp - s.t < 700) stash();
	};
	// Focus on the press that starts an answer or a correction, never on a draft restored with the page.
	let pressed = untrack(() => b.focusAsk);
	$effect(() => {
		const n = b.focusAsk;
		if (n === pressed || !ta) return;
		pressed = n;
		ta.focus();
		ta.setSelectionRange(ta.value.length, ta.value.length);
	});
</script>

<div
	class="write-area"
	bind:this={area}
	onpointerdowncapture={press}
	onfocusout={(e) => {
		if (!pressing && !e.currentTarget.contains(e.relatedTarget as Node)) {
			b.writing = false;
			void b.saveDraft();
		}
	}}
>
	{#if freshCard && !thread}
		<div class="fresh" data-fresh={freshCard.call.wish}>
			<CallCard
				call={freshCard.call}
				thread={freshCard.thread}
				goal={freshCard.goal}
				sending={b.sending.has(freshCard.call.wish)}
				later={() => (b.fresh = null)}
				onPick={() => takeFresh('pick')}
				onWrite={() => takeFresh('write')}
				onTag={() => b.go(freshCard.thread)}
			/>
		</div>
	{/if}
	{#if expanded && (count || chosen?.comments?.length)}
		<section class="draft-shelf" aria-label="Unsent drafts">
			{#if live}<div class="draft-row draft-live">
					<button
						type="button"
						class="draft-now"
						aria-label="The message you are writing"
						onclick={() => ta?.focus()}
					>
						<Mark m={{ kind: 'letter', state: 'draft' }} />
						<span>{b.draft.replace(/\s+/g, ' ').trim()}</span>
						<small>writing</small>
					</button>
					<button
						type="button"
						class="draft-drop"
						aria-label="Drop the message you are writing"
						disabled={b.sendingMessage}
						onclick={dropLive}>drop</button
					>
				</div>{/if}
			<div class="draft-list">
				{#if count > 3}<button
						type="button"
						class="draft-count"
						onclick={() => (showAll = !showAll)}
						aria-expanded={showAll}>{showAll ? 'Show three' : count + ' drafts'}</button
					>{/if}
				{#each visible as row (row.id)}
					<div class="draft-row">
						<button type="button" class="draft-pick" onclick={() => b.pickDraft(row)}>
							<Mark m={{ kind: 'letter', state: 'draft' }} />
							<span>{row.body.replace(/\s+/g, ' ')}</span>
							{#if row.comments?.length}
								<small
									><Mark m={{ kind: 'letter', state: 'res' }} />
									{row.comments.length}
									{row.comments.length === 1 ? 'comment' : 'comments'}</small
								>
							{/if}
						</button>
						<button
							type="button"
							class="draft-drop"
							aria-label={'Drop draft ' + row.body.slice(0, 40)}
							disabled={b.sendingMessage}
							onclick={() => b.dropDraft(row.id)}>drop</button
						>
					</div>
				{/each}
				{#if chosen?.comments?.length}<DraftComments comments={chosen.comments} />{/if}
			</div>
		</section>
	{/if}
	{#if b.refs.length}<div id="refs">
			<span class="dim">refs</span>
			{#each b.refs as r (r.t)}{#if r.id}<button
						type="button"
						class="ref"
						onclick={() => b.openThing(r.id!)}
						>&{r.t} is {r.id}{#if b.missed === r.id}
							· not on the board{/if}</button
					>{:else}<span class="ref miss" title="the loom will send it unlinked and tell the thread"
						>&{r.t} · not in the ledger</span
					>{/if}{/each}
		</div>{/if}
	<form
		id="compose"
		onsubmit={(e) => {
			e.preventDefault();
			b.send(thread);
		}}
	>
		<label for="say"
			>{b.answering ? 'answer' : target && target !== 'inbox' ? 'in ' + target : 'to brnrd'}</label
		>
		<textarea
			id="say"
			bind:this={ta}
			value={b.draft}
			ontouchstart={swipeStart}
			ontouchend={swipeEnd}
			ontouchcancel={() => (swipe = null)}
			onfocus={() => {
				b.writing = true;
				expanded = true;
			}}
			placeholder={target && target !== 'inbox' ? 'write in ' + target + '…' : 'write to brnrd…'}
			oninput={(e) => {
				b.force = false;
				b.typeDraft(e.currentTarget.value, thread);
				if (b.draft.includes('&') && !b.beads) void b.wantBeads();
			}}
			onkeydown={(e) => {
				if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
					e.preventDefault();
					b.send(thread);
				}
			}}></textarea>
		{#if count && !expanded}<button
				type="button"
				class="draft-count"
				aria-expanded="false"
				onclick={() => (expanded = true)}>{count} {count === 1 ? 'draft' : 'drafts'}</button
			>{/if}
		{#if b.draft.trim()}<button
				type="button"
				class="keep-draft"
				aria-label="Stash this message"
				title="Put this message aside with your drafts and start another; tap it there to come back"
				disabled={b.sendingMessage}
				onclick={stash}>stash</button
			>{/if}
		<button disabled={b.sendingMessage}>send</button>
		{#if b.answering}<button
				type="button"
				onclick={() => {
					b.answering = null;
					b.keep();
				}}>cancel</button
			>{/if}
		{#if b.sendError}<span class="err" role="status">{b.sendError}</span>{:else if b.draftNote}<span
				class="note"
				role="status">{b.draftNote}</span
			>{/if}
	</form>
</div>
