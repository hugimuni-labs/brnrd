import { quotaLevel } from './quota.ts';

// The loom snapshot, v1: one JSON document the loom pushes (`PUT
// /v1/daemons/loom`) and the home board reads (`GET /v1/dashboard/loom`).
// The contract lives in the self repo (threads/inbox/loom-snapshot.md); the
// types below mirror it field for field. Whatever the loom has no value for
// it omits, so every optional field here renders as absent, never as 0.

export type StrandState =
	'working' | 'holding' | 'idle' | 'parked' | 'failed' | 'molted' | 'settled' | 'stopped';

export type Turn = 'yours' | 'mine' | 'blocked' | 'none';

export type LogKind = 'letter' | 'receipt' | 'notice';

export interface LoomPresence {
	strand?: string;
	thread?: string;
	state?: StrandState | string;
	now?: string;
	owed?: number;
	body?: string;
	since?: string;
	doing?: string;
	step?: string;
	last_body?: string;
	shell?: string;
	letters?: { id: string; filed: string; wish?: string; state?: string }[];
	letters_more?: number;
	wait?: string;
	starting?: string;
}

export interface LoomGauge {
	ai_credit_total?: number;
	window: string;
	left_pct?: number;
	resets_at?: string;
}

export interface LoomShell {
	shell: string;
	state?: string;
	gauges?: LoomGauge[];
	cores?: string[];
	// The collector's safe failure word, and why a shell has no usage readout.
	error?: string;
	reason?: string;
	// A paid tank row (the key): spent today, its daily cap when one is set, and the cap reset.
	tank?: string;
	spent_usd?: number;
	cap_usd?: number;
	resets_at?: string;
	// When the usage file was read, and the short-window pace sentence when the file has a session window.
	read_at?: string;
	pace?: string;
	// Present only when this engine's initiative share is not 100.
	initiative_share?: number;
}

/** "3.20 of 10 USD", or "3.20 USD · no cap" when no daily cap is set. */
export function keyFuelWords(spentUsd: number | undefined, capUsd: number | undefined): string {
	const spent = (spentUsd ?? 0).toFixed(2);
	if (typeof capUsd !== 'number') return `${spent} USD · no cap`;
	const cap = Number.isInteger(capUsd) ? String(capUsd) : String(Number(capUsd.toFixed(2)));
	return `${spent} of ${cap} USD`;
}

/** Percent of the daily cap spent, clamped to 0..100; null when no cap is set. */
export function keyFuelFill(
	spentUsd: number | undefined,
	capUsd: number | undefined
): number | null {
	if (typeof capUsd !== 'number') return null;
	if (capUsd <= 0) return 100;
	return Math.max(0, Math.min(100, ((spentUsd ?? 0) / capUsd) * 100));
}

export interface LoomBodies {
	default?: string;
	choices?: string[];
}

export interface LoomStrand {
	id: string;
	body?: string;
	state?: StrandState | string;
	since?: string;
}

export interface LoomDone {
	kind?: string;
	ref?: string;
	line?: string;
}

export interface LoomThread {
	id: string;
	title?: string;
	status?: string;
	turn?: Turn | string;
	blocked_on?: string;
	opened_by?: string;
	plan?: { done?: number; total?: number; next?: string };
	strands?: LoomStrand[];
	done?: LoomDone[];
	owed?: number;
	last_at?: string;
}

export interface LoomLogEntry {
	id: string;
	at?: string;
	from?: string;
	to?: string;
	thread?: string;
	kind?: LogKind | string;
	head?: string;
	ref?: string;
}

export type WishState =
	'heard' | 'read' | 'scoped' | 'granting' | 'delivered' | 'accepted' | 'dropped';

export type WishVerdict = 'agree' | 'correct';

/** One span of the asker's own words: a letter, or the part of one, the
 * wish was heard in. */
export interface LoomWishSay {
	id: string;
	from?: string;
	at?: string;
	head?: string;
}

export interface LoomWishResult {
	kind?: 'pr' | 'ui' | string;
	ref?: string;
	line?: string;
	delivered?: boolean;
	at?: string;
}

/** A wish, as the ledger keeps it (wish, wish.read, wish.result,
 * wish.verdict). `from: 'resident'` is brnrd asking the person; origin
 * 'derived' means brnrd inferred it, so `line` is its reading, not his words.
 * `answer` is his latest tap on the board that no newer wish fact reflects. */
export interface LoomWish {
	id: string;
	thread?: string;
	from?: 'person' | 'resident' | string;
	line?: string;
	state?: WishState | string;
	origin?: 'said' | 'derived' | string;
	at?: string;
	says?: LoomWishSay[];
	reading?: string;
	/** An ask's recommendation: the asker's proposal, not the person's answer. */
	rec?: string;
	results?: LoomWishResult[];
	verdict?: { as?: 'accepted' | 'dropped' | string; evidence?: string; at?: string };
	answer?: { verdict?: WishVerdict | string; at?: string; head?: string };
}

export interface LoomSnapshot {
	v: 1;
	at?: string;
	/** Seconds since the server stored this snapshot (the endpoint adds it). */
	stale_s?: number;
	presence?: LoomPresence;
	fuel?: LoomShell[];
	bodies?: LoomBodies;
	threads?: LoomThread[];
	log?: LoomLogEntry[];
	wishes?: LoomWish[];
}

/** 'anon' = signed out (401); 'none' = signed in, no snapshot stored yet. */
export type LoomRead = 'anon' | 'none' | LoomSnapshot;

export class LoomAuthError extends Error {}

/** Same bound as the quota gate: `/` decides what to render on this fetch. */
export const LOOM_GATE_TIMEOUT_MS = 8_000;

/** 401 is signed out; 404, 204 and a 200 without `v: 1` all read as no
 * snapshot, so a board never renders from a shape it does not know. Any other
 * failure throws, and the caller falls back to the dashboard. */
export async function fetchLoom(
	fetchImpl: typeof fetch = fetch,
	signal: AbortSignal = AbortSignal.timeout(LOOM_GATE_TIMEOUT_MS)
): Promise<LoomRead> {
	const res = await fetchImpl('/v1/dashboard/loom', { credentials: 'include', signal });
	if (res.status === 401) return 'anon';
	if (res.status === 404 || res.status === 204) return 'none';
	if (!res.ok) throw new Error(`loom fetch failed: ${res.status}`);
	const body = (await res.json().catch(() => null)) as Partial<LoomSnapshot> | null;
	if (!body || body.v !== 1) return 'none';
	if (body.presence?.state === 'reincarnated') body.presence.state = 'molted';
	for (const thread of body.threads ?? []) {
		for (const strand of thread.strands ?? []) {
			if (strand.state === 'reincarnated') strand.state = 'molted';
		}
	}
	return body as LoomSnapshot;
}

export interface LetterQueued {
	ok: boolean;
	event_id?: string;
}

/** A 202 means queued for the relay, not delivered: the loom has not read it
 * yet, and the composer says 'queued'. A verdict from the wishes board rides
 * the same letter: `wish` and `verdict` go together or not at all. */
export async function postLetter(
	letter: { thread: string; text: string; body?: string; wish?: string; verdict?: WishVerdict },
	fetchImpl: typeof fetch = fetch
): Promise<LetterQueued> {
	const payload: Record<string, string> = { thread: letter.thread, text: letter.text };
	if (letter.body) payload.body = letter.body;
	if (letter.wish && letter.verdict) {
		payload.wish = letter.wish;
		payload.verdict = letter.verdict;
	}
	const res = await fetchImpl('/v1/dashboard/loom/letters', {
		method: 'POST',
		credentials: 'include',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify(payload)
	});
	if (res.status === 401) throw new LoomAuthError('not signed in');
	if (!res.ok) throw new Error(`letter not queued: ${res.status}`);
	return ((await res.json().catch(() => null)) as LetterQueued | null) ?? { ok: true };
}

// --- turn -----------------------------------------------------------------

const TURN_RANK: Record<string, number> = { yours: 0, mine: 1, blocked: 2, none: 3 };

export function turnRank(turn: string | undefined): number {
	return TURN_RANK[turn ?? 'none'] ?? 3;
}

const stamp = (iso: string | undefined): number => {
	const t = iso ? Date.parse(iso) : NaN;
	return Number.isFinite(t) ? t : 0;
};

/** Open threads first, then whose turn (yours pulls to the top), then the
 * most recently active. Settled threads sink to the end. */
export function sortThreads(threads: LoomThread[]): LoomThread[] {
	const settled = (t: LoomThread) => (t.status === 'settled' ? 1 : 0);
	return [...threads].sort(
		(a, b) =>
			settled(a) - settled(b) ||
			turnRank(a.turn) - turnRank(b.turn) ||
			stamp(b.last_at) - stamp(a.last_at)
	);
}

export function isWorking(thread: LoomThread): boolean {
	return (thread.strands ?? []).some((s) => s.state === 'working');
}

export function isDelivered(thread: LoomThread): boolean {
	return (thread.done ?? []).length > 0;
}

export type ThreadFilter = 'all' | 'yours' | 'working' | 'delivered';

export const FILTERS: ThreadFilter[] = ['all', 'yours', 'working', 'delivered'];

export function matchesFilter(thread: LoomThread, filter: ThreadFilter): boolean {
	if (filter === 'yours') return thread.turn === 'yours';
	if (filter === 'working') return isWorking(thread);
	if (filter === 'delivered') return isDelivered(thread);
	return true;
}

export function filterCounts(threads: LoomThread[]): Record<ThreadFilter, number> {
	const counts = { all: 0, yours: 0, working: 0, delivered: 0 };
	for (const t of threads) for (const f of FILTERS) if (matchesFilter(t, f)) counts[f] += 1;
	return counts;
}

/** The origin chip: who opened the thread, in the loom's own words. */
export function originLabel(openedBy: string | undefined): string | null {
	if (!openedBy) return null;
	if (openedBy.startsWith('person:')) return 'by you';
	if (openedBy === 'loom') return 'by loom';
	if (openedBy.startsWith('thread:')) return `by ${openedBy.slice('thread:'.length)}`;
	return `by ${openedBy}`;
}

export function planFraction(thread: LoomThread): number | null {
	const total = thread.plan?.total;
	const done = thread.plan?.done;
	if (!total || done === undefined) return null;
	return Math.max(0, Math.min(1, done / total));
}

export function latestReceipt(thread: LoomThread): LoomDone | null {
	const done = (thread.done ?? []).filter((d) => d.ref);
	return done.length ? done[done.length - 1] : null;
}

// --- wishes ---------------------------------------------------------------

export function wishOpen(wish: LoomWish): boolean {
	return wish.state !== 'accepted' && wish.state !== 'dropped';
}

/** The newest result first: the one a row shows. */
export function wishResults(wish: LoomWish): LoomWishResult[] {
	return [...(wish.results ?? [])].sort((a, b) => stamp(b.at) - stamp(a.at));
}

const wishMoved = (w: LoomWish) =>
	Math.max(stamp(w.at), ...(w.results ?? []).map((r) => stamp(r.at)));

/** Open wishes first, then the newest result (or, with none, the newest
 * wish). Accepted and dropped sink to the end. */
export function sortWishes(wishes: LoomWish[]): LoomWish[] {
	const closed = (w: LoomWish) => (wishOpen(w) ? 0 : 1);
	return [...wishes].sort((a, b) => closed(a) - closed(b) || wishMoved(b) - wishMoved(a));
}

/** Delivered and open, and he has not answered yet: his verdict is owed. */
export function verdictOwed(wish: LoomWish): boolean {
	return wishOpen(wish) && wish.state === 'delivered' && !wish.answer;
}

/** brnrd asked him something and he has not answered. */
export function askOwed(wish: LoomWish): boolean {
	return wishOpen(wish) && wish.from === 'resident' && !wish.answer && !verdictOwed(wish);
}

function httpUrl(ref: string | undefined): URL | null {
	if (!ref) return null;
	try {
		const url = new URL(ref);
		return url.protocol === 'https:' || url.protocol === 'http:' ? url : null;
	} catch {
		return null;
	}
}

/** Where to try a result: anything on brnrd.dev, or a UI result's own URL.
 * A PR is not something to try; it gets `refHref`. */
export function tryHref(result: LoomWishResult): string | null {
	const url = httpUrl(result.ref);
	if (!url) return null;
	const brnrd = url.protocol === 'https:' && /(^|\.)brnrd\.dev$/.test(url.hostname);
	return brnrd || result.kind === 'ui' ? (result.ref ?? null) : null;
}

/** A link to the result itself (a PR, a commit) when its ref is a URL. A bare
 * id names no repo, so it stays text. */
export function refHref(result: LoomWishResult): string | null {
	return httpUrl(result.ref) ? (result.ref ?? null) : null;
}

// --- fuel -----------------------------------------------------------------

/** A shell's `state` is ok | dry | stale (loom-on-the-web, s-ae66-8vajw7/g9eux).
 * Low is the quota track's own 'spent' tier (≤15% left, `quotaLevel`), and a
 * dry shell is low whatever its gauges say: the loom holds work off it. A
 * stale reading predates a reset that has already passed, so its gauges say
 * nothing about now and never make the shell low. */
export function shellLow(shell: LoomShell): boolean {
	if (shell.state === 'dry') return true;
	if (shell.state === 'stale' || shell.state === 'credits') return false;
	return (shell.gauges ?? []).some((g) => quotaLevel(g.left_pct) === 'spent');
}

export function fuelPromoted(fuel: LoomShell[] | undefined): boolean {
	return (fuel ?? []).some(shellLow);
}

/** Window length behind a dial fraction. `session` is the status line's name
 * for the five-hour window the dashboard calls `5h`; `weekly` is that
 * dashboard's label for `week`. A name with no length here keeps its
 * countdown text and draws no wedge. */
const WINDOW_S: Record<string, number> = {
	week: 7 * 86400,
	weekly: 7 * 86400,
	'5h': 5 * 3600,
	session: 5 * 3600
};

/** Fraction of the window still to run, 0 to 1, or null when the window has
 * no known length or the reset stamp does not parse. */
export function resetFraction(
	window: string,
	resetsAt: string | undefined,
	now: number
): number | null {
	const duration = WINDOW_S[window];
	if (!duration || !resetsAt) return null;
	const at = Date.parse(resetsAt);
	if (!Number.isFinite(at)) return null;
	return Math.max(0, Math.min(1, (at - now) / 1000 / duration));
}

const FIVE_HOUR = new Set(['session', '5h']);
const WEEK = new Set(['week', 'weekly']);

/** `session` is the status line's name for the five-hour window. */
export function isFiveHour(window: string): boolean {
	return FIVE_HOUR.has(window);
}

export function isWeek(window: string): boolean {
	return WEEK.has(window);
}

function readablePct(gauge: LoomGauge): boolean {
	return typeof gauge.left_pct === 'number' && Number.isFinite(gauge.left_pct);
}

/** The one bar for a shell. A 5h window is the bar when the harness has one;
 * otherwise the week is the bar. A window with no readable percent cannot
 * be drawn, so it is skipped. */
export function barGauge(gauges: readonly LoomGauge[] | undefined): LoomGauge | null {
	const list = gauges ?? [];
	return (
		list.find((gauge) => isFiveHour(gauge.window) && readablePct(gauge)) ??
		list.find((gauge) => isWeek(gauge.window) && readablePct(gauge)) ??
		list.find((gauge) => gauge.ai_credit_total && readablePct(gauge)) ??
		null
	);
}

/** The gauge the fuel order uses: the row's lowest readable gauge (the least
 * fuel left), or null when none is readable. Mirrors `_fuel_availability` in
 * brr/loom/runtime/snapshot.py, which ranks live rows by that lowest gauge. */
export function sortGauge(gauges: readonly LoomGauge[] | undefined): LoomGauge | null {
	let best: LoomGauge | null = null;
	for (const gauge of gauges ?? []) {
		const left = gauge.left_pct;
		if (typeof left !== 'number' || !Number.isFinite(left)) continue;
		const low = best?.left_pct;
		if (low === undefined || left < low) best = gauge;
	}
	return best;
}

/** A percent for the fixed-width slot beside the bar. One decimal when the
 * reading has one, so `week 100%` and `week 99.9%` share a width. */
export function gaugeBalance(gauge: LoomGauge): string {
	const { ai_credit_total: total, left_pct: pct } = gauge;
	if (!total || pct === undefined) return formatPct(pct);
	return `≈${Math.round((total * pct) / 10) / 10} / ${total} AI credits`;
}

export function formatPct(left: number | undefined): string {
	if (typeof left !== 'number' || !Number.isFinite(left)) return '—';
	const n = Math.round(left * 10) / 10;
	return `${Number.isInteger(n) ? n.toString() : n.toFixed(1)}%`;
}

/** Every body a picker can offer: the declared choices, else shell/core. */
export function bodyChoices(snapshot: LoomSnapshot): string[] {
	const declared = snapshot.bodies?.choices ?? [];
	if (declared.length) return declared;
	return (snapshot.fuel ?? []).flatMap((s) => (s.cores ?? []).map((c) => `${s.shell}/${c}`));
}

export function defaultBody(snapshot: LoomSnapshot): string | null {
	return snapshot.bodies?.default ?? snapshot.presence?.body ?? null;
}

/** The body a person picked on the fuel strip and this browser kept, if the
 * loom still offers it. Nothing picked is null, never the default: a letter
 * without a body leaves the choice to the loom, which knows when a shell is
 * low; a default copied into storage would outlive the default it copied. */
export function pickedBody(snapshot: LoomSnapshot, kept: string | null): string | null {
	return kept && bodyChoices(snapshot).includes(kept) ? kept : null;
}

/** The strand a letter to `thread` would reach as it runs: working or
 * holding. The loom applies a body only when a letter opens a thread or wakes
 * a parked one, so while one is live the letter goes to that strand's body
 * and a pick would be ignored. */
export function liveStrand(threads: LoomThread[], thread: string): LoomStrand | null {
	const found = threads.find((t) => t.id === thread);
	return (found?.strands ?? []).find((s) => s.state === 'working' || s.state === 'holding') ?? null;
}

// --- time -----------------------------------------------------------------

function span(seconds: number): string {
	const s = Math.floor(seconds);
	if (s < 60) return `${Math.max(0, s)}s`;
	const m = Math.floor(s / 60);
	if (m < 60) return `${m}m`;
	const h = Math.floor(m / 60);
	if (h < 48) return m % 60 && h < 10 ? `${h}h ${m % 60}m` : `${h}h`;
	return `${Math.floor(h / 24)}d`;
}

/** "4m ago" — the age of an activity stamp, read against `now` (ms). */
export function ago(iso: string | undefined, now: number): string | null {
	if (!iso) return null;
	const t = Date.parse(iso);
	if (!Number.isFinite(t)) return null;
	const seconds = (now - t) / 1000;
	return seconds < 30 ? 'now' : `${span(seconds)} ago`;
}

/** A reading over ten minutes old shows its age on the strip; a stale row always does. */
export const FUEL_AGE_MS = 10 * 60 * 1000;

export function fuelAge(read_at: string | undefined, now: number, stale = false): string | null {
	if (!read_at) return null;
	const t = Date.parse(read_at);
	if (!Number.isFinite(t)) return null;
	const ms = now - t;
	if (!stale && ms <= FUEL_AGE_MS) return null;
	return ms < 30_000 ? 'now' : `${span(ms / 1000)} ago`;
}

/** "in 2h 14m" — a reset ahead of `now`; a reset already passed reads 'now'. */
export function resetsIn(iso: string | undefined, now: number): string | null {
	if (!iso) return null;
	const t = Date.parse(iso);
	if (!Number.isFinite(t)) return null;
	const seconds = (t - now) / 1000;
	return seconds <= 0 ? 'now' : `in ${span(seconds)}`;
}

/** The snapshot's age as the server measured it, or null when it is fresh
 * enough not to mention (under two minutes). */
export function snapshotAge(staleS: number | undefined): string | null {
	if (staleS === undefined || staleS < 120) return null;
	return span(staleS);
}

// --- log ------------------------------------------------------------------

export function sortedLog(log: LoomLogEntry[] | undefined, thread?: string): LoomLogEntry[] {
	return (log ?? [])
		.filter((e) => !thread || e.thread === thread)
		.sort((a, b) => stamp(b.at) - stamp(a.at));
}

/** Unread = newer than the last snapshot this browser showed. A browser that
 * has never been here has nothing unread: dots on everything say nothing. */
export function isUnread(entry: LoomLogEntry, seenAt: string | null): boolean {
	if (!seenAt || !entry.at) return false;
	return stamp(entry.at) > stamp(seenAt);
}

export function senderLabel(from: string | undefined): string {
	if (!from) return '';
	if (from.startsWith('person:')) return 'you';
	return from;
}

export const SEEN_KEY = 'brnrd.loom.seen';
export const BODY_KEY = 'brnrd.loom.body';

/** The newest moment a snapshot shows: what 'seen' records once it rendered. */
export function newestAt(snapshot: LoomSnapshot): string | null {
	const stamps = [snapshot.at, ...(snapshot.log ?? []).map((e) => e.at)].filter(
		(s): s is string => !!s && Number.isFinite(Date.parse(s))
	);
	if (!stamps.length) return null;
	return stamps.reduce((a, b) => (Date.parse(a) >= Date.parse(b) ? a : b));
}

/** localStorage, or nothing: a private window or a blocked store is not an error. */
export function stored(key: string): string | null {
	try {
		return localStorage.getItem(key);
	} catch {
		return null;
	}
}

/** The kept pick for this snapshot, dropping it from storage when the loom
 * no longer offers it, so a stale pick is gone rather than merely ignored. */
export function keptBody(snapshot: LoomSnapshot): string | null {
	const kept = stored(BODY_KEY);
	const picked = pickedBody(snapshot, kept);
	if (kept && !picked) store(BODY_KEY, null);
	return picked;
}

export function store(key: string, value: string | null): void {
	try {
		if (value === null) localStorage.removeItem(key);
		else localStorage.setItem(key, value);
	} catch {
		// nothing to keep it in
	}
}
