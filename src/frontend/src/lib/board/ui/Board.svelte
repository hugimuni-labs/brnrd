<script lang="ts">
	import Desk from './Desk.svelte';
	import AttachmentReader from './AttachmentReader.svelte';
	import { iosApp } from '$lib/iosApp';
	import type { Letter } from '../types.ts';
	import { timelineWishes, withWishAncestors } from '../timeline.ts';
	import { allCalls, callsForThread } from '../calls.ts';
	import ThreadTimeline from './ThreadTimeline.svelte';
	import { threadColour } from '../text.ts';
	import HomeAccess from '../../HomeAccess.svelte';
	import { personLabel } from '../sides.ts';
	import RenderScope from './RenderScope.svelte';
	import { deskKey } from './deskKeys.ts';
	import { rememberLoomLine } from '../cache.ts';
	import { nextPop } from '../asksSeen.ts';
	// The board (design §C): every thread as a column, the overview on the left, a thread on the right, the composer
	// below. Data is the loom's parts (design §D1), live over SSE; the order moves at most once per 10 s and holds while
	// the pointer is on a thread column (order.ts arrange).
	import { onMount, tick as flushed, untrack } from 'svelte';
	import { resolve } from '$app/paths';
	import { beforeNavigate, goto, pushState, replaceState } from '$app/navigation';
	import { page, updated } from '$app/state';
	import { version } from '$app/environment';
	import { site } from '$lib/site';
	import './board.css';
	import LocalChat from './LocalChat.svelte';
	import { arrange, bst, byThread, SETTLED, sortThreads, wanted } from '../order.ts';
	import {
		fuelEntryTitle,
		headerFuel,
		offerAge,
		leadName,
		machinesTitle,
		roomLine,
		residentClosed,
		residentText,
		seatHover,
		seatParts
	} from '../parts.ts';
	import { barGauge, fuelAge, keyFuelWords, sortGauge } from '../../loomSnapshot.ts';
	import FuelMarks from '../../FuelMarks.svelte';
	import { INBOX } from '../sides.ts';
	import Column from './Column.svelte';
	import BodyMenu from './BodyMenu.svelte';
	import ConversationSheet from './ConversationSheet.svelte';
	import Face from './Face.svelte';
	import Topics from './Topics.svelte';
	import WorkViews from './WorkViews.svelte';
	let workViews: WorkViews | undefined = $state();
	let workView = $state<'goals' | 'needs' | 'ready' | null>(null);
	import Stack from './Stack.svelte';
	import Composer from './Composer.svelte';
	import Overview from './Overview.svelte';
	import Activity from './Activity.svelte';
	import { Board, provide } from './board.svelte.ts';
	import type { Held } from '../cache.ts';
	// `held`: the last page's parts from the browser's cache (cache.ts), so the board paints before the network answers
	let {
		get,
		held = null,
		view = 'board',
		demo = false,
		demoArtifacts,
		onRefused
	}: {
		get?: (path: string) => Promise<unknown>;
		held?: Held | null;
		view?: 'board' | 'topics';
		demo?: boolean;
		demoArtifacts?: Record<string, { title: string; text: string }>;
		onRefused?: () => void;
	} = $props();
	const b = provide(untrack(() => new Board(get, held, onRefused, demo)));
	// Old snapshots remain readable. The capability arrives with the complete project index.
	const useDesk = $derived(
		view === 'board' &&
			!demo &&
			!!b.model?.desk_projects &&
			page.url.searchParams.get('board') !== 'classic'
	);
	$effect.pre(() => {
		b.deskMode = useDesk;
	});
	let demoDialog: HTMLDialogElement | undefined = $state();
	const demoArtifact = $derived(b.demoResult ? demoArtifacts?.[b.demoResult] : undefined);
	$effect(() => {
		if (demoArtifact && demoDialog && !demoDialog.open) demoDialog.showModal();
	});
	// Three columns from 1200 px (slice 5). Read once here, kept by a listener below.
	const WIDE = '(min-width: 1200px)';
	b.wide = typeof matchMedia === 'function' && matchMedia(WIDE).matches;
	// A phone shows one screen at a time; from 800 px the places, the chat and the picked thread stand side by side
	// (desk-flow, layout A). Read here too, so a phone's first paint is a phone's.
	const PHONE = '(max-width: 799px)';
	let narrow = $state(typeof matchMedia === 'function' && matchMedia(PHONE).matches);
	b.phone = untrack(() => narrow);
	let boardElement: HTMLDivElement;
	// iOS keeps the layout viewport tall while its keyboard shrinks and pans the visual viewport.
	// Bound the whole board, including its fixed sheets, to the visible part, not just the writing dialog.
	$effect(() => {
		if ((!narrow && !app) || !boardElement) return;
		const el = boardElement;
		const root = document.documentElement;
		const vv = window.visualViewport;
		if (narrow) root.classList.add('phone-board');
		let dismissed = false;
		let focusFrame = 0;
		const isEditor = (target: EventTarget | null) =>
			target instanceof HTMLElement &&
			(target.isContentEditable ||
				target.matches(
					'textarea, input:not([type]), input:is([type=text], [type=search], [type=email], [type=url], [type=tel], [type=password], [type=number])'
				));
		const follow = () => {
			const zoomed = !!vv && vv.scale !== 1;
			// Leave pinch zoom alone while the keyboard obscures the layout viewport. Once it
			// is gone, discard the old keyboard height even when the page is still zoomed.
			if (zoomed && !dismissed && vv.height * vv.scale < innerHeight - 2) return;
			const height = dismissed || zoomed ? innerHeight : (vv?.height ?? innerHeight);
			const top = dismissed || zoomed ? 0 : (vv?.offsetTop ?? 0);
			root.style.setProperty('--phone-height', height + 'px');
			el.style.setProperty('--visible-height', height + 'px');
			el.style.setProperty('--visible-top', top + 'px');
			if (window.scrollX || window.scrollY) window.scrollTo(0, 0);
			// The keyboard already covers the home indicator's safe area.
			if (innerHeight - height > 100) el.style.setProperty('--keyboard-safe-bottom', '0px');
			else el.style.removeProperty('--keyboard-safe-bottom');
		};
		const focusIn = (event: FocusEvent) => {
			if (!isEditor(event.target)) return;
			dismissed = false;
			follow();
		};
		const focusOut = (event: FocusEvent) => {
			if (!isEditor(event.target)) return;
			cancelAnimationFrame(focusFrame);
			focusFrame = requestAnimationFrame(() => {
				// Focus can move between editors without closing the keyboard.
				if (isEditor(document.activeElement)) return;
				dismissed = true;
				follow();
			});
		};
		// iOS can hand a boundary swipe to its outer web-view scroll even with overflow locked.
		// Consume only that hand-off; actual message/editor scrolling and pinch zoom keep working.
		let touchY = 0;
		let touchX = 0;
		const start = (event: TouchEvent) => {
			if (event.touches.length !== 1) return;
			touchY = event.touches[0].clientY;
			touchX = event.touches[0].clientX;
		};
		const move = (event: TouchEvent) => {
			if (event.touches.length !== 1) return;
			const y = event.touches[0].clientY;
			const x = event.touches[0].clientX;
			const sideways = Math.abs(x - touchX);
			touchX = x;
			const delta = touchY - y;
			touchY = y;
			if (!delta || sideways > Math.abs(delta)) return;
			for (const node of event.composedPath()) {
				if (!(node instanceof HTMLElement) || node === document.body || node === root) continue;
				if (!/(auto|scroll)/.test(getComputedStyle(node).overflowY)) continue;
				const end = node.scrollHeight - node.clientHeight;
				if (end > 0 && (delta > 0 ? node.scrollTop < end - 1 : node.scrollTop > 0)) return;
			}
			if (event.cancelable) event.preventDefault();
		};
		if (narrow) {
			root.addEventListener('touchstart', start, { passive: true });
			root.addEventListener('touchmove', move, { passive: false });
		}
		window.addEventListener('scroll', follow);
		root.addEventListener('focusin', focusIn);
		root.addEventListener('focusout', focusOut);
		follow();
		vv?.addEventListener('resize', follow);
		vv?.addEventListener('scroll', follow);
		window.addEventListener('resize', follow);
		return () => {
			root.removeEventListener('touchstart', start);
			root.removeEventListener('touchmove', move);
			window.removeEventListener('scroll', follow);
			root.removeEventListener('focusin', focusIn);
			root.removeEventListener('focusout', focusOut);
			cancelAnimationFrame(focusFrame);
			root.classList.remove('phone-board');
			root.style.removeProperty('--phone-height');
			vv?.removeEventListener('resize', follow);
			vv?.removeEventListener('scroll', follow);
			window.removeEventListener('resize', follow);
			for (const name of ['--visible-height', '--visible-top', '--keyboard-safe-bottom'])
				el.style.removeProperty(name);
		};
	});
	// A new ask bulges the asks position. The first whole model only seeds the set, so a cold load does not pop every ask.
	let seenAsks: Set<string> | null = null;
	$effect(() => {
		const asks = b.lists.asks.map((c) => ({ wish: c.call.wish, at: c.call.at }));
		if (!b.model || b.model.partial) return;
		untrack(() => {
			const { pop, seen } = nextPop(seenAsks, asks);
			seenAsks = seen;
			if (pop) b.fresh = pop;
			else if (b.fresh && !asks.some((a) => a.wish === b.fresh)) b.fresh = null;
		});
	});
	const by = $derived(byThread(b.letters));
	const sorted = $derived(sortThreads(b.model?.threads || [], by));
	const byId = $derived(new Map(sorted.map((t) => [t.id, t])));
	let conversationLetters = $state.raw<Letter[]>();
	const conversationIds = $derived(
		new Set((conversationLetters ?? by.get(INBOX))?.map((letter) => letter.id))
	);
	const inbox = $derived(b.model?.threads.find((t) => t.id === INBOX) || { id: INBOX });
	const inspectorGoal = $derived(b.model?.goals?.find((goal) => goal.id === b.inspected?.goal));
	const historyWishes = $derived.by(() => {
		const wishes = b.model?.wishes ?? [];
		const own = wishes.filter((wish) =>
			inspectorGoal
				? wish.goal === inspectorGoal.id
				: wish.says?.some((say) => conversationIds.has(say.id))
		);
		return withWishAncestors(timelineWishes(own, wishes), wishes);
	});
	const historyCalls = $derived(
		callsForThread(inbox, historyWishes, allCalls(b.model?.threads ?? [])).filter((call) =>
			historyWishes.some((wish) => wish.wish === call.wish || wish.wish === call.parent)
		)
	);
	const settled = $derived(sorted.filter((t) => bst(t) === 'settled'));

	let order = $state<string[]>([]);
	let last = 0,
		timer: ReturnType<typeof setTimeout> | null = null,
		first = true;
	const want = $derived(wanted(sorted, b.settledOpen, b.filters));
	function place() {
		const r = arrange(want, order, {
			first,
			held: !!b.hovered,
			now: Date.now(),
			last,
			partial: !!b.model?.partial
		});
		// A cold paint's order is not the board's yet: the first whole model still places without waiting.
		if (!b.model?.partial) first = false;
		last = r.last;
		if (r.ids.join() !== order.join()) order = r.ids;
		if (r.wait != null && !timer) timer = setTimeout(() => ((timer = null), place()), r.wait);
	}
	$effect(() => {
		void want;
		void b.hovered;
		if (b.model) untrack(place);
	});

	let tick = $state(0);
	// The face tick also moves the reset wedges. Reading `tick` is what subscribes.
	const fuelNow = $derived.by(() => {
		void tick;
		return Date.now();
	});
	// The thread column on a desktop (desk-flow): the thread of what he picked, else none. From 1200 px it stands
	// beside the chat; under 1200 it takes the chat's place until he closes it.
	const shown = $derived(isThread(b.opened) ? b.opened : null);
	$effect(() => {
		b.third = !narrow ? shown : null;
	});
	// The selected thread keeps its mark until another navigation opens a different thread.
	$effect(() => {
		if (b.selectedThread && b.opened !== b.selectedThread)
			untrack(() => {
				b.selected = null;
				b.selectedThread = null;
			});
	});
	const chatShown = $derived(!narrow && (b.wide || !shown || !!b.selectedThread));
	const cloud = $derived($site?.deployment === 'cloud');
	// Inside the iPhone app (apps/ios BoardWeb.swift) the account page opens in a Safari sheet, which cannot reach the
	// app. There the top row's account opens the app's own settings (quiet hours, the account page, sign-out).
	const app = iosApp();
	const loomLine = $derived(
		`loom ${b.heard.slice(11, 19)}Z · ${b.letters.length} letters · as ${
			personLabel('person:' + (b.model?.person || ''), b.model?.person_names) || '?'
		}`
	);
	// the account page shows the last loom line it can read (LOOM_LINE in cache.ts)
	$effect(() => {
		if (!demo && b.heard) rememberLoomLine(loomLine);
	});
	// A board that is not live shows the last state it holds, and says how old that is (the ios-app split): the
	// time of the last sync, or of the index the cache held. The raw error stays in the title.
	let online = $state(typeof navigator === 'undefined' || navigator.onLine);
	const liveWords = $derived(
		(b.error || b.live === 'offline') && b.model && b.heard
			? `${online ? 'not live' : 'offline'} · as of ${b.heard.slice(11, 16)}Z`
			: b.error || b.live
	);
	const closeThread = () => {
		if (b.inspected) b.callTrace = null;
		b.inspected = null;
		b.opened = null;
		b.selected = null;
		b.selectedThread = null;
	};
	// An opened goal on a phone is a history step (his 2026-12-14 01:31Z): the edge swipe and a back button close it,
	// and its x goes back, so no entry is left behind. A reload keeps the goal open; one back closes it.
	$effect(() => {
		const goal = narrow ? b.inspected?.goal : undefined;
		untrack(() => {
			if (goal && page.state.goal !== goal) pushState('', { ...page.state, goal });
		});
	});
	$effect(() => {
		const goal = page.state.goal;
		untrack(() => {
			if (!narrow || goal === b.inspected?.goal) return;
			if (goal) {
				b.opened = null;
				b.inspected = { goal };
				b.selected = 'goal:' + goal;
			} else if (b.inspected?.goal) {
				b.callTrace = null;
				b.inspected = null;
				b.selected = null;
			}
		});
	});
	const closeInspector = () => (narrow && page.state.goal ? history.back() : closeThread());
	// The main conversation's lens (board-lens PR 3, shape B): from 1200 px its history with provenance stands where a
	// thread would, between the list and the chat. The face in the chat's head opens it and closes it, Esc closes it,
	// and a thread opened takes its place.
	let lens = $state(false);
	const lensShown = $derived(!!b.inspected || (lens && !narrow && b.wide && !shown));
	$effect(() => {
		if (shown || b.inspected) untrack(() => (lens = false));
	});
	// The lens opens at its newest letter, as the chat does: his conversation runs to thousands of letters.
	let lensPane = $state<HTMLElement | null>(null);
	$effect(() => {
		const pane = lensPane;
		if (!pane) return;
		void flushed().then(() => (pane.scrollTop = pane.scrollHeight));
	});
	const face = () => {
		if (b.wide || b.inspected) {
			const was = lensShown;
			if (shown || b.inspected) closeThread();
			lens = !was;
		}
		void b.go(INBOX);
	};
	// One write box on a desktop's board (board-lens, his rule 1): under the chat while the chat stands, else under the
	// thread that took the chat's place (under 1200 px), where that thread's dot is lit.
	const desk = $derived(!narrow && view === 'board' && !workView);
	const resident = $derived(residentText(b.model?.presence, b.model?.fuel));
	const conversationOpen = $derived(!!page.state.conversation && view === 'board');
	const openConversation = () => {
		if (!page.state.conversation) pushState('', { ...page.state, conversation: true });
	};
	const closed = $derived(residentClosed(b.model?.presence, b.model?.fuel));
	// who is in the seat, after the name in the conversation bar (his 12400)
	const seat = $derived.by(() => {
		const current = seatParts(b.model?.presence);
		if (current.state && current.state !== 'resting') return current;
		const waiting = (conversationLetters ?? b.pending).find(
			(l) => l.pendingNote && l.threads?.includes(INBOX)
		);
		if (!waiting) return current;
		const late = waiting.away !== undefined || b.now - Date.parse(waiting.at) >= 30000;
		return { ...current, state: late ? 'waiting for computer' : 'queued' };
	});
	// Closed until he taps. A newer snapshot updates the words and leaves this open.
	let residentOpen = $state(false);
	// A newer page (v44hse5kpf, 4912; his steer 4a46d017): never reloaded for him. A tiny `update` mark beside the
	// connection takes it on a click, a fetch failing on
	// old code makes the mark loud, and still waits for his click.
	$effect(() => {
		if (updated.current) b.newer = true;
	});
	const update = () => {
		b.keep();
		location.reload();
	};

	// Where he was (w-kkghfg2vo6do, his 10361): the place is written as the page hides and a second after a scroll or a
	// press; the board's horizontal scroll comes back once the columns stand.
	let main: HTMLElement | undefined = $state();
	let saver: ReturnType<typeof setTimeout> | null = null;
	const remember = () => {
		void b.saveDraft();
		b.keep();
		if (view === 'board') {
			b.savePlace();
		}
	};
	beforeNavigate(remember);
	const save = () => {
		if (view !== 'board') return;
		if (saver) clearTimeout(saver);
		saver = setTimeout(() => ((saver = null), b.savePlace()), 1000);
	};
	$effect(() => {
		void b.opened;
		void b.placeTab;
		void b.sel;
		void b.open.size;
		if (b.model) untrack(save);
	});
	// A phone shows one column at a time and the overview is the first (board-focus design: Back returns to the last
	// place with its scroll). A row tap there pushes one shallow entry, so the browser's back and the back button in any column's
	// heading both return; the overview stays mounted, so its scroll is where he left it.
	// The brnrd chat opens as its own screen. An item in the Main conversation uses the inbox timeline sheet.
	const slots = $derived(narrow ? (b.sheet ? [b.sheet] : []) : shown ? [shown] : []);
	const column = (id: string) => document.querySelector(`[data-column="${CSS.escape(id)}"]`);
	// On a desktop a row opens its thread as the one column beside the overview (everything | thread | item).
	const goToThing = (id: string) =>
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- resolve the route before adding its query
		goto(resolve('/') + '?thing=' + encodeURIComponent(id));
	// The conversation opens at its newest letter (his phone, 2026-11-30: it opened weeks back, mid-chain).
	const messages = (id: string) => column(id)?.querySelector<HTMLElement>('.messages');
	const overviewMessages = () => main?.querySelector<HTMLElement>('#overview .messages');
	let overviewTop: number | undefined;
	const restoreOverview = () => {
		const top = overviewTop;
		overviewTop = undefined;
		if (top === undefined) return;
		void flushed().then(() => {
			const pane = overviewMessages();
			if (pane) pane.scrollTop = top;
		});
	};
	// Resume only after the index has confirmed the thread. Resolve the saved letter before opening the sheet.
	const resumePhone = async () => {
		const saved = b.place.phone;
		if (
			!saved?.sheet ||
			view !== 'board' ||
			!b.phone ||
			!b.model ||
			b.model.partial ||
			page.url.searchParams.has('thing') ||
			page.state.conversation ||
			page.state.goal
		)
			return;
		const { sheet, letter } = saved;
		const opened = b.sheet;
		if (opened && opened !== sheet) return;
		const valid = () => b.phone && b.sheet === opened && b.placeTab === saved.tab;
		let found = !letter || !!by.get(sheet)?.some((row) => row.id === letter.id);
		if (isThread(sheet) && letter) {
			let part = b.store.threads.get(sheet);
			while (!found && valid() && part?.more && (part.letters[0]?.at ?? letter.at) >= letter.at) {
				if (!(await b.older(sheet))) break;
				part = b.store.threads.get(sheet);
				found = !!by.get(sheet)?.some((row) => row.id === letter.id);
			}
		}
		if (!valid()) return;
		// After a full reload the preceding history entry may belong to the old document.
		// Put the restored sheet over an overview entry in this document so Back closes it.
		replaceState('', { ...page.state, overview: undefined, sheet: undefined });
		b.sheet = null;
		b.opened = null;
		await flushed();
		if (isThread(sheet) && found) {
			await b.go(sheet, { item: true });
			if (!letter || b.sheet !== sheet) return;
			await flushed();
			const row = messages(sheet)?.querySelector('[data-letter="' + CSS.escape(letter.id) + '"]');
			if (row) {
				row.scrollIntoView({ block: 'start', inline: 'nearest', behavior: 'instant' });
				return;
			}
		}
		if (b.sheet === sheet) b.home();
		else if (b.opened === sheet) b.opened = null;
	};
	const toNewest = (id: string) => {
		const pane = messages(id);
		if (pane) pane.scrollTop = pane.scrollHeight;
	};
	// On a phone the conversation opens as the brnrd chat over the screen it was opened from, newest at the bottom
	// next to the box; Back pops it, and the tab or thread under it keeps its scroll.
	const openChat = async () => {
		openConversation();
		await flushed();
		const pane = document.querySelector<HTMLElement>('.conversation-sheet .messages');
		if (pane) pane.scrollTop = pane.scrollHeight;
	};
	b.go = async (id, o) => {
		b.inspected = null;
		if (view === 'topics') {
			await goToThing('thread:' + id);
			return;
		}
		if (id !== INBOX && id !== SETTLED) {
			const thread = byId.get(id);
			if (!thread) return;
			if (bst(thread) === 'settled') b.settledOpen.add(id);
			if (!b.filters.has(bst(thread))) b.filters.add(bst(thread));
			if (!order.includes(id)) order = wanted(sorted, b.settledOpen, b.filters);
		}
		workView = null;
		// where a send leaves from: the column on the screen, so back returns to it
		const phone = matchMedia(PHONE).matches;
		if (phone && id === INBOX && !o?.item) return openChat();
		// a desktop's chat is a column of its own: under 1200 px it comes back in the thread's place
		if (!phone && id === INBOX && !o?.item) {
			if (!b.wide || b.opened === INBOX) closeThread();
			await flushed();
			const pane = main?.querySelector<HTMLElement>('.desk-chat .messages');
			if (pane) pane.scrollTop = pane.scrollHeight;
			settleScreen();
			return;
		}
		const leavingSheet = b.sheet;
		const asSheet = phone && isThread(id);
		const from = phone ? (leavingSheet ?? centred()) : null;
		const here = o?.push || asSheet ? from : null;
		if (asSheet && !from) overviewTop = overviewMessages()?.scrollTop;
		if (leavingSheet && leavingSheet !== id) {
			const pane = messages(leavingSheet);
			if (pane) b.returnTop.set(leavingSheet, pane.scrollTop);
		}
		if (asSheet && id !== leavingSheet) b.returnTop.delete(id);
		if (o?.push && here === id && !asSheet) {
			if (id === INBOX) toNewest(id);
			return;
		}
		b.opened = id;
		b.sheet = asSheet ? id : null;
		if (asSheet) {
			settleScreen();
		}
		await flushed();
		const c = column(id);
		if (id === INBOX) toNewest(id);
		if (!c || !phone) {
			if (page.state.conversation) replaceState('', { ...page.state, conversation: false });
			settleScreen();
			return;
		}
		const back = { overview: id, sheet: asSheet ? true : undefined };
		if (page.state.conversation) {
			replaceState('', back);
		} else if (asSheet && !from && page.state.overview) {
			replaceState('', { overview: undefined });
			pushState('', back);
		} else if (here && here !== id) {
			const leaving = { overview: here, sheet: leavingSheet === here ? true : undefined };
			if (page.state.overview) replaceState('', leaving);
			else pushState('', leaving);
			pushState('', back);
		} else if (!page.state.overview || (o?.push && page.state.overview !== id)) pushState('', back);
		else if (page.state.overview !== id || !!page.state.sheet !== asSheet) replaceState('', back);
		// The sheet stays over the overview, so the row does not scroll and the switch stays where it is.
		if (asSheet) main?.scrollTo({ left: 0, behavior: 'instant' });
		else c.scrollIntoView({ inline: 'start', block: 'nearest', behavior: 'instant' });
		settleScreen();
	};
	// Back to the overview glides only from its neighbour; from further out it jumps, or the glide crosses every
	// column on the way (5000px from pitch-deck on the live board, 2026-11-28).
	const toOverview = () => {
		if (!main) return;
		const far = main.scrollLeft > main.clientWidth * 1.5;
		main.scrollTo({ left: 0, behavior: far ? 'instant' : 'smooth' });
		// a tap while the row's glide is still finishing leaves its last pixel behind; one frame later, settle it
		if (far)
			requestAnimationFrame(
				() => main?.scrollLeft && main.scrollTo({ left: 0, behavior: 'instant' })
			);
	};
	b.home = () => {
		if (b.phone) b.callTrace = null;
		if (page.state.conversation || page.state.overview) history.back();
		else {
			b.opened = null;
			b.sheet = null;
			toOverview();
			restoreOverview();
		}
	};
	// A pull down on the sheet's grip closes it. A small move snaps back.
	function pull(event: PointerEvent) {
		if (event.button > 0) return;
		const start = event.clientY;
		const grip = event.currentTarget as HTMLElement;
		const slot = grip.closest<HTMLElement>('.as-sheet');
		grip.removeAttribute('data-pulled');
		grip.setPointerCapture(event.pointerId);
		const move = (e: PointerEvent) => {
			if (e.pointerId === event.pointerId && slot)
				slot.style.transform = `translateY(${Math.max(0, e.clientY - start)}px)`;
		};
		const end = (e: PointerEvent) => {
			if (e.pointerId !== event.pointerId) return;
			grip.removeEventListener('pointermove', move);
			grip.removeEventListener('pointerup', end);
			grip.removeEventListener('lostpointercapture', end);
			if (slot) slot.style.transform = '';
			if (e.type === 'pointerup' && e.clientY - start > 56) {
				grip.setAttribute('data-pulled', '');
				b.home();
			}
		};
		grip.addEventListener('pointermove', move);
		grip.addEventListener('pointerup', end);
		grip.addEventListener('lostpointercapture', end);
	}
	// The column under the pane's centre on a phone (the overview is none).
	const centred = () => {
		if (!main) return null;
		const at = main.getBoundingClientRect().left + main.clientWidth / 2;
		return (
			[...main.querySelectorAll<HTMLElement>('.slot > [data-column]')].find((el) => {
				const { left, right } = el.getBoundingClientRect();
				return left <= at && at < right;
			})?.dataset.column ?? null
		);
	};
	function isThread(id: string | null | undefined): id is string {
		return id === INBOX || (!!id && id !== SETTLED && byId.has(id));
	}
	// What is on the screen is where a message goes (Board.onScreen): the middle on a desktop, the centred column on a
	// phone; nothing on /topics or behind a work view.
	let showing = $state<string | null>(null);
	function settleScreen() {
		if (b.sheet && !workView && matchMedia(PHONE).matches) showing = b.sheet;
		else
			showing =
				view !== 'board' || workView || !main
					? null
					: matchMedia(PHONE).matches
						? centred()
						: shown;
		b.onScreen = isThread(showing) ? showing : null;
	}
	$effect(() => {
		void shown;
		void workView;
		void order;
		void main;
		untrack(settleScreen);
	});
	function phoneColumn(event?: Event) {
		if ((event && event.target !== main) || !main || !matchMedia(PHONE).matches || b.sheet) return;
		const col = centred();
		b.opened = col;
		settleScreen();
		if (!page.state.overview && col) pushState('', { overview: col });
	}
	// Older iOS Safari has no scrollend: a scroll that rests for 150 ms stands in for it.
	const SCROLLEND = typeof window !== 'undefined' && 'onscrollend' in window;
	let rest: ReturnType<typeof setTimeout> | null = null;
	function scrolled(event: Event) {
		save();
		if (SCROLLEND || event.target !== main) return;
		if (rest) clearTimeout(rest);
		rest = setTimeout(() => ((rest = null), phoneColumn()), 150);
	}
	let left: string | undefined;
	let leftSheet: boolean | undefined;
	$effect(() => {
		const now = page.state.overview;
		const sheet = page.state.sheet;
		if (leftSheet && !sheet)
			untrack(() => {
				if (b.phone && b.callTrace?.thread !== INBOX) b.callTrace = null;
			});
		if (left && !now) {
			b.opened = null;
			b.sheet = null;
			toOverview();
			restoreOverview();
		} else if (now && (now !== left || !!sheet !== !!leftSheet))
			// A shallow history entry can restore a column or a sheet.
			untrack(() => {
				b.opened = now;
				const phone = matchMedia(PHONE).matches;
				b.sheet = sheet && phone && isThread(now) ? now : null;
				flushed().then(() => {
					if (b.sheet) main?.scrollTo({ left: 0, behavior: 'instant' });
					else if (phone)
						column(now)?.scrollIntoView({
							inline: 'start',
							block: 'nearest',
							behavior: 'instant'
						});
					settleScreen();
				});
			});
		left = now;
		leftSheet = sheet;
	});
	let linkedThing = false;
	$effect(() => {
		const id = page.url.searchParams.get('thing');
		if (useDesk || view !== 'board' || linkedThing || !id || !b.model || b.model.partial) return;
		linkedThing = true;
		untrack(() => void b.openThing(id));
	});
	if (untrack(() => view) === 'topics') {
		b.openThing = async (id) => (await goToThing(id), true);
	}
	let landedX = false;
	$effect(() => {
		if (landedX || !main || !order.length) return;
		landedX = true;
		const x = b.place.x;
		// a phone's restored scroll decides which column is on the screen, not the restored `opened`
		flushed().then(() => {
			if (main) main.scrollLeft = x;
			settleScreen();
		});
	});
	onMount(() => {
		// e2e reads the board's state here (src/frontend/e2e), as the board.html proofs read its globals. The iPhone
		// app calls it too (apps/ios BoardWeb.swift): openThing for a tapped alert, go('inbox') and attach for a share.
		(window as unknown as { __board?: Board }).__board = b;
		const phone = matchMedia(PHONE);
		const wide = matchMedia(WIDE);
		const widened = () => (b.wide = wide.matches);
		wide.addEventListener('change', widened);
		const resized = () => {
			narrow = phone.matches;
			b.phone = narrow;
			if (!narrow && b.sheet) {
				b.sheet = null;
				if (page.state.sheet) replaceState('', { overview: page.state.overview });
			}
			settleScreen();
		};
		resized();
		void b.load().then(() => {
			if (!useDesk) return resumePhone();
		});
		phone.addEventListener('change', resized);
		const faces = setInterval(() => tick++, 400);
		const off = b.connect();
		const hide = () => document.hidden && remember();
		// The desktop's keyboard (desk-flow §3, deskKeys.ts); a phone has none
		const escape = (e: KeyboardEvent) => {
			if (useDesk || b.attachment || narrow || view !== 'board' || workView) return;
			// Esc drops the box's dot before it closes anything (board-lens, his rule 2)
			if (e.key === 'Escape' && b.about) {
				e.preventDefault();
				b.dropAbout();
				return;
			}
			const c = {
				selected: b.selected,
				open: !!(b.opened || b.selected) || lensShown,
				close: () => (b.opened || b.selected ? closeThread() : (lens = false))
			};
			if (deskKey(e, c)) e.preventDefault();
		};
		window.addEventListener('keydown', escape);
		document.addEventListener('visibilitychange', hide);
		window.addEventListener('pagehide', remember);
		return () => {
			b.keep();
			phone.removeEventListener('change', resized);
			wide.removeEventListener('change', widened);
			// A render boundary can unmount the board before pagehide saves the draft.
			clearInterval(faces);
			if (saver) clearTimeout(saver);
			if (timer) clearTimeout(timer);
			if (rest) clearTimeout(rest);
			off();
			document.removeEventListener('visibilitychange', hide);
			window.removeEventListener('pagehide', remember);
			window.removeEventListener('keydown', escape);
		};
	});
</script>

{#if b.attachment}
	<AttachmentReader {...b.attachment} close={() => (b.attachment = null)} />
{/if}
{#if demoArtifact}
	<dialog
		bind:this={demoDialog}
		aria-labelledby="demo-result-title"
		onclose={() => (b.demoResult = null)}
		class="demo-result"
	>
		<button type="button" class="demo-result-close" onclick={() => demoDialog?.close()}
			>Close result</button
		>
		<h2 id="demo-result-title">{demoArtifact.title}</h2>
		<p>{demoArtifact.text}</p>
	</dialog>
{/if}

<svelte:window ononline={() => (online = true)} onoffline={() => (online = false)} />

{#snippet seatLabel()}
	<span
		class="seat-who"
		data-seat
		title={seatHover(b.model?.presence, b.model?.bodies, b.model?.fuel)}
		>{#if seat.engine}<span class="seat-engine">· {seat.engine}</span>{#if seat.model}<span
					class="seat-model">&nbsp;{seat.model}</span
				>{/if}{#if seat.how}<span class="seat-how">&nbsp;· {seat.how}</span>{/if}{/if}<span
			class="seat-state">&nbsp;· {seat.state}</span
		></span
	>
{/snippet}

{#snippet seatLine()}
	<BodyMenu
		thread={INBOX}
		title={seatHover(b.model?.presence, b.model?.bodies, b.model?.fuel)}
		children={seat.state ? seatLabel : undefined}
	/>
{/snippet}

{#snippet composer(thread?: string, onPull?: () => void, chatOutbox = false)}
	<RenderScope name="Composer"><Composer {thread} {onPull} {chatOutbox} /></RenderScope>
{/snippet}

{#snippet grip()}
	<button
		type="button"
		class="grip"
		data-grip
		aria-label="Close sheet"
		onpointerdown={pull}
		onclick={(e) => {
			if (!e.currentTarget.hasAttribute('data-pulled')) b.home();
		}}
	>
		<i></i><span>Pull down to close</span>
	</button>
{/snippet}

<div
	class="brd"
	class:ios={!!app}
	class:demo
	bind:this={boardElement}
	class:sheet-open={conversationOpen || (!!b.sheet && !workView)}
	data-partial={b.model?.partial ? '1' : undefined}
>
	{#if useDesk}<Desk {liveWords} {online} />{:else}
		<header>
			{#if demo}
				<b>Demo</b>
				<span>Bicycle repair shop</span>
				<a class="topics-link ml-auto" href={resolve('/login')} data-sveltekit-reload>Exit demo</a>
			{:else}
				{#if view === 'board'}
					<a class="topics-link" href={resolve('/topics')}>topics</a>
				{:else}
					<a class="topics-link" href={resolve('/')}>‹ board</a>
				{/if}
				<b>fuel</b>
				<span id="fuel" title={headerFuel(b.model?.fuel)}>
					{#each b.model?.fuel ?? [] as shell (shell.shell)}
						{@const bar = narrow ? barGauge(shell.gauges) : sortGauge(shell.gauges)}
						{@const age = fuelAge(shell.read_at, fuelNow, shell.state === 'stale')}
						<span
							class="shell"
							data-shell={shell.shell}
							data-bar={bar?.window ?? ''}
							title={narrow
								? (shell.reason ?? (shell.state === 'error' ? shell.error : undefined))
								: fuelEntryTitle(shell, fuelNow)}
						>
							<span class="name">{shell.shell}</span>
							{#if shell.state === 'credits'}
								<span class="dim">on credits</span>
							{/if}
							{#if shell.tank === 'key'}
								<span class="dim">{keyFuelWords(shell.spent_usd, shell.cap_usd)}</span>
							{:else if shell.gauges?.length}
								<FuelMarks
									gauges={shell.gauges}
									now={fuelNow}
									share={shell.initiative_share}
									compact={!narrow}
									gauge={bar}
								/>
								{#if shell.state === 'stale'}
									<span class="dim">stale</span>
								{/if}
							{:else if narrow && shell.state === 'unmetered' && !shell.error}
								<span class="dim">no usage readout</span>
							{:else if shell.error}
								<span class="fail"
									>{shell.error === 'fails' ? 'quota unavailable' : shell.error}</span
								>
							{/if}
							{#if age}
								<span class="dim">{age}</span>
							{/if}
						</span>
					{/each}
				</span>
				{#if b.model?.update_offer}
					<span class="dim" title={b.model.update_offer.new}
						>{offerAge(b.model.update_offer, fuelNow)}</span
					>
				{/if}
				{#if leadName(b.model?.machines)}
					<span id="lead" class="dim" title={machinesTitle(b.model?.machines)}
						>leads <b>{leadName(b.model?.machines)}</b></span
					>
				{/if}
				<!-- brnrd.dev keeps the top bar to what the phone keeps: the loom line and `show internal` are on the
		     account page (desk-flow §4, his 12371). A local loom has no account page, so they stay here. -->
				<span id="me">
					<!-- the app's door to its settings, Sign out included, does not wait on /v1/site: a failed answer is kept -->
					{#if app}
						<button type="button" id="account" class="topics-link" onclick={() => app.settings()}
							>account</button
						>
					{:else if cloud}
						<a id="account" class="topics-link" href={resolve('/account')}>account</a>
					{/if}
					{#if cloud}
						<HomeAccess compact />
					{:else}
						<span class="dim" id="at">{loomLine}</span>
						{#if roomLine(b.model?.rooms)}
							<span class="dim" id="rooms">{roomLine(b.model?.rooms)}</span>
						{/if}
					{/if}
				</span>
				{#if !demo && $site?.deployment === 'loopback'}<LocalChat />{/if}
				<!-- only a board that is not live says so -->
				<span
					id="live"
					class="dim"
					class:off={b.live === 'offline' || !!b.error}
					title={b.error || undefined}
					hidden={!b.error && b.live === 'live'}>{liveWords}</span
				>
				{#if b.newer}<button
						id="update"
						class:loud={!!b.error}
						title="load the newer page (your message stays)"
						onclick={update}>update</button
					>{/if}
				{#if !cloud}<label id="internal" class="dim"
						><input type="checkbox" bind:checked={b.showAll} onchange={() => b.persist()} /> show internal</label
					>{/if}
			{/if}
		</header>
		{#if view === 'board' && narrow}
			<!-- the phone's seat line; a desktop has the chat's own column instead (desk-flow §4) -->
			<div id="resident" class:bare={!resident.length}>
				<button
					type="button"
					class="seat-conversation"
					aria-label="Open brnrd"
					aria-expanded={conversationOpen}
					onclick={openConversation}
				>
					<span class="seat-face" aria-hidden="true">{tick % 12 === 8 ? 'b^n^d' : 'brnrd'}</span>
					<span class="seat-line" class:working={b.model?.presence?.state === 'working'}
						>{b.model?.presence?.now || closed.who || 'brnrd'}</span
					>
				</button>
				{#if !demo && resident.length}<button
						type="button"
						class="closed"
						aria-expanded={residentOpen}
						title={closed.line}
						onclick={() => (residentOpen = !residentOpen)}
					>
						<span class="who">{closed.who}</span>
						{#if closed.plan}<span class="plan">{closed.plan}</span>{/if}
						{#if closed.pace}<span class="pace">{closed.pace}</span>{/if}
					</button>{/if}
				{#if residentOpen && resident.length}
					<div class="open">
						{#each resident as line, i (i)}<span>{line}</span>{/each}
					</div>
				{/if}
			</div>
		{/if}
		{#if view === 'board'}
			{#if b.alertNotice}
				<div role="status">{b.alertNotice}</div>
			{/if}
			<WorkViews bind:this={workViews} bind:view={workView} {openConversation} />
			<div hidden={!!workView} class="board-columns">
				<main id="board" bind:this={main} onscrollcapture={scrolled} onscrollend={phoneColumn}>
					{#if !b.model}<div class="empty">{b.error || 'loading the board'}</div>{:else}<RenderScope
							name="Overview"
							><Overview
								onCalls={(v) => (workView = v)}
								onDecision={() => workViews?.openCurrentDecision()}
							/></RenderScope
						>{#if lensShown}<section
								class="desk-lens inbox-history"
								class:as-sheet={narrow}
								data-sheet={narrow ? 'inspector' : undefined}
								bind:this={lensPane}
								aria-label={inspectorGoal
									? inspectorGoal.id + ' timeline'
									: 'Main conversation timeline'}
								style:--h={threadColour(INBOX)}
							>
								<header>
									<h2>{inspectorGoal?.id ?? 'Main conversation'}</h2>
									{#if b.inspected}
										<button
											type="button"
											class="inspector-close"
											onclick={closeInspector}
											aria-label="Close inspector">×</button
										>
									{/if}
								</header>
								{#if inspectorGoal}<p>{inspectorGoal.stands || inspectorGoal.now}</p>{/if}
								<ThreadTimeline
									t={inbox}
									letters={inspectorGoal ? [] : (conversationLetters ?? by.get(INBOX) ?? [])}
									provenance
									wishes={historyWishes}
									calls={historyCalls}
								/>
							</section>{/if}{/if}
					{#each slots as id (id)}
						<div
							class="slot"
							class:opened={id === shown}
							class:conv={id === INBOX}
							class:as-sheet={b.sheet === id}
							data-sheet={b.sheet === id ? id : undefined}
						>
							{#if b.sheet === id}{@render grip()}{/if}
							{#if id === INBOX}<RenderScope name="Column"
									><Column t={inbox} inbox letters={by.get(INBOX) ?? []} /></RenderScope
								>
							{:else if id === SETTLED}<RenderScope name="Stack"
									><Stack {settled} {by} /></RenderScope
								>
							{:else if byId.get(id)}<RenderScope name="Column"
									><Column t={byId.get(id)!} letters={by.get(id) || []} /></RenderScope
								>{/if}
							{#if b.sheet === id && !workView && !conversationOpen}{@render composer(id)}{/if}
							{#if desk && !conversationOpen && !chatShown && id === shown}{@render composer(
									id
								)}{/if}
						</div>
					{/each}
					{#if b.model && chatShown}
						<section class="desk-chat" aria-label="brnrd">
							<div class="chat-head">
								<Face onclick={face} />
								<h2>brnrd</h2>
								{#if !demo}{@render seatLine()}{/if}
							</div>
							<ConversationSheet onTimelineLetters={(letters) => (conversationLetters = letters)} />
							{#if desk && !conversationOpen}{@render composer(undefined, undefined, true)}{/if}
						</section>
					{/if}
				</main>
			</div>
		{:else}
			<main class="topics-page"><RenderScope name="Topics"><Topics /></RenderScope></main>
		{/if}
		{#if conversationOpen}
			<section class="as-sheet conversation-sheet" data-sheet="conversation" aria-label="brnrd">
				{@render grip()}
				<div class="chat-head">
					<h2 aria-label="brnrd">
						<button type="button" class="home" aria-label="Back" onclick={() => b.home()}
							>brnrd</button
						>
					</h2>
					{#if !demo}{@render seatLine()}{/if}
					<Face onclick={() => void openChat()} />
				</div>
				<ConversationSheet onTimelineLetters={(letters) => (conversationLetters = letters)} />
				{@render composer(INBOX, undefined, true)}
			</section>
		{:else if !desk && (!b.sheet || workView || view !== 'board')}
			{@render composer(undefined, view === 'board' && !workView ? openConversation : undefined)}
		{/if}
		{#if view === 'board' && !narrow}<RenderScope name="Activity"><Activity /></RenderScope>{/if}
		{#if !demo}<footer>
				{#if view !== 'board'}topics · tap a page to unfold its newest entry /{/if}
				<span data-page-version>{version.slice(0, 8)}</span>
				{#if $site?.tree && $site.tree !== version}
					/
					<!-- eslint-disable svelte/no-navigation-without-resolve -- reload this document, including its query -->
					<a
						href={page.url.href}
						onclick={(e) => {
							e.preventDefault();
							window.location.reload();
						}}>newer page on the server, reload</a
					>
					<!-- eslint-enable svelte/no-navigation-without-resolve -->
				{/if}
			</footer>{/if}
	{/if}
</div>

<style>
	.demo-result {
		position: fixed;
		inset: 0;
		margin: auto;
		height: fit-content;
		width: min(38rem, calc(100% - 32px));
		max-height: 80dvh;
		padding: 24px;
		border: 1px solid #222;
		background: white;
		color: #171717;
		font:
			16px/1.5 system-ui,
			sans-serif;
	}
	.demo-result::backdrop {
		background: rgb(0 0 0 / 40%);
	}
	.demo-result h2 {
		margin: 18px 0 12px;
		font-size: 22px;
	}
	.demo-result p {
		white-space: pre-wrap;
	}
	.demo-result-close {
		border: 1px solid #222;
		padding: 6px 12px;
	}

	.board-columns:not([hidden]) {
		display: contents;
	}
</style>
