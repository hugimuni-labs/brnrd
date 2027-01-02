<script lang="ts">
	import type { DeskReference } from '../drafts.ts';
	import { isChatQueued } from '../outbox.ts';
	import { slashChoices } from '../slash.ts';
	import { threadColour } from '../text.ts';
	import { board } from './board.svelte.ts';
	import Mark from '../../Mark.svelte';
	import CallCard from './CallCard.svelte';
	import DraftComments from './DraftComments.svelte';
	import Face from './Face.svelte';
	import { tick, untrack } from 'svelte';
	let {
		thread,
		onPull,
		chatOutbox = false,
		desk = false,
		onInspect
	}: {
		thread?: string;
		onPull?: () => void;
		chatOutbox?: boolean;
		desk?: boolean;
		onInspect?: (ref: DeskReference) => void;
	} = $props();
	const b = board();
	const backFromChat = $derived(chatOutbox && thread === 'inbox');
	const shelf = $derived(chatOutbox ? b.outbox.filter((q) => !isChatQueued(q)) : b.outbox);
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
	const text = $derived(b.draft);
	const answering = $derived(b.answering);
	// Only an explicit target routes the draft away from the conversation.
	const target = $derived(b.draftThread ?? 'inbox');
	let changing = $state(false);
	const unavailable = $derived(
		desk && target !== 'inbox' && !b.model?.threads.some((t) => t.id === target)
	);
	const recipient = $derived(target === 'inbox' ? 'brnrd' : target);
	const threadTarget = $derived(target !== 'inbox' ? target : null);
	const callLine = (wish: string | null) =>
		wish ? b.lists.asks.find(({ call }) => call.wish === wish)?.call.line : undefined;
	// What the dot is on, in words for a screen reader and the x's title only: never a row on the screen.
	const about = $derived(
		b.reference
			? b.reference.label
			: b.replying
				? b.replying.line
				: answering
					? callLine(answering) || 'the ask'
					: b.armed
						? callLine(b.armed) || 'the delivery'
						: desk
							? null
							: threadTarget
	);
	const aboutColour = $derived(threadColour(target));
	// A dot that stands on something in the chat (a message, an ask, a delivery), not on a thread's title: its line
	// runs down the chat's gutter into the box's left edge, and on a phone the box takes the full width for it.
	const pointed = $derived(!!(b.replying || answering || b.armed));
	let slashOpen = $state(false);
	let slashIndex = $state(-1);
	const suggestions = $derived(
		slashOpen && !answering
			? slashChoices(text, {
					commands: b.model?.bodies?.commands ?? [],
					choices: b.bodyChoices.map((item) => item.choice)
				})
			: []
	);
	const typed = (value: string) => {
		slashIndex = -1;
		slashOpen = true;
		b.force = false;
		b.typeDraft(value);
		if (b.draft.includes('&') && !b.beads) void b.wantBeads();
	};
	const complete = (choice: string) => {
		const more = !choice.includes(' ');
		typed(choice + (more ? ' ' : ''));
		slashOpen = more;
		void tick().then(() => {
			const box = page ? pageTa : ta;
			box?.focus();
			box?.setSelectionRange(box.value.length, box.value.length);
		});
	};
	const slashKey = (e: KeyboardEvent) => {
		if (!suggestions.length || (e.key === 'Enter' && (e.ctrlKey || e.metaKey))) return false;
		if (e.key === 'Escape') slashOpen = false;
		else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
			const count = suggestions.length;
			slashIndex =
				e.key === 'ArrowDown'
					? (slashIndex + 1) % count
					: slashIndex <= 0
						? count - 1
						: slashIndex - 1;
			void tick().then(() =>
				(page ? paged : area)
					?.querySelector('[data-slash-active]')
					?.scrollIntoView({ block: 'nearest' })
			);
		} else if ((e.key === 'Tab' && !e.shiftKey) || (e.key === 'Enter' && slashIndex >= 0)) {
			complete(suggestions[slashIndex] ?? suggestions[0]);
		} else return false;
		e.preventDefault();
		e.stopPropagation();
		return true;
	};
	let expanded = $state(false);
	// The shelf holds the stashed messages only. The one in the box is saved too, after a pause, but listing it there
	// put a row under his finger and its drop emptied the box (his phone, 2026-11-30 12:17Z).
	const stashed = $derived(
		b.draftItems
			.filter((d) => d.id !== b.draftId && !b.outbox.some((q) => q.id === d.id))
			.sort((a, c) => a.at.localeCompare(c.at))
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
		if (answering || b.enqueuing) return;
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
		void b.send(undefined, { aside, chatBubble: chatOutbox });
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
		if (!s || !p || b.enqueuing) return;
		const up = s.y - p.clientY,
			side = Math.abs(p.clientX - s.x);
		if (up >= 60 && side < up / 2 && e.timeStamp - s.t < 700) {
			if (text.trim()) {
				if (!b.firstAskDraft) stash();
			} else onPull?.();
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
		// On a phone the board ends where the keyboard begins: the box takes only the room left above it (his
		// 2026-12-14 01:27Z: a fixed reserve left him one line), so the buttons under it stay in reach.
		const brd = b.phone ? area?.closest('.brd') : null;
		const over =
			brd && area ? area.getBoundingClientRect().bottom - brd.getBoundingClientRect().bottom : 0;
		if (over > 0) ta.style.height = Math.max(46, ta.offsetHeight - over) + 'px';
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
	// The keyboard opening or closing changes the room the box has.
	$effect(() => {
		const vv = window.visualViewport;
		if (!b.phone || !vv) return;
		const refit = () => requestAnimationFrame(fit);
		vv.addEventListener('resize', refit);
		return () => vv.removeEventListener('resize', refit);
	});
	$effect(() => {
		// the row moved: the box has a new width, so its height is measured again
		void multi;
		void pointed;
		void tick().then(fit);
	});
	$effect(() => {
		if (desk && ta) {
			// A pane opening or a draft action appearing also changes the available width.
			let width = 0;
			let frame = 0;
			const observer = new ResizeObserver(([entry]) => {
				if (entry.contentRect.width === width) return;
				width = entry.contentRect.width;
				cancelAnimationFrame(frame);
				if (width) frame = requestAnimationFrame(fit);
			});
			observer.observe(ta);
			return () => {
				cancelAnimationFrame(frame);
				observer.disconnect();
			};
		}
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
		// kept counts as gone: the box mirrors it until the server answers
		if ((await b.send(undefined, { chatBubble: chatOutbox })) || !b.draft.trim()) closePage();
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
		ta.focus();
		ta.setSelectionRange(ta.value.length, ta.value.length);
	});
</script>

{#snippet slashMenu(id: string)}
	{#if suggestions.length}
		<div class="slash-menu" {id} aria-label="Command suggestions" role="listbox">
			{#each suggestions as choice, i (choice)}
				<button
					type="button"
					id={id + '-' + i}
					role="option"
					aria-selected={slashIndex === i}
					data-slash-active={slashIndex === i ? '' : undefined}
					onpointerdown={(e) => e.preventDefault()}
					onclick={() => complete(choice)}>{choice}</button
				>
			{/each}
		</div>
	{/if}
{/snippet}

<div
	class="write-area"
	class:desk-write={desk}
	bind:this={area}
	onpointerdowncapture={press}
	onfocusout={(e) => {
		if (!pressing && !e.currentTarget.contains(e.relatedTarget as Node)) {
			b.writing = false;
			void b.saveDraft();
		}
	}}
>
	{#if !page}{@render slashMenu('say-slash')}{/if}
	{#if freshCard && !thread && !desk}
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
				onOpen={() => b.showAsk(freshCard.call, freshCard.thread)}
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
								<span
									>{desk
										? 'To ' + (row.thread === 'inbox' ? 'brnrd' : row.thread) + ' · '
										: ''}{row.body.replace(/\s+/g, ' ')}</span
								>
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
								disabled={b.enqueuing}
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
								disabled={b.enqueuing}
								onclick={dropLive}>drop</button
							>
						</div>{/if}
				</div>
			{/if}
			{#if chosen?.comments?.length}<DraftComments comments={chosen.comments} />{/if}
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
	{#if b.attached.length || b.fileNote}<div class="attached" id="attached">
			{#each b.attached as a (a.id)}<span class="attached-file"
					>{#if a.file.type.startsWith('image/')}<img src={a.url} alt={a.file.name} />{:else}<span
							class="attached-name">{a.file.name}</span
						>{/if}<button
						type="button"
						aria-label={'Remove ' + a.file.name}
						disabled={b.enqueuing}
						onclick={() => b.unattach(a.id)}>×</button
					></span
				>{/each}
			{#if b.fileNote}<span class="file-note" role="status">{b.fileNote}</span>{/if}
		</div>{/if}
	{#if shelf.length}<section class="outbox" aria-label="Messages waiting to send">
			{#each shelf as q (q.id)}
				<div class="outbox-message" role="status" data-outbox={q.id}>
					<small
						>{desk ? 'To ' + (q.extra.thread ?? 'brnrd') + ' · ' : ''}pressed {new Date(
							q.at
						).toLocaleTimeString()}</small
					>
					<p>{q.held || 'not sent yet, kept on this device'}: {q.body}</p>
					{#if q.blocksQueue && b.outbox.some((entry) => !entry.held && entry.at >= q.at)}
						<p>the others wait for this one</p>
					{/if}
					{#if q.held}
						<button
							type="button"
							disabled={b.activeSend === q.id}
							onclick={() => b.retryQueued(q.id)}>Retry</button
						>
					{/if}
					<button type="button" disabled={b.activeSend === q.id} onclick={() => b.dropQueued(q.id)}
						>drop</button
					>
				</div>
			{/each}
		</section>{/if}
	{#if desk}
		<div class="recipient">
			<div>
				<strong>To {recipient}</strong>
				<button type="button" aria-expanded={changing} onclick={() => (changing = !changing)}
					>Change</button
				>
			</div>
			{#if changing}
				<select
					aria-label="Choose recipient"
					value={target}
					onchange={(e) => {
						if (b.writeTo(e.currentTarget.value)) changing = false;
						else e.currentTarget.value = target;
					}}
				>
					{#if unavailable}<option value={target} disabled>{target} unavailable</option>{/if}
					<option value="inbox">brnrd · Main Chat</option>
					{#each b.model?.threads ?? [] as destination (destination.id)}
						{#if destination.id !== 'inbox'}<option value={destination.id}
								>{destination.title ?? destination.id} · {destination.id}</option
							>{/if}
					{/each}
				</select>
			{/if}
			{#if unavailable}<div role="alert">
					Thread unavailable.<button type="button" onclick={() => b.moveToMain()}
						>Move draft to main Chat</button
					>
				</div>{/if}
			{#if about}
				<div class="context">
					{#if b.reference}
						<button
							type="button"
							onclick={() => {
								if (b.reference) onInspect?.(b.reference);
							}}>About {about}</button
						>
					{:else}<span
							>{b.answering ? 'Answer' : b.armed ? 'Request changes' : 'Reply'} {about}</span
						>{/if}
					<button
						type="button"
						aria-label="Remove reference"
						disabled={b.enqueuing}
						onclick={() => b.dropAbout()}>×</button
					>
				</div>
			{/if}
			{#if b.proposed}
				<p>
					Use this draft for {b.proposed.about?.label ??
						b.proposed.replying?.line ??
						b.proposed.answering ??
						b.proposed.armed}?
				</p>
				<div>
					<button type="button" onclick={() => b.attachProposed()}
						>{b.proposed.about ? 'Attach reference' : 'Use this draft'}</button
					>
					<button type="button" onclick={() => (b.proposed = undefined)}>Keep unchanged</button>
				</div>
			{/if}
		</div>
	{/if}
	<form
		id="compose"
		class:multi={multi || pointed}
		class:about={!!about && !desk}
		class:pointed
		style:--h={about ? aboutColour : undefined}
		data-about={about ? target : undefined}
		onsubmit={(e) => {
			e.preventDefault();
			b.send(undefined, { chatBubble: chatOutbox });
		}}
	>
		{#if about}<span id="about-what" hidden>About: {about}</span>{/if}
		<!-- Only the conversation sheet returns to the screen beneath it. -->
		{#if !desk}<Face
				back={backFromChat}
				onclick={() => (backFromChat ? b.home() : b.go('inbox'))}
			/>
			<span class="to-row">
				<label for="say">to brnrd</label>
			</span>{/if}
		{#if !b.demo}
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
				disabled={b.enqueuing}
				onclick={() => picker?.click()}>+</button
			>
		{/if}
		<span class="say-wrap"
			><!-- what the box answers, on its top edge (a legend, never a row of its own); the line from the chat meets
			     the box's left edge at the stub -->{#if about && !desk}{#if pointed}<span
						class="about-stub"
						aria-hidden="true"
					></span>{/if}<span class="about-tag"
					><b aria-hidden="true">{pointed ? '↩︎' : 'about'}</b><span
						class="about-words"
						aria-hidden="true">{about}</span
					><button
						type="button"
						class="about-x"
						aria-label="Drop what this is about"
						title={'About: ' + about + ' (Esc drops it)'}
						onclick={() => {
							b.dropAbout();
							ta?.focus();
						}}>×</button
					></span
				>{/if}<textarea
				id="say"
				aria-label={desk ? 'Write to ' + recipient : undefined}
				aria-autocomplete="list"
				aria-controls={!page && suggestions.length ? 'say-slash' : undefined}
				aria-activedescendant={suggestions[slashIndex] && slashIndex >= 0 && !page
					? 'say-slash-' + slashIndex
					: undefined}
				aria-describedby={about ? 'about-what' : undefined}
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
				placeholder={desk
					? 'Write a message'
					: threadTarget
						? `write to ${threadTarget}…`
						: 'write to brnrd…'}
				oninput={(e) => typed(e.currentTarget.value)}
				onpaste={paste}
				onkeydown={(e) => {
					if (e.isComposing || e.keyCode === 229 || slashKey(e)) return;
					if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
						e.preventDefault();
						b.send(undefined, { chatBubble: chatOutbox });
					} else if (e.key === 'Escape' && b.about) {
						// Esc drops the dot first; the desk's Esc (close the thread) waits for the next press
						e.preventDefault();
						e.stopPropagation();
						b.dropAbout();
					}
				}}></textarea><button
				type="button"
				class="say-expand"
				aria-label="Open the writing page"
				title="Open the writing page"
				onclick={openPage}
				>{#if desk}<svg
						aria-hidden="true"
						width="18"
						height="18"
						viewBox="0 0 20 20"
						fill="none"
						stroke="currentColor"
						stroke-width="1.7"><path d="M11 3h6v6M17 3l-6 6M9 17H3v-6m0 6 6-6" /></svg
					>{:else}⤢{/if}</button
			></span
		>
		{#if count && !expanded}<button
				type="button"
				class="draft-count"
				aria-expanded="false"
				onclick={() => (expanded = true)}>{count} {count === 1 ? 'draft' : 'drafts'}</button
			>{/if}
		{#if text.trim() && !b.firstAskDraft}<button
				type="button"
				class="keep-draft"
				aria-label="Stash this message"
				title="Keep this message with your drafts and start another; tap it there to come back"
				disabled={b.enqueuing}
				onclick={stash}>stash</button
			>{/if}
		<span class="send-wrap" bind:this={sendWrap}
			><button
				class="send"
				aria-label="send"
				disabled={b.enqueuing || !!b.proposed || unavailable}
				aria-haspopup={b.demo ? undefined : 'menu'}
				aria-expanded={menu}
				title={b.demo ? 'send' : 'send; hold for aside'}
				onpointerdown={b.demo ? undefined : holdStart}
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
					if (b.demo) return;
					e.preventDefault();
					openMenu(true);
				}}
				onkeydown={(e) => {
					if (!b.demo && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
						e.preventDefault();
						openMenu(true);
					}
				}}><span>send</span></button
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
						><b>to {desk ? recipient : 'brnrd'}</b>{about ? ' · about ' + about : ''}</span
					>
					<button type="button" class="wp-send" disabled={b.enqueuing} onclick={pageSend}
						>send</button
					>
				</div>
				<textarea
					id="say-page"
					aria-autocomplete="list"
					aria-controls={suggestions.length ? 'say-page-slash' : undefined}
					aria-activedescendant={suggestions[slashIndex] && slashIndex >= 0
						? 'say-page-slash-' + slashIndex
						: undefined}
					class="wp-text"
					aria-label="write to brnrd"
					bind:this={pageTa}
					value={text}
					placeholder="write…"
					oninput={(e) => typed(e.currentTarget.value)}
					onkeydown={(e) => {
						if (e.isComposing || e.keyCode === 229 || slashKey(e)) return;
						if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
							e.preventDefault();
							void pageSend();
						}
					}}></textarea>
				{@render slashMenu('say-page-slash')}
				<div class="wp-foot">
					<span
						>{text.length.toLocaleString('en')} characters{#if b.sendError}
							· <span class="err" role="status">{b.sendError}</span>{/if}</span
					>
					<button
						type="button"
						class="wp-keep"
						disabled={b.enqueuing || b.firstAskDraft || !text.trim()}
						onclick={pageKeep}>keep</button
					>
				</div>
			</div>
		</dialog>
	{/if}
</div>

<style>
	.desk-write {
		flex: none;
		min-width: 0;
		background: #fffaf0;
		border-top: 1px solid #c1b6a5;
		padding: 8px 14px max(8px, env(safe-area-inset-bottom));
	}
	.recipient {
		font-size: 15px;
		color: #a43516;
		overflow-wrap: anywhere;
	}
	.recipient div {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
	}
	.recipient button,
	.desk-write #compose button {
		background: none;
		color: inherit;
		border: 0;
		font: inherit;
		font-weight: 650;
		min-height: 40px;
		padding: 0 3px;
		cursor: pointer;
	}
	.recipient select {
		max-width: 100%;
		font-size: 16px;
		padding: 6px;
	}
	.recipient .context {
		background: #f4dfca;
		font-size: 13px;
		padding-inline: 8px;
		width: fit-content;
		max-width: 100%;
		border-radius: 4px;
		margin: 4px 0;
	}
	.context button:first-child,
	.context span {
		overflow: hidden;
		white-space: nowrap;
		text-overflow: ellipsis;
	}
	.desk-write #compose {
		padding: 4px 0;
		gap: 6px;
		border: none;
		background: none;
		flex-wrap: wrap;
		align-items: center;
		color: #a43516;
	}
	.desk-write #compose .say-wrap {
		min-width: 110px;
		order: 0;
		flex: 1;
	}
	@media (max-width: 799px) {
		.desk-write #compose.multi .say-wrap {
			flex-basis: 100%;
			order: -1;
		}
		.desk-write #compose.multi button.attach {
			margin-right: auto;
		}
	}
	.desk-write #compose textarea {
		border: 0;
		background: transparent;
		color: #27251f;
		font-size: 16px;
		padding: 8px;
		min-width: 0;
		flex: 1;
	}
	.desk-write #compose .send {
		color: #a33411;
	}
	.desk-write #compose textarea:focus {
		outline: 1px solid #a33411;
		outline-offset: 1px;
	}
	.desk-write #compose button:disabled {
		opacity: 0.55;
	}
	.desk-write #compose .say-expand {
		position: static;
		flex: 0 0 44px;
		min-height: 44px;
		align-self: flex-end;
		display: grid;
		place-items: center;
	}
	.desk-write #compose .say-expand svg {
		pointer-events: none;
	}
	.desk-write #compose .say-expand::after {
		content: none;
	}
	.desk-write #compose .attach {
		margin: 0;
		min-width: 24px;
	}
	.desk-write #compose .err,
	.desk-write #compose .note {
		flex-basis: 100%;
	}

	.slash-menu {
		max-height: 10rem;
		overflow: auto;
		display: grid;
	}
	.slash-menu button {
		text-align: left;
		padding: 0.4rem 0.65rem;
		overflow-wrap: anywhere;
	}
	.slash-menu button:hover,
	.slash-menu button:focus-visible,
	.slash-menu button[data-slash-active] {
		background: Highlight;
		color: HighlightText;
	}

	.outbox {
		max-height: 25dvh;
		overflow-y: auto;
		flex-shrink: 0;
		border-top: 1px solid #c9c1b5;
		padding: 8px;
	}
	.outbox-message {
		padding: 8px 0;
		overflow-wrap: anywhere;
	}
	.outbox-message p {
		margin: 4px 0;
		white-space: pre-wrap;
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
