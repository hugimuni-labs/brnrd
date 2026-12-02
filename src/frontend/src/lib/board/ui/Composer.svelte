<script lang="ts">
	import { threadColour } from '../text.ts';
	import { board } from './board.svelte.ts';
	import Mark from '../../Mark.svelte';
	import CallCard from './CallCard.svelte';
	import DraftComments from './DraftComments.svelte';
	import Face from './Face.svelte';
	import { tick, untrack } from 'svelte';
	// `box` is set only where two boxes stand on one screen (a desktop's conversation and its opened thread): the
	// thread's box suffixes its ids (the conversation's keeps the bare ones), and the live text shows in the box of its
	// own thread only. Without it nothing here differs.
	let { thread, box, onPull }: { thread?: string; box?: string; onPull?: () => void } = $props();
	const sfx = $derived(box === 'thread' ? '-thread' : '');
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
	const mine = $derived(thread ?? b.onScreen ?? 'inbox');
	// the conversation's box also holds a draft whose thread has no box on the screen
	const owns = $derived(
		!box ||
			(b.draftThread ?? b.onScreen ?? 'inbox') === mine ||
			(mine === 'inbox' && (b.draftThread ?? 'inbox') !== b.third)
	);
	const text = $derived(owns ? b.draft : '');
	const answering = $derived(owns ? b.answering : null);
	// A reply to one of my messages: one quoted line above the box. An ask's answer takes the place and the send.
	const replying = $derived(owns && !answering ? b.replying : null);
	const answerLine = $derived(
		answering ? b.lists.asks.find(({ call }) => call.wish === answering)?.call.line : undefined
	);
	const target = $derived(
		box
			? owns
				? (b.draftThread ?? mine)
				: mine
			: (b.draftThread ?? thread ?? b.onScreen ?? undefined)
	);
	const threadTarget = $derived(target && target !== 'inbox' ? target : null);
	const leaveThread = () => {
		b.retargetDraft('inbox');
		if (thread && thread !== 'inbox') b.home();
	};
	const typed = (value: string) => {
		b.force = false;
		if (box && !owns) void b.saveDraft(true);
		b.typeDraft(value, box ? mine : thread);
		if (b.draft.includes('&') && !b.beads) void b.wantBeads();
	};
	let expanded = $state(false);
	// The shelf holds the stashed messages only. The one in the box is saved too, after a pause, but listing it there
	// put a row under his finger and its drop emptied the box (his phone, 2026-11-30 12:17Z).
	const stashed = $derived(
		(box ? b.draftsOf(mine) : b.draftsHere).filter((d) => d.id !== b.draftId)
	);
	const count = $derived(stashed.length);
	const chosen = $derived(b.draftItems.find((d) => d.id === b.draftId));
	let list: HTMLDivElement | undefined = $state();
	const newest = $derived(stashed.at(-1)?.id);
	$effect(() => {
		// Opening the shelf or keeping a new draft brings its newest row into view.
		// Changes to the writing preview leave a reader's scroll position alone.
		if (list && newest) list.scrollTop = list.scrollHeight;
	});
	const live = $derived(count > 0 && !!text.trim());
	const dropLive = () =>
		b.draftId && b.draftItems.some((d) => d.id === b.draftId)
			? void b.dropDraft(b.draftId)
			: b.clearDraft();
	let ta: HTMLTextAreaElement | undefined = $state();
	let area: HTMLDivElement | undefined = $state();
	// Files (self threads/web-files): the picker (a phone offers its photos and camera there) or a pasted image.
	let picker: HTMLInputElement | undefined = $state();
	const paste = (e: ClipboardEvent) => {
		const files = [...(e.clipboardData?.files ?? [])];
		if (!files.length) return;
		e.preventDefault();
		b.attach(files, true);
	};
	// The shelf folds when he presses or focuses something outside the composer. Not on focusout: Safari gives a
	// tapped button no focus, so a tap on a stashed row blurred the box with nowhere to go, the shelf folded under
	// his finger and the row was never picked (his phone, 2026-11-30).
	$effect(() => {
		if (!expanded) return;
		const away = (e: Event) => {
			if (area && !area.contains(e.target as Node)) expanded = false;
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
	// Held send (self threads/aside): about half a second on the button opens send and aside; a tap sends as ever.
	// A right click, the menu key or an arrow key on the button opens the same menu without a long press.
	const HOLD_MS = 500;
	let menu = $state(false);
	let sendWrap: HTMLSpanElement | undefined = $state();
	let holdTimer: ReturnType<typeof setTimeout> | undefined;
	let held = false;
	const openMenu = (focus = false) => {
		if (answering || b.sendingMessage) return;
		menu = true;
		if (focus)
			void tick().then(() =>
				sendWrap?.querySelector<HTMLButtonElement>('[role=menuitem]')?.focus()
			);
	};
	const closeMenu = (refocus = false) => {
		menu = false;
		if (refocus) sendWrap?.querySelector<HTMLButtonElement>('.send')?.focus();
	};
	const holdStart = (e: PointerEvent) => {
		held = false;
		if (e.button !== 0) return;
		clearTimeout(holdTimer);
		holdTimer = setTimeout(() => {
			held = true;
			openMenu();
		}, HOLD_MS);
	};
	const holdEnd = () => clearTimeout(holdTimer);
	const sendAs = (aside: boolean) => {
		closeMenu();
		if (owns) void b.send(box ? mine : thread, aside ? { aside } : undefined);
	};
	const menuKey = (e: KeyboardEvent) => {
		const items = [...(sendWrap?.querySelectorAll<HTMLButtonElement>('[role=menuitem]') ?? [])];
		const at = items.indexOf(document.activeElement as HTMLButtonElement);
		if (e.key === 'Escape') {
			e.preventDefault();
			closeMenu(true);
		} else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
			e.preventDefault();
			items[(at + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length]?.focus();
		}
	};
	$effect(() => {
		if (!menu) return;
		const away = (e: Event) => {
			if (sendWrap && !sendWrap.contains(e.target as Node)) menu = false;
		};
		document.addEventListener('pointerdown', away, true);
		document.addEventListener('focusin', away, true);
		return () => {
			document.removeEventListener('pointerdown', away, true);
			document.removeEventListener('focusin', away, true);
		};
	});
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
		if (!s || !p || b.sendingMessage) return;
		const up = s.y - p.clientY,
			side = Math.abs(p.clientX - s.x);
		if (up >= 60 && side < up / 2 && e.timeStamp - s.t < 700) {
			if (text.trim()) stash();
			else onPull?.();
		}
	};
	// The box grows with the text up to six lines, then scrolls inside itself. A pane above it that was at its end
	// stays at its end, so the letter he is answering does not slide under the growing box.
	const LINES = 6;
	// From the second line the box takes a row of its own and the buttons go under it (a phone, board.css): at 390 px
	// they left it 45% of the width, 14 characters a line (his phone, 2026-12-02 14:33Z). It goes back only when the
	// box empties, so a text that fits one wide line does not flip the row back and forth.
	let multi = $state(false);
	const fit = () => {
		if (!ta) return;
		const before = ta.offsetHeight;
		const host = area?.parentElement;
		const held = host
			? [...host.querySelectorAll<HTMLElement>('#overview, .sheet-letters')].filter(
					(el) => el.scrollHeight - el.clientHeight - el.scrollTop < 2
				)
			: [];
		ta.style.height = 'auto';
		const css = getComputedStyle(ta);
		const border = parseFloat(css.borderTopWidth) + parseFloat(css.borderBottomWidth);
		const pad = parseFloat(css.paddingTop) + parseFloat(css.paddingBottom);
		const cap = parseFloat(css.lineHeight) * LINES + pad + border;
		ta.style.height = Math.min(ta.scrollHeight + border, cap) + 'px';
		if (!ta.value.trim()) multi = false;
		else if (ta.scrollHeight + border > parseFloat(css.lineHeight) + pad + border + 4) multi = true;
		const grew = ta.offsetHeight - before;
		if (grew) for (const el of held) el.scrollTop += grew;
	};
	$effect(() => {
		void text;
		void ta;
		fit();
	});
	$effect(() => {
		// the row moved: the box has a new width, so its height is measured again
		void multi;
		void tick().then(fit);
	});
	$effect(() => {
		addEventListener('resize', fit);
		return () => removeEventListener('resize', fit);
	});

	// The writing page: the same text, the same thread, a whole screen to write in. It is a modal dialog so it lies
	// above the sheet's clipping; closing it only hides it, the text never left the box's store.
	let page = $state(false);
	let paged: HTMLDialogElement | undefined = $state();
	let pageTa: HTMLTextAreaElement | undefined = $state();
	const openPage = async () => {
		page = true;
		b.writing = true;
		await tick();
		if (!paged || paged.open) return;
		paged.showModal();
		pageTa?.focus();
		pageTa?.setSelectionRange(pageTa.value.length, pageTa.value.length);
	};
	const closePage = () => paged?.close();
	const pageSend = async () => {
		if (!owns) return;
		await b.send(box ? mine : thread);
		if (!b.draft.trim()) closePage();
	};
	const pageKeep = () => {
		void b.saveDraft(true);
		expanded = true;
		closePage();
	};
	// A phone's keyboard covers the lower screen: the page takes the part that stays visible.
	$effect(() => {
		const vv = visualViewport;
		if (!page || !paged || !vv) return;
		const el = paged;
		const follow = () => {
			if (!matchMedia('(max-width: 799px)').matches) return;
			el.style.height = vv.height + 'px';
			el.style.top = vv.offsetTop + 'px';
		};
		follow();
		vv.addEventListener('resize', follow);
		vv.addEventListener('scroll', follow);
		return () => {
			vv.removeEventListener('resize', follow);
			vv.removeEventListener('scroll', follow);
		};
	});

	// Focus on the press that starts an answer or a correction, never on a draft restored with the page.
	let pressed = untrack(() => b.focusAsk);
	$effect(() => {
		const n = b.focusAsk;
		if (n === pressed || !ta) return;
		pressed = n;
		if (!owns) return;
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
	{#if freshCard && (box ? box === 'conv' : !thread)}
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
			{#if count}
				<p class="draft-total">{count} kept</p>
				<div class="draft-list" bind:this={list}>
					{#each stashed as row (row.id)}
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
				</div>
				<div class="draft-live-slot">
					{#if live}<div class="draft-row draft-live">
							<button
								type="button"
								class="draft-now"
								aria-label="The message you are writing"
								onclick={() => ta?.focus()}
							>
								<Mark m={{ kind: 'letter', state: 'draft' }} />
								<span>{text.replace(/\s+/g, ' ').trim()}</span>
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
				</div>
			{/if}
			{#if chosen?.comments?.length}<DraftComments comments={chosen.comments} />{/if}
		</section>
	{/if}
	{#if owns && b.refs.length}<div id={'refs' + sfx}>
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
	{#if onPull}
		<button
			type="button"
			class="write-grip"
			aria-label="Pull up brnrd"
			onclick={onPull}
			onpointerdown={(e) => {
				if (e.button !== 0) return;
				const handle = e.currentTarget as HTMLButtonElement;
				const y = e.clientY;
				handle.setPointerCapture(e.pointerId);
				handle.addEventListener(
					'pointerup',
					(end) => {
						if (y - end.clientY > 50) onPull?.();
					},
					{ once: true }
				);
			}}><i></i></button
		>
	{/if}
	{#if answering}
		<div class="answer-context">
			<span id={'answer-context' + sfx}>Answering: {answerLine || answering}</span>
			<button
				type="button"
				onclick={() => {
					b.answering = null;
					b.keep();
				}}>cancel</button
			>
		</div>
	{/if}
	{#if replying}
		<div class="reply-context">
			<span id={'reply-context' + sfx}>{replying.line}</span>
			<button type="button" aria-label="Cancel the reply" onclick={() => (b.replying = null)}
				>×</button
			>
		</div>
	{/if}
	{#if owns && (b.attached.length || b.fileNote)}<div class="attached" id={'attached' + sfx}>
			{#each b.attached as a (a.id)}<span class="attached-file"
					>{#if a.file.type.startsWith('image/')}<img src={a.url} alt={a.file.name} />{:else}<span
							class="attached-name">{a.file.name}</span
						>{/if}<button
						type="button"
						aria-label={'Remove ' + a.file.name}
						disabled={b.sendingMessage}
						onclick={() => b.unattach(a.id)}>×</button
					></span
				>{/each}
			{#if b.fileNote}<span class="file-note" role="status">{b.fileNote}</span>{/if}
		</div>{/if}
	{#if !box && threadTarget && !answering}
		<div class="composer-address" style:--address-colour={threadColour(threadTarget)}>
			<span id="compose-address">to: {threadTarget}</span>
			{#if !b.armed}
				<button type="button" aria-label={'Leave ' + threadTarget} onclick={leaveThread}>×</button>
			{/if}
		</div>
	{/if}
	<form
		id={'compose' + sfx}
		style:--address-colour={threadTarget ? threadColour(threadTarget) : undefined}
		class:multi
		onsubmit={(e) => {
			e.preventDefault();
			if (owns) b.send(box ? mine : thread);
		}}
	>
		<!-- the face at the left of the box on every screen (not a desktop's second box): a tap opens the brnrd chat -->
		{#if box !== 'thread'}<Face onclick={() => b.go('inbox')} />{/if}
		<label for={'say' + sfx}
			>{answering ? 'answer' : target && target !== 'inbox' ? 'in ' + target : 'to brnrd'}</label
		>
		<input
			type="file"
			multiple
			hidden
			bind:this={picker}
			onchange={(e) => {
				const input = e.currentTarget;
				if (input.files?.length) b.attach(input.files);
				input.value = '';
			}}
		/><button
			type="button"
			class="attach"
			aria-label="Attach a file"
			title="Attach a picture or a file, up to 10 MB"
			disabled={b.sendingMessage || !owns}
			onclick={() => picker?.click()}>+</button
		>
		<span class="say-wrap"
			><textarea
				id={'say' + sfx}
				aria-describedby={answering
					? 'answer-context' + sfx
					: [replying && 'reply-context' + sfx, !box && threadTarget && 'compose-address']
							.filter(Boolean)
							.join(' ') || undefined}
				rows="1"
				bind:this={ta}
				value={text}
				ontouchstart={swipeStart}
				ontouchend={swipeEnd}
				ontouchcancel={() => (swipe = null)}
				onfocus={() => {
					b.writing = true;
					// an answer starts with the kept-drafts shelf shut, so the ask stays in view above the box
					if (!answering) expanded = true;
				}}
				placeholder={answering
					? 'write your answer…'
					: target && target !== 'inbox'
						? 'write in ' + target + '…'
						: 'write to brnrd…'}
				oninput={(e) => typed(e.currentTarget.value)}
				onpaste={paste}
				onkeydown={(e) => {
					if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
						e.preventDefault();
						if (owns) b.send(box ? mine : thread);
					}
				}}></textarea><button
				type="button"
				class="say-expand"
				aria-label="Open the writing page"
				title="Open the writing page"
				onclick={openPage}>⤢</button
			></span
		>
		{#if count && !expanded}<button
				type="button"
				class="draft-count"
				aria-expanded="false"
				onclick={() => (expanded = true)}>{count} {count === 1 ? 'draft' : 'drafts'}</button
			>{/if}
		{#if text.trim()}<button
				type="button"
				class="keep-draft"
				aria-label="Stash this message"
				title="Keep this message with your drafts and start another; tap it there to come back"
				disabled={b.sendingMessage}
				onclick={stash}>stash</button
			>{/if}
		<span class="send-wrap" bind:this={sendWrap}
			><button
				class="send"
				class:addressed={threadTarget !== null}
				style:--send-colour={threadTarget ? threadColour(threadTarget) : undefined}
				aria-label={threadTarget ? 'send to ' + threadTarget : 'send'}
				disabled={b.sendingMessage}
				aria-haspopup="menu"
				aria-expanded={menu}
				title="send; hold for aside"
				onpointerdown={holdStart}
				onpointerup={holdEnd}
				onpointerleave={holdEnd}
				onpointercancel={holdEnd}
				onclick={(e) => {
					// the click that ends a long press opened the menu; it sends nothing. A tap with the menu open shuts it.
					if (held) e.preventDefault();
					else if (menu) {
						e.preventDefault();
						menu = false;
					}
					held = false;
				}}
				oncontextmenu={(e) => {
					e.preventDefault();
					openMenu(true);
				}}
				onkeydown={(e) => {
					if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
						e.preventDefault();
						openMenu(true);
					}
				}}><span>{threadTarget ?? 'send'}</span></button
			>{#if menu}<span
					class="send-menu"
					role="menu"
					aria-label="send as"
					tabindex="-1"
					onkeydown={menuKey}
					><button type="button" role="menuitem" onclick={() => sendAs(false)}>send</button><button
						type="button"
						role="menuitem"
						title="its own small thread, not through the inbox"
						onclick={() => sendAs(true)}>aside</button
					></span
				>{/if}</span
		>
		{#if b.sendError}<span class="err" role="status">{b.sendError}</span>{:else if b.draftNote}<span
				class="note"
				role="status">{b.draftNote}</span
			>{/if}
	</form>
	{#if page}
		<!-- Esc closes it natively (the dialog's own cancel); a press on the backdrop lands on the dialog itself -->
		<dialog
			class="write-page"
			bind:this={paged}
			aria-label="Writing page"
			onclose={() => {
				page = false;
				b.writing = false;
				// Back lands on the box it came from, the caret where he left it, not on the mark
				void tick().then(() => ta?.focus({ preventScroll: true }));
			}}
			onclick={(e) => {
				if (e.target === e.currentTarget) closePage();
			}}
		>
			<div class="wp-body">
				<div class="wp-top">
					<button type="button" class="wp-back" onclick={closePage}>‹ back</button>
					<span class="wp-where"
						><b>{target && target !== 'inbox' ? target : 'to brnrd'}</b>{answering
							? ' · answer'
							: ''}</span
					>
					<button
						type="button"
						class="wp-send"
						disabled={b.sendingMessage || !owns}
						onclick={pageSend}>send</button
					>
				</div>
				<textarea
					id={'say-page' + sfx}
					class="wp-text"
					aria-label={target && target !== 'inbox' ? 'write in ' + target : 'write to brnrd'}
					bind:this={pageTa}
					value={text}
					placeholder="write…"
					oninput={(e) => typed(e.currentTarget.value)}
					onkeydown={(e) => {
						if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
							e.preventDefault();
							void pageSend();
						}
					}}></textarea>
				<div class="wp-foot">
					<span
						>{text.length.toLocaleString('en')} characters{#if b.sendError}
							· <span class="err" role="status">{b.sendError}</span>{/if}</span
					>
					<button
						type="button"
						class="wp-keep"
						disabled={b.sendingMessage || !text.trim()}
						onclick={pageKeep}>keep</button
					>
				</div>
			</div>
		</dialog>
	{/if}
</div>

<style>
	.send.addressed {
		background: var(--send-colour);
		border-color: var(--send-colour);
		color: #fff;
		min-width: 44px;
		max-width: clamp(72px, 26vw, 144px);
	}
	.send.addressed span {
		display: block;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.composer-address {
		display: none;
	}
	@media (max-width: 799px) {
		.composer-address {
			display: flex;
			align-items: center;
			justify-content: space-between;
			padding-inline: 8px;
			color: var(--address-colour);
			border-inline-start: 3px solid var(--address-colour);
			background: color-mix(in srgb, var(--address-colour) 7%, white);
			font-weight: 700;
		}
		.composer-address span {
			overflow: hidden;
			text-overflow: ellipsis;
			white-space: nowrap;
		}
		.composer-address button {
			min-width: 44px;
			min-height: 44px;
		}
		.composer-address + form {
			border-inline-start: 3px solid var(--address-colour);
		}
	}
	.answer-context {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
		padding: 4px 8px;
	}
	.answer-context span {
		min-width: 0;
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		overflow: hidden;
		overflow-wrap: anywhere;
	}
	/* one line, the first words of the message answered; the box keeps its height for the text */
	.reply-context {
		display: flex;
		align-items: center;
		gap: 6px;
		min-width: 0;
		padding: 0 0 0 8px;
		margin: 2px 8px 0;
		border-inline-start: 2px solid #bbb;
		color: #60584d;
		font-size: 12px;
	}
	.reply-context span {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.reply-context button {
		flex: none;
		min-width: 32px;
		min-height: 28px;
		border: 0;
		background: transparent;
		color: inherit;
		font-size: 16px;
	}
	.answer-context button {
		padding: 4px 8px;
		border: 1px solid currentColor;
	}
	.attached {
		display: flex;
		gap: 8px;
		padding: 6px 8px 0;
		overflow-x: auto;
	}
	.attached-file {
		position: relative;
		flex: none;
		display: flex;
		align-items: center;
		height: 56px;
		max-width: 160px;
		border: 1px solid #c9c1b5;
		border-radius: 8px;
		overflow: hidden;
		background: #f6f2ec;
	}
	.attached-file img {
		width: 56px;
		height: 56px;
		object-fit: cover;
	}
	.attached-name {
		padding: 0 28px 0 8px;
		font-size: 12px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.attached-file button {
		position: absolute;
		top: 2px;
		right: 2px;
		width: 24px;
		height: 24px;
		border-radius: 12px;
		border: 0;
		background: rgb(37 33 29 / 0.75);
		color: #fff;
		font-size: 15px;
		line-height: 1;
	}
	.file-note {
		align-self: center;
		color: #a3271c;
		font-size: 13px;
	}
	.attach {
		flex: none;
		min-width: 32px;
		min-height: 32px;
		font-size: 20px;
		line-height: 1;
	}
</style>
