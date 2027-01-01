import { switchChoices } from '../composerSwitch.ts';
import {
	isChatQueued,
	directSend,
	keepOrSend,
	keepQueued,
	plainRefusal,
	readQueued,
	removeQueued,
	type Delivered,
	type Queued
} from '../outbox.ts';
import { traceSend, flushTrace } from '../sendTrace.ts';
import { answeredInLetter, residentClose } from '../item.ts';
// The board's live state: the parts Store, what the person has opened, the outline and the composer. One instance
// per page, handed to every component by context; the logic it calls is the tested modules one level up.
import { getContext, setContext, tick } from 'svelte';
import { SvelteMap, SvelteSet } from 'svelte/reactivity';
import { ancestors, BASE, cancelled, getJSON, oneAtATime, Store, type Beads } from '../parts.ts';
import type {
	BoardState,
	Call,
	Draft,
	Letter,
	Model,
	DeskReference,
	DeskContext
} from '../types.ts';
import { normalize, panelIds, resolveRef } from '../bead.ts';

import { allCalls, armedVerdict, callKey, verdictLetter } from '../calls.ts';
import { focusLists, yoursLists } from '../focus.ts';
import { byAt, dated, refTokens, threadColour } from '../text.ts';
import { threadWishes, unechoed } from '../ledger.ts';
import { evictOldest, forget, rememberIndex, remembering, type Held } from '../cache.ts';
import { DEFAULT_STATES, readFilters } from '../order.ts';
import { EMPTY, PLACE, paneScroll, readPlace, type Place } from '../place.ts';
import type { PlaceMark } from '../../marks.ts';
import { CHAT } from '../replyBox.ts';

import { readFirstAsk, updateFirstAsk } from '../../firstAsk.ts';
import {
	DRAFT_PAUSE_MS,
	DRAFTS_KEY,
	postDraft,
	readDrafts,
	sameDesk,
	type LocalDraft
} from '../drafts.ts';
import { FILES_MAX, pastedName, putFile, tooBig, type Attached, type Thumb } from '../files.ts';

const KEY = Symbol('board');
// The last account the server named: a page opened with no network queues under it.
const OWNER_KEY = 'board.sendOwner';
function keptOwner() {
	try {
		return localStorage.getItem(OWNER_KEY) ?? '';
	} catch {
		return '';
	}
}
function keepOwner(owner: string) {
	try {
		if (owner) localStorage.setItem(OWNER_KEY, owner);
		else localStorage.removeItem(OWNER_KEY);
	} catch {
		// Without it a page opened offline refuses to queue, and says so.
	}
}

// A send whose answer never came: the network failed (Safari says only "Load failed") or a proxy between us gave
// up. The letter may have landed, so it is tried again under the same send id; the server folds a repeat.
export class Unsent extends Error {}
// The phone says it has no network: a send that got no answer says offline, not that brnrd was silent.
const offline = () => typeof navigator !== 'undefined' && navigator.onLine === false;
const noAnswer = () => (offline() ? 'offline' : 'no answer from brnrd');
// A server refusal: only a missing upload can be repaired, once, before showing its words.
export class Refused extends Error {
	readonly filesGone: boolean;
	readonly blocksQueue: boolean;
	constructor(message: string, filesGone = false, blocksQueue = false) {
		super(message);
		this.filesGone = filesGone;
		this.blocksQueue = blocksQueue;
	}
}
// Short, so the phone's write box keeps its width beside it; the next keystroke clears it.
type AskAction = 'your-call' | 'later' | 'reopen' | 'done' | 'decline';
type AskReceipt = { action: AskAction; until: number };
const ASK_RECEIPTS = 'board.ask-receipts';
const WEEK_MS = 7 * 24 * 60 * 60 * 1000;

const ASIDE_SENT = 'aside sent';
const GATEWAY = new Set([502, 503, 504]);
// How long a send waits before it tries again: 1 s, doubling, at most 8 s.
const retryIn = (attempt: number) => Math.min(8_000, 1000 * 2 ** attempt);
const OWNER_TIMEOUT_MS = 5000;
const CONFIRM_TIMEOUT_MS = 8000;
const local = (k: string, d: string) =>
	typeof localStorage === 'undefined' ? d : (localStorage.getItem(k) ?? d);

// How often a cold load repaints while its thread parts arrive.
const PAINT_MS = 250;
// A sync waits until he has not typed for this long. On a phone every column is drawn, and a letter landing
// re-renders them: on a production build of the live board at 390 px and 6x CPU one key waited 1.2 s behind it.
// What he types wins; the board catches up at the next pause.
const TYPING_QUIET_MS = 1200;

// Roots the conversation mounts at a time (Board.shown); a scroll near the top mounts the next this many.
export const WINDOW = 100;

export class Board {
	attachment = $state<{ url: string; name: string } | null>(null);
	readonly demo: boolean;
	store: Store;
	// raw: a sync replaces the model whole and nothing writes into it; a deep proxy put a trap under every read of
	// every card, and each tick re-ran them all (the live-path bench)
	model = $state.raw<Model | null>(null);
	bodyChoices = $derived(
		switchChoices(this.model?.bodies?.choices, this.model?.fuel, this.model?.bodies?.models)
	);
	staleVerdicts = $derived(
		new SvelteSet(
			allCalls(this.model?.threads || [])
				.filter((c) => c.stale)
				.map((c) => c.wish)
		)
	);
	live = $state<'connecting' | 'live' | 'polled' | 'offline'>('connecting');
	// The badge per tab (server-ui design §4): rows moved since the person last opened it, on any screen. The server
	// counts and sends them on the event stream; an old server sends none and no badge shows.
	counts = $state<Record<string, number>>({});
	visible = $state(true);
	error = $state('');
	// letters sent from here that the ledger has not shown yet
	pending = $state<Letter[]>([]);
	// Files in the write box, and the pictures each letter sent from this page carried, by the id the send answered.
	// The bytes live on the loom; this page shows its own for as long as it stays open.
	attached = $state<Attached[]>([]);
	// A file the box turned down, said above the box: the send row has no width for it on a phone.
	fileNote = $state('');
	sentFiles = new SvelteMap<string, Thumb[]>();
	// The ask that arrived after the first whole model: its position bulges, and the card opens over the write box.
	fresh = $state<string | null>(null);
	lists = $derived.by(() => {
		const lists = yoursLists(
			focusLists(this.model?.threads ?? [], this.model?.wishes ?? [], this.pending),
			this.model?.yours
		);
		return this.demo
			? {
					...lists,
					asks: lists.asks.filter(({ call }) => this.askReceipts.get(call.wish)?.action !== 'later')
				}
			: lists;
	});
	#yoursCalls = $derived(
		new SvelteSet([...this.lists.judge, ...this.lists.asks].map(({ call }) => callKey(call)))
	);
	yoursThread = $state<string | null>(null);
	actionsInYours(call: Call, thread: string): boolean {
		return !this.phone && this.yoursThread === thread && this.#yoursCalls.has(callKey(call));
	}
	// wishes whose done/agree is in flight: the button shows it at once and takes no second press (10099)
	sending = new SvelteSet<string>();
	#askRequests = new SvelteMap<string, string>();
	askReceipts = new SvelteMap<string, AskReceipt>();
	askErrors = new SvelteMap<string, string>();
	showAll = $state(local('board.showInternal', '0') === '1');
	// opened things, by key (board.html's opened, wopen, fopen, epOpen, beatOpen, stopen, copen, dissected)
	open = new SvelteSet<string>();
	settledOpen = new SvelteSet<string>(JSON.parse(local('board.settledOpen', '[]')));
	filters = new SvelteSet<BoardState>(readFilters(local('board.filters', '[]')));
	// One tap from any column back to the overview on a phone, and a row's way into its column; Board.svelte sets both.
	deskOpen?: (thread: string, id: string, item?: string) => boolean;
	home: () => void = () => {};
	// A send can push a back entry. An item in the inbox opens the timeline instead of the chat.
	go: (id: string, o?: { push?: boolean; item?: boolean }) => Promise<void> = async () => {};
	// On a desktop the middle shows one thing beside the overview: what waits for him (null), one thread column (its
	// id) or one goal and its wishes (`goal:<id>`). A jump to a letter in another thread opens that thread here first.
	opened = $state<string | null>(null);
	// On a phone, the thread a tag opened, drawn as a sheet over the first screen. The conversation and the settled
	// stack are not sheets. Null on a desktop, and null while the first screen is what he sees.
	sheet = $state<string | null>(null);
	// Where the reader stood in a phone thread they left for the conversation: the thread's column reads it once on return.
	// eslint-disable-next-line svelte/prefer-svelte-reactivity -- read once when the column mounts, never rendered
	returnTop = new Map<string, number>();
	// Three columns (slice 5): at 1200 px and wider the conversation is always the second column and the opened
	// thread the third, drawn as the sheet is drawn on a phone. `third` is that thread, null when the third column
	// shows the desk, a goal or the stream.
	wide = $state(false);
	third = $state<string | null>(null);
	// Under 800 px: the phone, one screen at a time. Board.svelte keeps it.
	phone = $state(false);
	placeTab = $state<PlaceMark>('yours');
	// Goals and the Main conversation list entry can open the timeline inspector.
	inspected = $state<{ goal?: string } | null>(null);
	selected = $state<string | null>(null);
	// The Made row opened by a tap (its verdict, cost, trail, Correct), kept while he follows a trail and comes back.
	madeOpen = $state<string | null>(null);
	selectedThread = $state<string | null>(null);
	callTrace = $state<{ key: string; thread: string; wish: string; item: string } | null>(null);
	activeCallTrace = $derived(
		this.phone || this.callTrace?.key === this.selected ? this.callTrace : null
	);
	choose(key: string, thread: string | null, wish?: string, fromYours = false) {
		this.inspected = null;
		this.callTrace = null;
		const picked =
			this.lists.judge.find(({ call }) => callKey(call) === key) ??
			this.lists.asks.find(({ call }) => callKey(call) === key);
		if (picked) {
			const { call } = picked;
			const record = this.model?.wishes.find((wish) => wish.wish === call.wish);
			const threads = this.model?.threads ?? [];
			const home =
				[record?.thread, thread, picked.thread].find(
					(id) => id !== 'inbox' && threads.some((candidate) => candidate.id === id)
				) ??
				threads.find(
					(candidate) =>
						candidate.id !== 'inbox' &&
						candidate.opened_for?.some((opened) => opened.wish === call.wish)
				)?.id;
			thread = home ?? 'inbox';
			wish = call.wish;
			this.callTrace = {
				key,
				thread,
				wish: call.wish,
				item: call.delivery_id ?? call.wish + (call.kind === 'ask' ? ':ask' : ':delivery')
			};
		}
		this.yoursThread = fromYours ? thread : null;
		if (
			thread &&
			thread !== 'inbox' &&
			!this.model?.threads.some((candidate) => candidate.id === thread)
		)
			thread = 'inbox';
		if (key.startsWith('goal:') || (thread === 'inbox' && !wish)) {
			this.opened = null;
			this.inspected = key.startsWith('goal:') ? { goal: key.slice(5) } : {};
		} else if (thread) {
			if (picked?.call.kind === 'verdict') {
				this.selected = key;
				this.selectedThread = thread;
				void this.openDelivery(thread, this.callTrace!, picked.call.at);
				return;
			}
			if (thread === 'inbox' && wish) {
				this.selected = key;
				this.selectedThread = thread;
				void this.openThing(wish, thread, this.callTrace?.item);
				return;
			}
			void this.go(thread);
		}
		if (this.phone && !this.inspected) return;
		this.selected = key;
		this.selectedThread = thread === 'inbox' ? null : thread;
	}
	private async openDelivery(thread: string, request: NonNullable<Board['callTrace']>, at: string) {
		// The result record arrives with the thread part. Page back until the loaded letters
		// reach its timestamp so it opens in context, then leave earlier pages for the reader.
		const navigation = this.#navigation;
		const active = () => this.#navigation === navigation && this.callTrace === request;
		if (this.model?.partial || !this.store.threads.has(thread)) await this.load();
		let page = this.store.threads.get(thread);
		while (active() && at && page?.more && (page.letters[0]?.at ?? at) > at) {
			const oldest = page.letters[0]?.id;
			if (!(await this.older(thread))) break;
			page = this.store.threads.get(thread);
			if (page?.letters[0]?.id === oldest) break;
		}
		if (!active()) return;
		await this.openThing(request.wish, thread, request.item, 'start');
	}

	// The thread whose column is on the screen, or null for the conversation (Board.svelte keeps it: the middle on a
	// desktop, the column under the pane's centre on a phone, nothing on /topics or a work view). What he writes goes
	// there; `opened` is only where the board was left, and may be filtered out or not scrolled to.
	onScreen = $state<string | null>(null);
	filter(state: BoardState) {
		if (!this.filters.delete(state)) this.filters.add(state);
		if (!this.filters.size)
			for (const defaultState of DEFAULT_STATES) this.filters.add(defaultState);
		try {
			localStorage.setItem('board.filters', JSON.stringify([...this.filters]));
		} catch {
			/* Filters still apply for this page when storage is full. */
		}
	}
	cunfold = $state(false);
	cunmark = $state(false);
	hovered = $state<string | null>(null);
	// the selected letter and the column it was pressed in (the same letter sits in the inbox and its thread)
	sel = $state<string | null>(null);
	selCol = $state<string | null>(null);
	// the item view's order (Time or Related); switching it never changes which item is open
	// raw: a deep proxy over 7k beads made every walk a signal read, and each reassignment a new proxy
	beads = $state.raw<Beads | null>(null);
	// the composer
	draft = $state('');
	#firstAsk = $state.raw<ReturnType<typeof readFirstAsk>>();
	get firstAskDraft() {
		return !!this.#firstAsk;
	}
	draftId = $state<string>();
	draftThread = $state<string>();
	deskMode = $state(false);
	reference = $state.raw<DeskReference>();
	proposed = $state.raw<DeskContext>();
	get deskContext(): DeskContext | undefined {
		if (!this.deskMode && !this.reference) return;
		return {
			...(this.reference && { about: this.reference }),
			...(this.armed && { armed: this.armed, delivery_id: this.armedDelivery }),
			...(this.answering && { answering: this.answering }),
			...(this.replying && {
				replying: { id: this.replying.id, line: this.replying.line.slice(0, 512) }
			})
		};
	}
	#restoreDesk(context?: DeskContext) {
		this.reference = context?.about;
		this.answering = context?.answering ?? null;
		this.armed = context?.armed ?? null;
		this.armedDelivery = context?.delivery_id;
		this.replying = context?.replying ?? null;
		this.proposed = undefined;
	}
	// A different recipient gets their own editor. Never move an attachment or an unsent
	// message wholesale because someone opened Discuss on another object.
	writeTo(thread: string) {
		if (this.enqueuing) return false;
		this.proposed = undefined;
		if ((this.draftThread ?? CHAT) !== thread) {
			if (!this.#canSwitch()) return false;
			const saved = this.draftItems
				.filter((d) => d.thread === thread && !this.outbox.some((q) => q.id === d.id))
				.sort((a, b) => a.at.localeCompare(b.at))
				.at(-1);
			if (saved) this.pickDraft(saved);
			else {
				void this.saveDraft(true);
				this.draftThread = thread;
				this.keep();
			}
		}
		this.sendError = '';
		this.#focusBox();
		return true;
	}
	#canSwitch() {
		if (this.enqueuing) return false;
		if (this.attached.length || this.#firstAsk) {
			this.sendError = 'Finish the current message or remove its files before switching.';
			return false;
		}
		return true;
	}
	#propose(thread: string, context: DeskContext) {
		if (!this.writeTo(thread)) return;
		if (this.draft.trim() || this.attached.length || this.about) {
			this.proposed = context;
			return;
		}
		this.#restoreDesk(context);
		this.keep();
	}
	attachProposed() {
		if (!this.proposed || this.enqueuing) return;
		this.#restoreDesk(this.proposed);
		this.keep();
		this.#focusBox();
	}
	discuss(ref: DeskReference) {
		const { kind, id, thread, label } = ref;
		this.#propose(CHAT, { about: { kind, id, thread, label: label.slice(0, 512) } });
	}
	replyToAsk(thread: string, wish: string) {
		this.#propose(thread, { answering: wish });
	}
	correctResult(thread: string, wish: string, deliveryId: string) {
		this.#propose(thread, { armed: wish, delivery_id: deliveryId || undefined });
	}
	moveToMain() {
		if (this.enqueuing || this.outbox.some((q) => q.id === this.draftId)) return;
		this.draftThread = CHAT;
		this.dropAbout();
		this.sendError = '';
		void this.saveDraft();
	}
	draftItems = $state.raw<LocalDraft[]>([]);
	closedDrafts = $state.raw<string[]>([]);
	draftsHere = $derived(
		this.draftItems
			.filter((d) => !this.onScreen || this.onScreen === 'inbox' || d.thread === this.onScreen)
			.sort((a, b) => a.at.localeCompare(b.at))
	);
	// The drafts a box on a desktop lists: the conversation's holds all of them, a thread's its own.
	draftsOf(thread: string) {
		return this.draftItems
			.filter((d) => thread === 'inbox' || d.thread === thread)
			.sort((a, b) => a.at.localeCompare(b.at));
	}
	#draftTimer: ReturnType<typeof setTimeout> | undefined;
	#draftPosts = new SvelteSet<string>();
	#reconciled = false;
	sendingMessage = $state(false);
	enqueuing = $state(false);
	answering = $state<string | null>(null);
	// The message of mine a swipe or its reply control picked: its ledger id goes as the letter's `re`
	// (the loom binds it as a chat's reply), its words as the one quoted line above the box. An ask's answer wins.
	replying = $state<{ id: string; line: string } | null>(null);
	// Moves once per press that starts an answer or a correction: the composer focuses then, never on a restored draft
	// (a focus on load opens the phone's keyboard on arrival).
	focusAsk = $state(0);
	armed = $state<string | null>(null);
	armedDelivery = $state<string | undefined>();
	force = $state(false);
	sendError = $state('');
	// A draft that could not reach the loom stays on this device and is tried again; it is never a send error.
	draftNote = $state('');
	#draftRetry: ReturnType<typeof setTimeout> | undefined;
	// a newer build is out (SvelteKit's version poll); the page takes it unless the box holds a draft in hand
	newer = $state(false);
	writing = $state(false);
	typedBy = '';
	now = $state(Date.now());
	// the loom clock: when the index last came back whole (board.html read the snapshot's `at`; the index part drops
	// `at` so its hash moves only with the board)
	heard = $state('');

	// Where the last page stood (place.ts), read once; the columns take their scroll from it on their first paint.
	place: Place = EMPTY;

	private readonly onRefused?: () => void;

	constructor(
		get: (path: string) => Promise<unknown> = getJSON,
		held: Held | null = null,
		onRefused?: () => void,
		demo = false
	) {
		this.demo = demo;
		this.onRefused = onRefused;
		this.store = demo ? new Store(get) : new Store(remembering(get), rememberIndex);
		if (!demo && typeof window !== 'undefined') {
			try {
				for (const [wish, receipt] of JSON.parse(sessionStorage.getItem(ASK_RECEIPTS) || '[]'))
					this.askReceipts.set(wish, receipt);
			} catch {
				// The receipt still works on this page when storage is unavailable.
			}
			window.addEventListener('online', () => void this.resumeOutbox());
			this.place = readPlace(localStorage.getItem(PLACE));
			this.placeTab = this.place.phone?.tab ?? 'yours';
			if (this.place.opened) this.opened = this.place.opened;
			// the last page's parts: the board paints now, and load() syncs it against the index
			if (held) {
				try {
					this.store.prime(held);
					this.model = this.store.model();
					this.beads = this.store.beads;
					// the held board is as old as its index: the top bar says so until a sync comes back
					this.heard = held.at ?? '';
					this.land();
				} catch {
					// A torn or older cached part must not prevent mounting and the first network sync.
					// Discard the hashes as well, or sync would treat the broken parts as current.
					this.store = new Store(remembering(get), rememberIndex);
					this.model = null;
					this.beads = null;
					void forget();
				}
			}
			// eslint-disable-next-line svelte/prefer-svelte-reactivity -- a local, not state
			const q = new URLSearchParams(location.search).get('typed_by');
			if (q) sessionStorage.setItem('board.typedBy', q);
			this.typedBy = sessionStorage.getItem('board.typedBy') || '';
			const saved = readDrafts();
			this.draftItems = saved.items;
			this.closedDrafts = saved.closed;
			if (saved.editor) {
				this.draft = saved.editor.body;
				this.armed = saved.editor.armed || null;
				this.armedDelivery = saved.editor.delivery_id;
				this.answering = saved.editor.answering || null;
				this.draftId = saved.editor.id;
				this.draftThread = saved.editor.thread;
				if (saved.editor.desk) this.#restoreDesk(saved.editor.desk);
			}
		}
	}

	letters = $derived.by(() => {
		const m = this.model;
		if (!m) return [];
		return [...m.letters, ...unechoed(this.pending, m.letters)].filter(dated).sort(byAt);
	});

	// One sync in flight; a load asked meanwhile reruns once after it (oneAtATime).
	load = oneAtATime(() => this.syncOnce());

	#typedAt = 0;
	async #typingPause() {
		for (let left; (left = this.#typedAt + TYPING_QUIET_MS - Date.now()) > 0;)
			await new Promise((r) => setTimeout(r, left));
	}

	private async syncOnce() {
		if (this.model) await this.#typingPause();
		let painted = 0;
		// A cold load paints as its parts arrive, at most every PAINT_MS.
		const arrived = () => {
			if (Date.now() - painted < PAINT_MS) return;
			painted = Date.now();
			this.model = this.store.model();
		};
		try {
			if (await this.store.sync(arrived)) {
				this.model = this.store.model();
				this.pending = unechoed(this.pending, this.model!.letters);
				if (this.store.beads) this.beads = this.store.beads;
				else if (this.beads && !this.store.beads) this.beads = await this.store.loadBeads();
			}
			if (!this.demo) {
				this.reconcileDrafts();
				void this.resumeOutbox().then(() => this.#offerFirstAsk());
			}
			this.#reconcileAsks();
			this.land();
			// eslint-disable-next-line svelte/prefer-svelte-reactivity -- a temporary, not state
			this.heard = new Date().toISOString();
			this.error = '';
		} catch (e) {
			if (!cancelled(e)) this.error = String(e);
		}
	}

	// A resident can write first. Only the person's own letters block the
	// offer, and once the text is in the editor it belongs to the composer.
	async #offerFirstAsk() {
		const model = this.model;
		const owner = this.#owner;
		if (this.#firstAsk || !owner || !model || model.partial) return;
		const ask = readFirstAsk();
		if (!ask) return;
		const sender = model.person ? 'person:' + model.person : null;
		let hasWritten = [...model.byId.values()].some(
			(letter) => letter.person && (!sender || letter.from === sender)
		);
		try {
			// A person's older letters can be outside the thread windows.
			for (const [page] of (model.conversation ?? []).toReversed()) {
				if (hasWritten) break;
				const letters = await this.store.conversationPage(page);
				if (this.#firstAsk || this.model !== model || this.#owner !== owner) return;
				hasWritten = letters.some((letter) => letter.person);
			}
		} catch {
			return; // Wait for a complete read before offering the ask.
		}
		if (readFirstAsk()?.raw !== ask.raw) return;
		if (hasWritten) {
			updateFirstAsk(ask, '');
			return;
		}
		const saved = readDrafts();
		if (
			saved.editor ||
			saved.items.length ||
			this.draft ||
			this.draftItems.length ||
			this.outbox.length ||
			this.attached.length ||
			this.about ||
			this.enqueuing
		) {
			updateFirstAsk(ask, '');
			return;
		}
		this.#firstAsk = ask;
		this.draft = ask.body;
	}

	// The conversation mounts a window of what it holds: the newest `shown` roots, each with its replies, widened to
	// `reach` (a letter landed on). Every held letter mounted at once was 5000+ letters and 42,000 elements on his phone;
	// one relayout cost 440 ms (6x throttled), and typing there fell seconds behind (his 12087, 2026-11-30).
	shown = new SvelteMap<string, number>();
	reach = new SvelteMap<string, string>();
	// columns whose reader is scrolled away from the newest: their window's start holds still (LetterTree)
	away = new SvelteSet<string>();
	// Scrolled to the top: the 200 letters before the oldest held. One load per thread at a time; true when any came.
	loading = new SvelteSet<string>();
	#historyReads = new SvelteMap<string, Promise<boolean>>();
	older(thread: string): Promise<boolean> {
		const pending = this.#historyReads.get(thread);
		if (pending) return pending;
		this.loading.add(thread);
		const read = this.store
			.older(thread)
			.then((changed) => {
				if (changed) this.model = this.store.model();
				return changed;
			})
			.catch((e) => {
				this.error = String(e);
				return false;
			})
			.finally(() => {
				this.loading.delete(thread);
				this.#historyReads.delete(thread);
			});
		this.#historyReads.set(thread, read);
		return read;
	}

	// A tab in front of the person, on a screen in view: its badge goes to zero on every screen. Only a tab with a
	// count is told, so an old server, which sends no counts, is never asked.
	// eslint-disable-next-line svelte/prefer-svelte-reactivity -- a guard against a second POST, never rendered
	#seeing = new Set<string>();
	async seen(view: string) {
		if (this.demo) return;
		if (!this.counts[view] || !this.visible || this.#seeing.has(view)) return;
		this.#seeing.add(view);
		try {
			const r = await fetch(`${BASE}/seen`, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ view })
			});
			const j = await r.json().catch(() => ({}));
			if (r.ok && j.counts) this.counts = j.counts;
		} catch {
			// the next count on the stream tries again
		} finally {
			this.#seeing.delete(view);
		}
	}

	// SSE first; a tunnel may hold the stream back, so a silent stream falls back to polling the index.
	connect(): () => void {
		if (this.demo) {
			this.live = 'live';
			return () => {};
		}
		let heard = 0;
		const es = new EventSource(`${BASE}/events`);
		es.addEventListener('index', () => {
			heard = Date.now();
			this.live = 'live';
			this.load();
		});
		es.addEventListener('counts', (e) => {
			try {
				this.counts = JSON.parse((e as MessageEvent).data);
			} catch {
				// a malformed line leaves the badges as they were
			}
		});
		es.onerror = () => (this.live = 'offline');
		const shown = () => {
			this.visible = !document.hidden;
			if (this.visible && this.outbox.length && !this.#draining) void this.resumeOutbox();
		};
		shown();
		document.addEventListener('visibilitychange', shown);
		const poll = setInterval(() => {
			if (Date.now() - heard < 20000 || document.hidden) return;
			this.load().then(() => (this.live = this.error ? 'offline' : 'polled'));
		}, 3000);
		const tick = setInterval(() => (this.now = Date.now()), 1000);
		return () => {
			es.close();
			document.removeEventListener('visibilitychange', shown);
			clearInterval(poll);
			clearInterval(tick);
		};
	}

	// Land where the last page stood, once the model is in: the selection and the opened
	// rows. The columns' scrolls are theirs (Column's first paint); the board's is Board.svelte's.
	landed = false;
	land() {
		if (this.landed || !this.model) return;
		this.landed = true;
		const p = this.place;
		for (const k of p.open) this.open.add(k);
		if (p.sel) this.select(p.sel, p.selCol);
	}
	// Written as the page hides and after a scroll or a press, so the next page (this phone drops the tab on every
	// app switch) lands here. Column scrolls are read off the DOM.
	savePlace() {
		if (this.demo) return;
		if (typeof document === 'undefined' || !this.model) return;
		const y: Place['y'] = {};
		for (const c of document.querySelectorAll<HTMLElement>('.brd .column[data-column]')) {
			const pane = c.querySelector<HTMLElement>('.messages');
			// a column not on the screen (a desktop shows one) keeps the scroll it was left at
			if (pane && !pane.clientHeight && this.place.y[c.dataset.column!] != null)
				y[c.dataset.column!] = this.place.y[c.dataset.column!];
			else if (pane)
				y[c.dataset.column!] = paneScroll(pane.scrollTop, pane.scrollHeight, pane.clientHeight);
		}
		// the overview is a column on the screen and not a thread: its scroll is kept under its own name
		const ov = document.querySelector<HTMLElement>('.brd #overview .messages');
		if (ov) y.overview = paneScroll(ov.scrollTop, ov.scrollHeight, ov.clientHeight);
		const phone = this.phone ? { tab: this.placeTab, sheet: this.sheet } : this.place.phone;
		const pane =
			this.phone && this.sheet
				? document.querySelector<HTMLElement>(
						'[data-sheet="' + CSS.escape(this.sheet) + '"] .messages'
					)
				: null;
		let letter: Letter | undefined;
		if (pane) {
			const bounds = pane.getBoundingClientRect();
			const row = Array.from(pane.querySelectorAll<HTMLElement>('[data-letter]')).find((el) => {
				const rect = el.getBoundingClientRect();
				return rect.bottom > bounds.top && rect.top < bounds.bottom;
			});
			letter = this.model.byId.get(row?.dataset.letter ?? '');
		}
		const place: Place = {
			phone:
				this.phone && phone && letter
					? { ...phone, letter: { id: letter.id, at: letter.at } }
					: phone,
			sel: this.sel,
			selCol: this.selCol,
			open: [...this.open],
			x: Math.round(document.getElementById('board')?.scrollLeft ?? 0),
			opened: this.opened,
			y
		};
		this.place = { ...this.place, y };
		try {
			localStorage.setItem(PLACE, JSON.stringify(place));
		} catch {
			/* a full storage keeps the last place */
		}
	}

	toggle(set: SvelteSet<string>, k: string) {
		if (set.has(k)) set.delete(k);
		else set.add(k);
	}
	persist() {
		if (this.demo) return;
		localStorage.setItem('board.settledOpen', JSON.stringify([...this.settledOpen]));
		localStorage.setItem('board.showInternal', this.showAll ? '1' : '0');
	}

	highlight = $state<string | null>(null);
	// A ref that named nothing the board can show (a strand, a note, a letter paged out of the ledger): the board stays
	// where it is and the ref says so for a moment.
	missed = $state<string | null>(null);
	#missedTimer: ReturnType<typeof setTimeout> | undefined;
	miss(ref: string) {
		this.missed = ref;
		clearTimeout(this.#missedTimer);
		this.#missedTimer = setTimeout(() => {
			if (this.missed === ref) this.missed = null;
		}, 2400);
	}
	#navigation = 0;
	openCall(call: Call, thread: string, fromYours = false) {
		this.yoursThread = fromYours
			? (this.model?.wishes.find((wish) => wish.wish === call.wish)?.thread ?? thread)
			: null;
		return this.openThing(
			call.wish,
			thread === 'inbox' ? undefined : thread,
			call.kind === 'ask' ? call.wish + ':ask' : (call.delivery_id ?? call.wish + ':delivery')
		);
	}
	// The bar's ask, where its message stands in the chat: its buttons at the foot of the screen, the message above them.
	showAsk(call: Call, thread: string) {
		const card = document.querySelector(
			`.conversation-messages [data-item="${CSS.escape(call.wish)}:ask"]`
		);
		if (!card) return void this.openCall(call, thread);
		card.scrollIntoView({ block: 'end', behavior: 'instant' });
	}
	alertNotice = $state('');
	alertDelivery = $state<string | null>(null);
	async openAlert(kind: string, ref: string): Promise<void> {
		const navigation = ++this.#navigation;
		await this.load();
		if (navigation !== this.#navigation) return;
		this.alertDelivery = null;
		const target = this.store.index?.ios_alerts?.[ref];
		const thread = this.model?.threads.find((row) => row.id === target?.thread);
		const call = thread?.board?.calls?.find(
			(row) =>
				!row.closed &&
				!row.stale &&
				(kind === 'ask'
					? row.kind === 'ask' && row.wish === ref
					: row.kind === 'verdict' && row.delivery_id === ref)
		);
		if (!target || target.kind !== kind || !thread || !call) {
			this.alertNotice = 'This alert is no longer waiting for you.';
			return;
		}
		this.alertNotice = '';
		const item = kind === 'ask' ? ref + ':ask' : ref;
		const request = { key: callKey(call), thread: thread.id, wish: call.wish, item };
		this.callTrace = request;
		if (kind === 'delivery') {
			this.alertDelivery = ref;
			await this.openDelivery(thread.id, this.callTrace!, call.at);
		} else await this.openThing(call.wish, thread.id, item);
	}

	async openThing(
		raw: string,
		column?: string,
		item?: string,
		align: ScrollLogicalPosition = 'center'
	): Promise<boolean> {
		const navigation = ++this.#navigation;
		this.missed = null;
		const id = normalize(raw, this.model);
		if (id.startsWith('thread:')) {
			const name = id.slice(7);
			if (name !== 'inbox' && !this.model?.threads.some((t) => t.id === name)) {
				this.miss(raw);
				return false;
			}
			await this.go(name);
			return true;
		}
		const findLetter = () => this.letters.find((l) => l.id === id);
		let letter = findLetter();
		let wish = this.model?.wishes.find((w) => w.wish === id);
		if (!letter && !wish) {
			await this.wantBeads();
			if (navigation !== this.#navigation) return false;
			letter = findLetter();
			wish = this.model?.wishes.find((w) => w.wish === id);
		}
		const trail = !letter && !wish && this.merged ? ancestors(this.merged, id) : [];
		const home =
			trail.find((ref) => ref.id.startsWith('thread:'))?.id.slice(7) ??
			this.model?.threads.find((t) =>
				t.strands?.some((strand) => trail.some((ref) => ref.id === strand.id))
			)?.id;
		const col =
			column ??
			wish?.thread ??
			this.model?.threads.find((t) => t.opened_for?.some((w) => w.wish === id))?.id ??
			letter?.threads?.find((t) => t !== 'inbox') ??
			letter?.threads?.[0] ??
			home ??
			'inbox';
		// Resolve before moving: older letters load in the background, and the board goes only where a row exists.
		while (!wish && !letter && this.store.threads.get(col)?.more) {
			if (!(await this.older(col)) || navigation !== this.#navigation) break;
			letter = findLetter();
		}
		if (navigation !== this.#navigation) return false;
		if (!wish && !letter) {
			this.miss(raw);
			return false;
		}
		if (this.deskOpen) return this.deskOpen(col, id, item);
		await this.go(col, { item: true });
		if (navigation !== this.#navigation) return false;
		const thread = this.model?.threads.find((t) => t.id === col);
		if (letter && thread && col !== 'inbox') {
			const tw = threadWishes(
				thread,
				this.letters.filter((l) => l.threads?.includes(col)),
				this.model!.wishes
			);
			const containing = tw.W.find(
				(w) => w.letters?.includes(id) || tw.extra[w.wish]?.includes(id)
			);
			if (containing) {
				this.open.add('w:' + col + '|' + containing.wish);
				this.open.add('lf:' + col + '|' + containing.wish);
			} else this.open.add('lf:' + col + '|');
		}
		if (wish) {
			const ask = allCalls(this.model?.threads ?? []).find(
				(c) => c.kind === 'ask' && (c.wish === id || c.wish + ':ask' === item)
			);
			if (ask && !item) item = id + ':ask';
			const parentId = ask?.parent ?? wish.parent;
			const parent = parentId && this.model?.wishes.find((w) => w.wish === parentId);
			const target =
				parent && (parent.thread === col || thread?.opened_for?.some((w) => w.wish === parent.wish))
					? parent.wish
					: id;
			if (target !== id && !item) item = id + ':ask';
			this.open.add('w:' + col + '|' + target);
		}
		this.highlight = null;
		await tick();
		if (navigation !== this.#navigation) return false;
		const pane = document.querySelector('[data-column="' + CSS.escape(col) + '"]');
		const key = CSS.escape(item ?? id);
		const row =
			pane?.querySelector(
				item
					? '[data-item="' + key + '"]'
					: wish
						? '.outline-wish[data-wish="' + key + '"]'
						: '[data-letter="' + key + '"]'
			) ?? (wish ? pane?.querySelector('.outline-wish[data-wish="' + CSS.escape(id) + '"]') : null);
		if (!row) return true;
		const outline = row.closest<HTMLDetailsElement>('details.sheet-outline');
		if (outline) outline.open = true;
		if (letter) {
			this.select(id, col);
			this.open.add('l:' + id);
			await tick();
			if (navigation !== this.#navigation) return false;
		}
		this.highlight = (row as HTMLElement).dataset.item ?? id;
		row.scrollIntoView({ block: align, inline: 'nearest', behavior: 'instant' });
		setTimeout(() => {
			if (navigation === this.#navigation) this.highlight = null;
		}, 1800);
		return true;
	}
	// The beads part for a press, a landing or a keystroke, which nobody else awaits. Its rejection ends here: the
	// page's leave signal cancels reads still in flight, and an unhandled AbortError is a pageerror (webkit-ci).
	wantBeads(): Promise<void> {
		return this.store.loadBeads().then(
			(x) => void (this.beads ??= x),
			(e) => {
				if (!cancelled(e)) this.error = String(e);
			}
		);
	}
	select(id: string | null, col: string | null = null) {
		this.sel = id;
		this.selCol = id ? col : null;
		if (id && !this.store.beads) void this.wantBeads();
	}
	// Thread chain roots plus the beads part, so a press draws the chain before the 1 MB part lands.
	merged = $derived.by((): Beads | null => {
		void this.model;
		const chain: Beads = {};
		for (const p of this.store.threads.values()) Object.assign(chain, p.chain || {});
		if (!this.beads && !Object.keys(chain).length) return null;
		return { ...chain, ...(this.beads || {}) };
	});
	// What the selection links to; the item alone until the beads are in.
	// The same set again keeps its identity, so a sync that moves nothing near the item re-runs no card.
	// eslint-disable-next-line svelte/prefer-svelte-reactivity -- the last answer, not state
	#linked: ReadonlySet<string> = new Set();
	linked = $derived.by<ReadonlySet<string>>(() => {
		const n = panelIds(this.merged || {}, this.sel),
			o = this.#linked;
		if (n.size === o.size && [...n].every((x) => o.has(x))) return o;
		return (this.#linked = n);
	});
	isSel(id: string, col: string) {
		return this.sel === id && this.selCol === col;
	}
	// The composer's &refs, checked against the beads as he types; an unknown one is named before it goes.
	refs = $derived.by(() =>
		refTokens(this.draft).map((t) => ({
			t,
			id: this.merged ? resolveRef(this.merged, this.model, t) : null
		}))
	);
	// Keystrokes update browser storage. The connector sees one revision at a pause or a deliberate save.
	keep() {
		if (this.demo) return;
		try {
			localStorage.setItem(
				DRAFTS_KEY,
				JSON.stringify({
					items: this.draftItems.filter((d) => !this.outbox.some((q) => q.id === d.id)),
					closed: this.closedDrafts,
					editor:
						!this.#firstAsk &&
						(this.draft ||
							this.answering ||
							(this.deskMode && (this.about || this.draftThread)) ||
							this.reference) &&
						!this.outbox.some((q) => q.id === this.draftId)
							? {
									id: this.draftId,
									thread: this.draftThread,
									desk: this.deskContext,
									body: this.draft,
									armed: this.armed,
									delivery_id: this.armedDelivery,
									answering: this.answering
								}
							: undefined
				})
			);
		} catch {
			/* Storage can be unavailable; keep the draft in this page. */
		}
	}
	typeDraft(body: string, screen?: string) {
		const queued = this.outbox.find((q) => q.id === this.draftId);
		if (queued && body !== queued.body) {
			this.draftId = undefined;
			this.#releaseContext(queued);
			this.attached = this.attached.filter((a) => !queued.files.some((f) => f.id === a.id));
			this.sendError = '';
		}
		if (this.draftNote === ASIDE_SENT) this.draftNote = '';
		this.#typedAt = Date.now();
		if (this.#firstAsk) {
			const edited = updateFirstAsk(this.#firstAsk, body);
			this.#firstAsk = edited.body.trim() ? edited : undefined;
			this.draft = edited.body;
			return;
		}
		this.draft = body;
		this.draftThread ??= screen ?? 'inbox';
		this.keep();
		clearTimeout(this.#draftTimer);
		this.#draftTimer = setTimeout(() => void this.saveDraft(), DRAFT_PAUSE_MS);
	}
	#putDraft(row: LocalDraft) {
		this.draftItems = [...this.draftItems.filter((d) => d.id !== row.id), row];
		this.keep();
	}
	async #queueDraft(row: LocalDraft) {
		if (this.demo) {
			this.#putDraft({ ...row, queued: true });
			return;
		}
		const key = row.id + ':' + row.rev;
		if (row.queued || this.#draftPosts.has(key)) return;
		this.#draftPosts.add(key);
		try {
			await postDraft(row);
			const current = this.draftItems.find((d) => d.id === row.id);
			if (current?.rev === row.rev) this.#putDraft({ ...current, queued: true });
			if (this.draftNote !== ASIDE_SENT && this.draftItems.every((d) => d.queued))
				this.draftNote = '';
		} catch (error) {
			if (cancelled(error)) return;
			if (!this.draftItems.some((d) => d.id === row.id)) return;
			traceSend('drafts');
			this.draftNote = 'drafts kept on this device; saving them again shortly';
			clearTimeout(this.#draftRetry);
			this.#draftRetry = setTimeout(() => {
				for (const d of this.draftItems) if (!d.queued) void this.#queueDraft(d);
			}, 10_000);
		} finally {
			this.#draftPosts.delete(key);
		}
	}
	reconcileDrafts() {
		const model = this.model;
		if (!model) return;
		const closed = new SvelteSet(model.closed_drafts ?? []);
		const local = this.draftItems.filter((d) => !closed.has(d.id));
		this.closedDrafts = this.closedDrafts.filter((id) => !closed.has(id));
		const hidden = new SvelteSet(this.closedDrafts);
		const rows = new SvelteMap(local.map((d) => [d.id, d]));
		for (const remote of model.drafts ?? []) {
			if (hidden.has(remote.id)) continue;
			const held = rows.get(remote.id);
			if (!held || remote.rev > held.rev) {
				rows.set(remote.id, { ...remote, queued: true });
				if (
					this.draftId === remote.id &&
					(!held || this.draft === held.body) &&
					(this.draftThread ?? CHAT) === remote.thread &&
					sameDesk(this.deskContext, remote.desk)
				)
					this.draft = remote.body;
			} else if (remote.rev === held.rev) {
				const same =
					held.body === remote.body &&
					held.thread === remote.thread &&
					sameDesk(held.desk, remote.desk);
				rows.set(held.id, {
					...held,
					comments: remote.comments,
					queued: same,
					rev: held.rev + Number(!same)
				});
			}
		}
		this.draftItems = [...rows.values()];
		if (!this.sendingMessage && this.draftId && closed.has(this.draftId)) this.clearDraft();
		this.keep();
		const first = !this.#reconciled;
		this.#reconciled = true;
		for (const row of this.draftItems) {
			const previous = local.find((d) => d.id === row.id);
			if (first || previous?.rev !== row.rev) void this.#queueDraft(row);
		}
	}
	async saveDraft(clear = false) {
		if (this.#firstAsk) return;
		if (clear && this.deskMode && this.attached.length) {
			this.sendError = 'Remove attached files before stashing this draft.';
			return;
		}
		clearTimeout(this.#draftTimer);
		const body = this.draft.replace(/\n+$/, '');
		if (this.enqueuing || this.outbox.some((q) => q.id === this.draftId)) return;
		if (!body.trim()) {
			if (clear) this.clearDraft(true);
			return;
		}
		const id = this.draftId ?? crypto.randomUUID();
		const thread = this.draftThread ?? 'inbox';
		const previous = this.draftItems.find((d) => d.id === id);
		this.draftId = id;
		this.draftThread = thread;
		const row =
			previous?.body === body &&
			previous.thread === thread &&
			sameDesk(previous.desk, this.deskContext)
				? previous
				: {
						id,
						thread,
						body,
						rev: (previous?.rev ?? 0) + 1,
						// eslint-disable-next-line svelte/prefer-svelte-reactivity -- an immutable timestamp
						at: new Date().toISOString(),
						desk: this.deskContext,
						comments: previous?.comments
					};
		this.#putDraft(row);
		if (clear) this.clearDraft(true);
		await this.#queueDraft(row);
	}
	clearDraft(keepRecipient = false) {
		if (this.#firstAsk) updateFirstAsk(this.#firstAsk, '');
		this.#firstAsk = undefined;
		clearTimeout(this.#draftTimer);
		this.draft = '';
		this.draftId = undefined;
		if (!keepRecipient || !this.deskMode) this.draftThread = undefined;
		this.reference = undefined;
		this.proposed = undefined;
		this.armed = null;
		this.armedDelivery = undefined;
		this.answering = null;
		this.replying = null;
		this.keep();
	}
	pickDraft(row: Draft) {
		if (row.id === this.draftId || (this.deskMode && !this.#canSwitch())) return;
		void this.saveDraft();
		this.clearDraft();
		this.draftId = row.id;
		this.draftThread = row.thread;
		this.draft = row.body;
		this.#restoreDesk(row.desk);
		this.focusAsk++;
		this.keep();
	}
	async dropDraft(id: string) {
		if (this.enqueuing) return;
		try {
			if (!this.demo) await postDraft({ id, drop: true });
			this.closeDraft(id);
			if (this.draftId === id) this.clearDraft();
		} catch (error) {
			if (!cancelled(error)) this.draftNote = 'not dropped: no answer from brnrd; try again';
		}
	}
	closeDraft(id: string) {
		this.closedDrafts = [...this.closedDrafts, id];
		this.draftItems = this.draftItems.filter((d) => d.id !== id);
		if (this.draftNote !== ASIDE_SENT && this.draftItems.every((d) => d.queued))
			this.draftNote = '';
		this.keep();
	}
	startPhoneAnswer(wish: string) {
		if (this.phone && this.inspected) {
			this.inspected = null;
			this.selected = null;
		}
		this.fresh = null;
		this.startAnswer(wish);
		// Focus within the tap so mobile Safari can open the keyboard.
		document.querySelector<HTMLTextAreaElement>('#compose #say')?.focus();
	}
	// What a message is about (board-lens, his rules 1 and 2): one write box, always to brnrd, and a dot on the thing
	// it answers: a message of mine (`replying`), an ask (`answering`), a delivery to correct (`armed`), or a thread
	// (`draftThread`). One dot at a time; the newest press takes it. The text in the box stays where it is.
	// `from`: the thread the message lives in ('inbox' for a chat message); the letter goes there, as before.
	startReply(l: Pick<Letter, 'id' | 'body'>, from: string = CHAT) {
		if (this.enqueuing) return;
		if (this.deskMode) {
			this.#propose(from, {
				replying: {
					id: l.id,
					line: String(l.body ?? '')
						.trim()
						.slice(0, 512)
				}
			});
			return;
		}
		this.#about(from);
		this.replying = {
			id: l.id,
			line: String(l.body ?? '')
				.replace(/\s+/g, ' ')
				.trim()
		};
		this.#focusBox();
	}
	// The dot on a thread's title: what he writes next is about that thread and goes there.
	// One press on a body choice: send the loom's own wake word to that thread. The loom acts on it
	// whether a body is live, parked or none is awake, so a stuck body moves without needing to speak.
	async switchBody(thread: string, choice: string) {
		if (this.demo) return;
		this.sendError = '';
		this.enqueuing = true;
		try {
			await this.post(`/wake ${choice}`, { thread });
		} catch (e) {
			this.sendError = e instanceof Error ? e.message : 'not switched';
		} finally {
			this.enqueuing = false;
		}
	}
	talkAbout(thread: string) {
		if (this.enqueuing) return;
		this.#about(thread);
		this.#focusBox();
	}
	// x on the box's edge, or Esc: the dot goes, the text stays, and the box is the conversation's again.
	dropAbout() {
		this.replying = null;
		this.answering = null;
		this.armed = null;
		this.armedDelivery = undefined;
		this.reference = undefined;
		this.proposed = undefined;
		if (!this.deskMode) this.draftThread = 'inbox';
		this.keep();
	}
	get about() {
		return !!(
			this.reference ||
			this.replying ||
			this.answering ||
			this.armed ||
			(!this.deskMode && this.draftThread && this.draftThread !== 'inbox')
		);
	}
	// the dot's colour: the thread the letter goes to, the conversation's when it goes there
	get aboutColour() {
		return threadColour(this.draftThread ?? 'inbox');
	}
	cancelReply() {
		this.dropAbout();
	}
	// The letter an ask was asked in (its ledger id), from the calls the board holds; absent when none names it.
	askLetter(wish: string): string | undefined {
		return allCalls(this.model?.threads ?? []).find((c) => c.kind === 'ask' && c.wish === wish)
			?.letter;
	}
	startAnswer(wish: string) {
		if (this.deskMode)
			return this.replyToAsk(this.model?.wishes.find((w) => w.wish === wish)?.thread ?? CHAT, wish);
		this.#about(this.onScreen ?? undefined);
		this.answering = wish;
		this.focusAsk++;
		this.keep();
	}
	// An answer or a correction goes where it went before the box stopped following the screen: the thread on the
	// screen, else the conversation (its wish and verdict route it either way).
	#about(thread: string | undefined) {
		this.replying = null;
		this.answering = null;
		this.armed = null;
		this.armedDelivery = undefined;
		this.draftThread = thread ?? 'inbox';
		this.keep();
	}
	#focusBox() {
		this.focusAsk++;
		// Focus within the press so mobile Safari can open the keyboard. One box on the screen, always this one.
		if (typeof document !== 'undefined')
			document.querySelector<HTMLTextAreaElement>('#compose #say')?.focus();
	}
	attach(files: Iterable<File>, pasted = false) {
		if (this.demo) return;
		const next = [...this.attached];
		this.fileNote = '';
		for (const picked of files) {
			const file = pasted ? new File([picked], pastedName(picked), { type: picked.type }) : picked;
			const big = tooBig(file);
			if (big) {
				this.fileNote = big;
				continue;
			}
			if (next.length >= FILES_MAX) {
				this.fileNote = `at most ${FILES_MAX} files on one message`;
				break;
			}
			next.push({ id: crypto.randomUUID(), file, url: URL.createObjectURL(file) });
		}
		this.attached = next;
	}
	unattach(id: string) {
		const gone = this.attached.find((a) => a.id === id);
		if (gone) URL.revokeObjectURL(gone.url);
		this.fileNote = '';
		this.attached = this.attached.filter((a) => a.id !== id);
	}
	demoResult = $state<string | null>(null);

	#postDemo(
		body: string,
		extra: {
			desk?: DeskContext;
			wish?: string;
			verdict?: string;
			delivery_id?: string;
			thread?: string;
			re?: string;
			ask_action?: AskAction;
		}
	) {
		const call = allCalls(this.model?.threads ?? []).find(
			(row) => row.wish === extra.wish && !row.closed
		);
		const ask = call?.kind === 'ask';
		if (extra.ask_action === 'later') return {};
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- immutable send timestamp
		const at = new Date().toISOString();
		const id = 'letter:demo:' + crypto.randomUUID();
		const thread =
			extra.thread ?? this.model?.wishes.find((w) => w.wish === extra.wish)?.thread ?? 'inbox';
		const threads = thread === 'inbox' ? ['inbox'] : ['inbox', thread];
		const verdict = ask ? 'answered' : extra.verdict;
		const re = extra.re ?? (ask ? call.letter : undefined);
		if (extra.wish && verdict) {
			const state = ask ? 'answered' : verdict === 'correct' ? 'granting' : 'accepted';
			const home = this.model?.wishes.find((wish) => wish.wish === extra.wish)?.thread;
			const close = (row: Call) =>
				row.wish === extra.wish && !row.closed
					? { ...row, closed: { verdict, letter: id, at } }
					: row;
			for (const [key, part] of this.store.threads) {
				const changedWish = part.wishes.some((wish) => wish.wish === extra.wish);
				const changedCall = part.board?.calls?.some(
					(row) => row.wish === extra.wish && !row.closed
				);
				if (!changedWish && !changedCall) continue;
				this.store.threads.set(key, {
					...part,
					...(!ask &&
						key === home && {
							status: state === 'accepted' ? 'settled' : 'open',
							row: part.row?.map(([wish, mark]) => [wish, wish === extra.wish ? 'agreed' : mark]),
							strands: state === 'granting' ? [{ id: 's-demo-revision', state: 'working' }] : []
						}),
					wishes: part.wishes.map((wish) =>
						wish.wish === extra.wish
							? {
									...wish,
									state,
									verdict: { as: verdict, at, delivery_id: extra.delivery_id, id },
									stamps: [...wish.stamps, { stamp: state, at }]
								}
							: wish
					),
					board: part.board && {
						...part.board,
						...(changedWish &&
							!ask && {
								state: verdict === 'correct' ? ('seated' as const) : ('settled' as const)
							}),
						calls: part.board.calls?.map(close)
					}
				});
			}
			this.model = this.store.model();
		}
		this.pending = [
			...this.pending,
			{
				id,
				at,
				from: 'person:demo',
				person: true,
				body,
				re,
				threads,
				wish: extra.wish,
				verdict,
				desk: extra.desk,
				delivery_id: extra.delivery_id
			},
			{
				id: id + '/reply',
				at,
				from: 'demo-resident',
				re: id,
				threads,
				body: 'This is a demo. Your message stayed on this device.'
			}
		];
		if (this.fresh === extra.wish) this.fresh = null;
		return { id, thread };
	}

	async post(
		body: string,
		extra: {
			desk?: DeskContext;
			wish?: string;
			verdict?: string;
			delivery_id?: string;
			thread?: string;
			from_draft?: string;
			pressed_at?: string;
			aside?: boolean;
			ask_action?: AskAction;
			ask_request?: string;
			files?: string[];
			re?: string;
		},
		owner?: string,
		typedBy = this.typedBy
	) {
		if (this.demo) return this.#postDemo(body, extra);
		let r: Response;
		const { pressed_at, ...fields } = extra;
		// Only draft-backed sends can safely repeat after an ambiguous acknowledgement.
		const retryable = !!(owner && extra.from_draft);
		try {
			r = await fetch(`${BASE}/letters`, {
				method: 'POST',
				signal: retryable ? AbortSignal.timeout(CONFIRM_TIMEOUT_MS) : undefined,
				headers: {
					'Content-Type': 'application/json',
					...(owner ? { 'X-Outbox-Account': owner } : {}),
					...(pressed_at ? { 'X-Pressed-At': pressed_at } : {})
				},
				body: JSON.stringify({ body, ...fields, typed_by: typedBy || undefined })
			});
		} catch (e) {
			if (cancelled(e)) throw e;
			throw new Unsent(noAnswer());
		}
		if (GATEWAY.has(r.status)) throw new Unsent(noAnswer());
		const j = await r.json().catch(() => ({}));
		// A truncated body (including timeout after headers) is not confirmation.
		if (retryable && r.ok && (typeof j?.id !== 'string' || !j.id)) throw new Unsent(noAnswer());
		if (r.status === 402) this.onRefused?.();
		if (!r.ok)
			throw new Refused(
				plainRefusal(
					'not sent: ' + (j.error || j.detail || 'brnrd refused this message. Try again.')
				),
				r.status === 410 ||
					(r.status === 400 && j.error === 'a file is gone from the board: attach it again'),
				[401, 402, 403, 429].includes(r.status)
			);
		// An aside lands in a thread the loom names as it takes the letter: no pending copy in the conversation.
		if (extra.aside || extra.ask_action) return j;
		this.pending = [
			...this.pending.filter((l) => l.id !== j.id),
			{
				id: j.id,
				// eslint-disable-next-line svelte/prefer-svelte-reactivity -- a local, not state
				at: new Date().toISOString(),
				from: 'person:' + (this.model?.person || ''),
				to: 'thread:' + j.thread,
				threads: [j.thread],
				person: true,
				body,
				pendingNote: true,
				...(j.machine && !j.machine.online ? { away: j.machine.last_seen_at || '' } : {}),
				typed_by: this.typedBy || undefined,
				...extra
			}
		];
		return j;
	}
	// The durable queue owns delivery. The editor mirrors its current press until acknowledgment;
	// typing detaches a new draft, so a second offline press never replaces the first.
	outbox = $state<Queued[]>([]);
	outboxFailures = new SvelteMap<string, string>();
	#owner = '';
	#draining = false;
	#outboxAttempt = 0;
	activeSend = $state('');
	#outboxTimer: ReturnType<typeof setTimeout> | undefined;
	#resuming: Promise<void> | null = null;
	resumeOutbox() {
		return (this.#resuming ??= this.#resumeOutbox().finally(() => {
			this.#resuming = null;
		}));
	}
	#retryOutbox() {
		clearTimeout(this.#outboxTimer);
		this.#outboxTimer = setTimeout(() => void this.resumeOutbox(), retryIn(this.#outboxAttempt++));
	}
	#mirror(q: Queued) {
		return this.draftId === q.id && this.draft === q.body;
	}
	// What a queued message answers went with it (it holds its own copy): the next one does not carry it.
	#releaseContext({ extra: { wish, re } }: Queued) {
		if (this.replying && (this.replying.id === re || this.replying.id === wish))
			this.replying = null;
		if (!wish) return;
		if (this.answering === wish) this.answering = null;
		if (this.armed === wish) {
			this.armed = null;
			this.armedDelivery = undefined;
		}
	}
	#sendingState() {
		this.sendingMessage = this.enqueuing || this.outbox.some((q) => !q.held);
	}
	#restoreEditor() {
		if (this.deskMode || this.draft || this.attached.length) return;
		const q = this.outbox.findLast((entry) => !isChatQueued(entry));
		if (!q) return;
		this.draftId = q.id;
		this.draft = q.body;
		this.draftThread = q.extra.thread;
		this.attached = q.files.map((f) => {
			const file = new File([f.bytes], f.name, { type: f.type });
			return { id: f.id, file, url: URL.createObjectURL(file) };
		});
		if (q.held) this.sendError = q.held;
		this.keep();
	}
	async #finishQueued(q: Queued) {
		this.outboxFailures.delete(q.id);
		const mirrored = this.#mirror(q);
		await removeQueued(q.owner, q.id);
		this.outbox = this.outbox.filter((x) => x.id !== q.id);
		this.closeDraft(q.id);
		if (mirrored) {
			this.clearDraft(true);
			this.sendError = '';
			this.attached = this.attached.filter((a) => !q.files.some((f) => f.id === a.id));
		}
		this.#sendingState();
		this.keep();
	}
	async #resumeOutbox() {
		try {
			const r = await fetch(`${BASE}/send-owner`, {
				cache: 'no-store',
				signal: AbortSignal.timeout(OWNER_TIMEOUT_MS)
			});
			if (r.status === 401 || r.status === 403) {
				keepOwner('');
				this.#owner = '';
				this.outbox = [];
				this.pending = [];
				this.#sendingState();
				return;
			}
			if (!r.ok) throw new Unsent(noAnswer());
			const { owner } = await r.json();
			if (typeof owner !== 'string' || !owner) throw new Unsent(noAnswer());
			if (this.#owner && this.#owner !== owner) {
				this.outbox = [];
				this.pending = [];
			}
			this.#owner = owner;
			keepOwner(owner);
			clearTimeout(this.#outboxTimer);
			void flushTrace();
			this.outbox = await readQueued(owner);
			for (const q of [...this.outbox])
				if (this.model?.closed_drafts?.includes(q.id)) await this.#finishQueued(q);
			this.#restoreEditor();
			this.#sendingState();
			void this.#drainOutbox();
		} catch {
			if (this.outbox.length) this.#retryOutbox();
		}
	}
	async retryQueued(id: string) {
		if (this.activeSend === id) return;
		try {
			await navigator.locks.request('board.outbox:' + this.#owner, async () => {
				const q = (await readQueued(this.#owner)).find((entry) => entry.id === id);
				if (q?.held) await keepQueued({ ...q, held: undefined, renewedFiles: false });
			});
			await this.resumeOutbox();
		} catch {
			this.sendError = 'not retried: device storage refused the change';
		}
	}
	async dropQueued(id: string) {
		if (this.activeSend === id) return;
		try {
			await navigator.locks.request('board.outbox:' + this.#owner, async () => {
				const q = this.outbox.find((x) => x.id === id);
				if (q) await this.#finishQueued(q);
				this.outbox = await readQueued(this.#owner);
			});
			this.#sendingState();
			void this.#drainOutbox();
		} catch {
			this.sendError = 'not dropped: device storage refused the change';
		}
	}
	async #drainOutbox() {
		if (this.#draining || !this.outbox.length) return;
		this.#draining = true;
		try {
			await navigator.locks.request('board.outbox:' + this.#owner, async () => {
				this.outbox = await readQueued(this.#owner);
				await this.#drainLocked();
			});
		} catch {
			this.sendError = 'not sent: cannot read or coordinate device outbox; messages stay kept';
		} finally {
			this.#draining = false;
			this.activeSend = '';
			this.#sendingState();
		}
	}
	async #drainLocked() {
		while (this.outbox.length) {
			const q = this.outbox.find((entry) => !entry.held || entry.blocksQueue);
			if (!q || q.held) break;
			let step: 'owner' | 'files' | 'letters' = 'owner';
			try {
				this.activeSend = q.id;
				if (this.model?.closed_drafts?.includes(q.id)) {
					await this.#finishQueued(q);
					continue;
				}
				const identity = await fetch(`${BASE}/send-owner`, {
					cache: 'no-store',
					signal: AbortSignal.timeout(OWNER_TIMEOUT_MS)
				});
				if (identity.status === 401 || identity.status === 403) keepOwner('');
				if (!identity.ok) throw new Unsent(noAnswer());
				const verified = (await identity.json())?.owner;
				if (typeof verified !== 'string' || !verified) throw new Unsent(noAnswer());
				if (verified !== q.owner) {
					keepOwner('');
					this.outbox = [];
					this.pending = [];
					this.#owner = '';
					break;
				}
				step = q.files.length ? 'files' : 'letters';
				for (const f of q.files)
					if (!f.token) {
						const file = new File([f.bytes], f.name, { type: f.type });
						f.token = await putFile(
							BASE,
							file,
							(url, init) =>
								fetch(url, { ...init, headers: { ...init?.headers, 'X-Outbox-Account': q.owner } }),
							async () => {
								throw new Unsent(noAnswer());
							}
						).catch((error) => {
							if (error instanceof Unsent) throw error;
							throw new Refused((error as Error).message);
						});
						await keepQueued($state.snapshot(q));
					}
				step = 'letters';
				const tokens = q.files.map((f) => f.token!);
				const sent = await this.post(
					q.body,
					{ ...q.extra, pressed_at: q.at, ...(tokens.length ? { files: tokens } : {}) },
					q.owner,
					q.typedBy ?? ''
				);
				if (sent.id && q.files.length)
					this.sentFiles.set(
						sent.id,
						q.files.map((f) => ({
							url: URL.createObjectURL(new Blob([f.bytes], { type: f.type })),
							name: f.name,
							image: f.type.startsWith('image/')
						}))
					);
				this.pending = this.pending.map((l) => (l.id === sent.id ? { ...l, pressed_at: q.at } : l));
				await this.#finishQueued(q);
				if (q.extra.aside && !this.draft) this.draftNote = ASIDE_SENT;
				if (!q.extra.aside) void this.#showSent(sent.thread ?? q.extra.thread ?? 'inbox', sent.id);
				this.outbox = await readQueued(q.owner);
				void flushTrace();
				this.#outboxAttempt = 0;
			} catch (e) {
				if (!this.outbox.some((x) => x.id === q.id)) break;
				if (e instanceof Refused && e.filesGone && q.files.length) {
					for (const f of q.files) delete f.token;
					if (!q.renewedFiles) {
						q.renewedFiles = true;
						await keepQueued($state.snapshot(q));
						continue;
					}
				}
				if (e instanceof Refused) {
					q.held = e.message;
					// Account and rate refusals apply to the following letters as well.
					q.blocksQueue = e.blocksQueue;
					await keepQueued($state.snapshot(q));
					this.outbox = this.outbox.map((x) =>
						x.id === q.id ? { ...x, held: q.held, blocksQueue: q.blocksQueue } : x
					);
					if (this.#mirror(q)) this.sendError = e.message;
					continue;
				}
				traceSend(step, this.#outboxAttempt);
				const status = offline()
					? 'offline: not sent yet, trying again'
					: 'not sent yet, trying again';
				this.outboxFailures.set(q.id, status);
				if (this.#mirror(q)) this.sendError = status;
				this.#retryOutbox();
				break;
			} finally {
				this.activeSend = '';
			}
		}
	}
	// Keep the letter in the device queue. A quota refusal is often the held board filling the browser store: drop
	// its oldest records, then retry the queue write once.
	async #keep(q: Queued) {
		try {
			await keepQueued(q);
		} catch (e) {
			if ((e as Error)?.name !== 'QuotaExceededError') throw e;
			await evictOldest().catch(() => 0);
			await keepQueued(q);
		}
	}
	// The steps #drainOutbox takes for one letter — verify the account, upload its files, post it — with no queue
	// and no stored copy, for a phone whose storage refuses the letter. The server folds a repeat by from_draft and
	// body; the queue entry is dropped first anyway when one was committed before the queue write threw.
	#direct(q: Queued) {
		return removeQueued(q.owner, q.id)
			.catch(() => undefined)
			.then(() =>
				directSend(q, {
					base: BASE,
					fetch: (...args) => fetch(...args),
					upload: (file, owner) => this.#upload(file, owner),
					post: (item, tokens) =>
						this.post(
							item.body,
							{
								...item.extra,
								pressed_at: item.at,
								...(tokens.length ? { files: tokens } : {})
							},
							item.owner,
							item.typedBy ?? ''
						),
					offline
				})
			);
	}
	#upload(file: File, owner: string) {
		return putFile(
			BASE,
			file,
			(url, init) =>
				fetch(url, { ...init, headers: { ...init?.headers, 'X-Outbox-Account': owner } }),
			async () => {
				throw new Error(offline() ? 'offline' : 'no answer from brnrd');
			}
		);
	}
	// A letter sent directly, the device holding no copy: what #drainLocked and #finishQueued do for a queued one,
	// then a quiet note that there is no offline copy of it.
	#settleDirect(q: Queued, sent: Delivered) {
		const mirrored = this.#mirror(q);
		if (sent.id && q.files.length)
			this.sentFiles.set(
				sent.id,
				q.files.map((f) => ({
					url: URL.createObjectURL(new Blob([f.bytes], { type: f.type })),
					name: f.name,
					image: f.type.startsWith('image/')
				}))
			);
		this.pending = this.pending.map((l) => (l.id === sent.id ? { ...l, pressed_at: q.at } : l));
		this.closeDraft(q.id);
		this.force = false;
		this.draftItems = this.draftItems.filter((d) => d.id !== q.id);
		if (mirrored) {
			this.clearDraft(true);
			this.sendError = '';
			this.attached = this.attached.filter((a) => !q.files.some((f) => f.id === a.id));
			this.draftNote = q.extra.aside ? ASIDE_SENT : 'sent without an offline copy';
		} else {
			if (this.draftId === q.id) {
				this.draftId = undefined;
				this.#releaseContext(q);
				this.attached = this.attached.filter((a) => !q.files.some((f) => f.id === a.id));
			}
			if (q.extra.aside && !this.draft) this.draftNote = ASIDE_SENT;
		}
		this.#sendingState();
		this.keep();
		if (!q.extra.aside) void this.#showSent(sent.thread ?? q.extra.thread ?? 'inbox', sent.id);
		return true;
	}
	async send(screen?: string, o?: { aside?: boolean; chatBubble?: boolean }) {
		const firstAsk = this.#firstAsk;
		const body = this.draft,
			files = this.attached;
		if ((!body.trim() && !files.length) || this.enqueuing || this.proposed) return;
		const destination = this.draftThread ?? screen;
		if (
			!o?.aside &&
			destination &&
			destination !== CHAT &&
			!this.model?.threads.some((t) => t.id === destination)
		) {
			this.sendError = 'Thread unavailable. Your draft is kept.';
			return;
		}
		const desk = this.deskContext;
		if (this.demo) {
			const on = destination;
			const ask = allCalls(this.model?.threads ?? []).find(
				(call) =>
					call.kind === 'ask' &&
					(call.wish === this.answering ||
						(!desk && !!call.letter && call.letter === this.replying?.id))
			);
			const verdict = ask ? { wish: ask.wish, verdict: 'answered' } : armedVerdict(this.armed);
			const sent = await this.post(body, {
				desk,
				...verdict,
				delivery_id: this.armedDelivery,
				thread: on,
				re: this.replying?.id ?? ask?.letter
			});
			if (this.draftId) this.closeDraft(this.draftId);
			this.clearDraft();
			await this.#showSent('inbox', sent.id);
			return;
		}
		const previous = this.outbox.find((q) => q.id === this.draftId);
		if (previous && !previous.held) return;
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- immutable press timestamp
		const at = new Date().toISOString();
		const id = (this.draftId ??= crypto.randomUUID()),
			aside = !!o?.aside;
		const answer = this.answering,
			armed = this.armed,
			oldThread = this.draftThread;
		const replyWish = this.replying?.id.startsWith('w-') ? this.replying.id : undefined;
		const on = oldThread ?? screen,
			// An answer to an ask replies to the letter that asked it, so the loom binds it as a reply and the chat
			// quotes the question; else the message of mine a swipe picked.
			re = (answer && this.askLetter(answer)) || (replyWish ? undefined : this.replying?.id),
			delivery_id = this.armedDelivery;
		const verdict = aside ? {} : answer ? { wish: answer, verdict: 'agree' } : armedVerdict(armed);
		const thread = on && on !== CHAT ? on : undefined;
		this.enqueuing = true;
		this.sendingMessage = true;
		this.sendError = '';
		try {
			const refs = refTokens(body);
			if (refs.length) {
				this.beads = this.store.beads ?? (await this.store.loadBeads());
				const miss = refs.filter((token) => !resolveRef(this.merged ?? {}, this.model, token));
				if (miss.length && !(this.force && this.draft === body)) {
					this.force = this.draft === body;
					this.sendError = `no ${miss.map((t) => '&' + t).join(', ')} in the ledger: send again to send it unlinked (the loom tells the thread)`;
					return;
				}
			}
			if (!this.#owner) await this.resumeOutbox();
			if (!this.#owner && keptOwner()) {
				this.#owner = keptOwner();
				this.outbox = await readQueued(this.#owner).catch(() => []);
			}
			if (!this.#owner)
				throw new Error('not queued: reconnect once to verify your account; message stays here');
			const q: Queued = previous
				? { ...$state.snapshot(previous), held: undefined, renewedFiles: false }
				: {
						id,
						owner: this.#owner,
						chatBubble: o?.chatBubble,
						body,
						at,
						typedBy: this.typedBy,
						files: await Promise.all(
							files.map(async (a) => ({
								id: a.id,
								name: a.file.name,
								type: a.file.type,
								bytes: await a.file.arrayBuffer().catch(() => a.file),
								...(a.token ? { token: a.token } : {})
							}))
						),
						extra: {
							from_draft: id,
							...(!aside && desk && { desk }),
							...(aside
								? { aside }
								: {
										...verdict,
										thread,
										delivery_id: !answer && verdict.wish ? delivery_id : undefined,
										...(re ? { re } : {}),
										...(replyWish ? { wish: replyWish } : {})
									})
						}
					};
			// A phone that refuses to keep an offline copy still sends: the letter goes out directly, once.
			const kept = await keepOrSend(
				q,
				(item) => this.#keep(item),
				(item) => this.#direct(item)
			);
			if (firstAsk) {
				if (this.#firstAsk) updateFirstAsk(this.#firstAsk, '');
				this.#firstAsk = undefined;
			}
			if (!kept.queued) return this.#settleDirect(q, kept.sent);
			this.outbox = [...this.outbox.filter((x) => x.id !== q.id), q];
			this.force = false;
			this.draftItems = this.draftItems.filter((d) => d.id !== id);
			if ((q.extra.desk || isChatQueued(q)) && this.#mirror(q)) {
				this.clearDraft(true);
				this.attached = this.attached.filter((a) => !files.includes(a));
			} else if (this.draftId === id && this.draft !== body) {
				this.draftId = undefined;
				this.#releaseContext(q);
				this.attached = this.attached.filter((a) => !files.includes(a));
			}
			this.keep();
			void this.#drainOutbox();
			return true;
		} catch (e) {
			if (!cancelled(e)) this.sendError = (e as Error).message;
		} finally {
			this.enqueuing = false;
			this.#sendingState();
		}
	}
	// After a send the board shows where the letter went: the conversation at its newest, or the thread with the
	// letter in view when it is drawn there.
	async #showSent(col: string, id?: string) {
		if (this.deskMode) return;
		await this.go(col, { push: true });
		if (!id || col === 'inbox' || typeof document === 'undefined') return;
		await tick();
		document
			.querySelector(`[data-column="${CSS.escape(col)}"] [data-letter="${CSS.escape(id)}"]`)
			?.scrollIntoView({ block: 'end', behavior: 'instant' });
	}
	#keepAskReceipts() {
		if (this.demo) return;
		try {
			sessionStorage.setItem(ASK_RECEIPTS, JSON.stringify([...this.askReceipts]));
		} catch {
			// Storage is optional.
		}
	}
	#reconcileAsks() {
		if (!this.model || this.model.partial || (!this.askReceipts.size && !this.askErrors.size))
			return;
		const active = allCalls(this.model.threads).filter((call) => call.actionable && !call.closed);
		const pending = new SvelteSet(
			this.model.wishes.filter((w) => residentClose(w) || answeredInLetter(w)).map((w) => w.wish)
		);
		const visible = (wish: string) =>
			pending.has(wish) || active.some((call) => call.wish === wish);
		let changed = false;
		for (const [wish, receipt] of this.askReceipts) {
			if (!visible(wish) || (receipt.until && receipt.until <= Date.now()))
				changed = this.askReceipts.delete(wish) || changed;
		}
		for (const wish of this.askErrors.keys()) if (!visible(wish)) this.askErrors.delete(wish);
		if (changed) this.#keepAskReceipts();
	}
	askReceipt(wish: string): string {
		const receipt = this.askReceipts.get(wish);
		if (!receipt) return '';
		if (receipt.action === 'your-call') return 'Recommendation accepted';
		if (receipt.action === 'reopen') return 'Reopen sent to brnrd';
		if (receipt.action === 'done') return 'Done sent to brnrd';
		if (receipt.action === 'decline') return 'Declined';
		const date = new Intl.DateTimeFormat(undefined, {
			dateStyle: 'medium',
			timeZone: 'UTC'
		}).format(receipt.until);
		return 'Put off until ' + date;
	}
	async actOnAsk(wish: string, thread: string, action: AskAction, scope?: string) {
		if (this.sending.has(wish) || this.askReceipts.has(wish)) return;
		this.sending.add(wish);
		this.askErrors.delete(wish);
		const key = wish + ':' + action;
		const request = scope?.split(':').at(-1) ?? this.#askRequests.get(key) ?? crypto.randomUUID();
		this.#askRequests.set(key, request);
		try {
			const body = {
				'your-call': 'Your call. Please make the decision.',
				later: 'Ask me again in a week.',
				reopen: 'Please reopen this wish.',
				done: 'Done.',
				decline: "I'm not doing it."
			}[action];
			await this.post(body, { wish, thread, ask_action: action, ask_request: request });
			this.#askRequests.delete(key);
			if (this.fresh === wish) this.fresh = null;
			const until =
				action === 'later' ? Date.now() + WEEK_MS : action === 'done' ? Date.now() + 5000 : 0;
			const receipt = { action, until };
			this.askReceipts.set(wish, receipt);
			if (action === 'done') {
				setTimeout(() => {
					if (this.askReceipts.get(wish)?.until === until) {
						this.askReceipts.delete(wish);
						this.#keepAskReceipts();
					}
				}, 5000);
			}
			this.#keepAskReceipts();
		} catch (e) {
			if (!cancelled(e))
				this.askErrors.set(
					wish,
					e instanceof Unsent ? 'not sent: ' + e.message : (e as Error).message
				);
		} finally {
			this.sending.delete(wish);
		}
	}
	// A named reply on an ask (board-lens rule 3): its words go at once as the answer, into the ask's thread. An action
	// ask's one button is the press the loom already knows (actOnAsk done), so its presentation scope stays.
	async replyAsk(wish: string, words: string, thread?: string) {
		if (this.sending.has(wish)) return;
		this.sending.add(wish);
		this.askErrors.delete(wish);
		try {
			const on = thread && thread !== 'inbox' ? thread : undefined;
			await this.post(this.demo ? words : `${words} &${wish}`, {
				wish,
				verdict: 'agree',
				thread: on
			});
			if (this.fresh === wish) this.fresh = null;
			if (this.answering === wish) this.dropAbout();
		} catch (e) {
			if (!cancelled(e))
				this.askErrors.set(
					wish,
					e instanceof Unsent ? 'not sent: ' + e.message : (e as Error).message
				);
		} finally {
			this.sending.delete(wish);
		}
	}
	// A call's buttons: done/agree goes at once, correct arms the composer.
	async answer(wish: string, act: 'done' | 'agree' | 'correct', delivery_id?: string) {
		if (act === 'correct') {
			if (this.deskMode) {
				const dest = this.model?.wishes.find((w) => w.wish === wish)?.thread ?? CHAT;
				if (delivery_id) this.correctResult(dest, wish, delivery_id);
				else this.replyToAsk(dest, wish);
				return;
			}
			// write / correct: the dot goes on the card and nothing is pasted (his rule 2: no id in the box)
			this.#about(this.onScreen ?? undefined);
			this.armed = wish;
			this.armedDelivery = delivery_id;
			this.focusAsk++;
			this.keep();
			return;
		}
		if (this.sending.has(wish)) return;
		this.sending.add(wish);
		const { body, ...v } = verdictLetter(act, wish);
		try {
			await this.post(body, { ...v, delivery_id });
		} catch (e) {
			if (!cancelled(e))
				this.sendError = e instanceof Unsent ? 'not sent: ' + e.message : (e as Error).message;
		} finally {
			this.sending.delete(wish);
		}
	}
}

export const provide = (b: Board) => setContext(KEY, b);
export const board = () => getContext<Board>(KEY);
