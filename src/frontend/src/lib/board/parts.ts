// The board's data, as parts (design §D1): GET /v1/loom/index carries every other part's hash; a thread part or beads
// is fetched again only when its hash in the index moves. Beads then patch from the index's beads_delta or
// GET /v1/loom/beads?since=<hash>, so a letter does not refetch the whole part. /v1/loom/events sends the index hash
// whenever it moves.
import type {
	Bodies,
	BeadsDelta,
	Fuel,
	Index,
	Letter,
	Machine,
	Model,
	Presence,
	Thread,
	ThreadPart,
	Topic,
	Wish
} from './types.ts';
import { byAt, dated, time } from './text.ts';
import type { Held } from './cache.ts';
import type { View } from '../views.gen.ts';
import { formatPct, gaugeBalance, keyFuelWords, resetsIn } from '../loomSnapshot.ts';

export const BASE = '/v1/loom';

// A page being dismissed starts no reads and ends the ones in flight as cancellations. WebKit logs a console error for
// a fetch it refuses during dismissal, even a caught one, and Playwright's WebKit raises that line as a pageerror
// (webkit-ci, 2026-11-25). pageshow gives a page restored from the back-forward cache a fresh signal.
let page = new AbortController();
if (typeof window !== 'undefined') {
	// WebKit can refuse an in-flight read before pagehide. Cancel in beforeunload as well.
	addEventListener('beforeunload', () => {
		page.abort();
		// If another listener cancels navigation, the still-active page can resume its reads.
		setTimeout(() => {
			if (!document.hidden && page.signal.aborted) page = new AbortController();
		}, 0);
	});
	addEventListener('pagehide', () => page.abort());
	addEventListener('pageshow', () => {
		if (page.signal.aborted) page = new AbortController();
	});
}
export const leaving = (signal?: AbortSignal | null) =>
	signal ? AbortSignal.any([signal, page.signal]) : page.signal;

// A read the page cancelled as it left: no error to show or raise.
export const cancelled = (e: unknown) => (e as Error | null)?.name === 'AbortError';

export async function probeBoard(signal?: AbortSignal) {
	try {
		const response = await fetch(`${BASE}/index`, { cache: 'no-store', signal: leaving(signal) });
		if (response.status === 401) return { kind: 'anon' } as const;
		if (response.status === 402) return { kind: 'refused' } as const;
		if (response.status === 404) return { kind: 'missing' } as const;
		if (response.ok) {
			const index: unknown = await response.json();
			if (index && typeof index === 'object' && 'parts' in index)
				return { kind: 'ready', index } as const;
		}
	} catch {
		// A failed read leaves availability unknown.
	}
	return { kind: 'error' } as const;
}
export type Beads = Record<
	string,
	[string | null, string | null, string | null, string | null, string]
>;
export type { BeadsDelta };
type Get = (path: string) => Promise<unknown>;

function isDelta(got: unknown): got is BeadsDelta {
	return (
		!!got &&
		typeof got === 'object' &&
		'set' in got &&
		'drop' in got &&
		Array.isArray((got as BeadsDelta).drop) &&
		typeof (got as BeadsDelta).set === 'object'
	);
}

export function patchBeads(held: Beads, delta: BeadsDelta): Beads {
	const next = { ...held, ...delta.set };
	for (const id of delta.drop) delete next[id];
	return next;
}

export async function getJSON(path: string): Promise<unknown> {
	const r = await fetch(path, { cache: 'no-store', signal: leaving() });
	if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
	return r.json();
}

// The index row is short. Steps, strands and calls ride on the thread part; join puts them back on the column.
const PART_ONLY = new Set([
	'letters',
	'wishes',
	'tools',
	'live',
	'chain',
	'more',
	'count',
	'id',
	'ask_sources'
]);

// The header line. One shell per provider, in the index's order (name order, the status line's without a seat
// pulled forward). A collector error with no window is the word the index carries (`fails` or a known fault's
// wording); the error text stays off. `unmetered` is "no usage readout" when the collector named the state.
export function headerFuel(fuel: Fuel[] | undefined): string {
	return (fuel ?? [])
		.map((f) => {
			const gauges = (f.gauges ?? [])
				.map((g) => (g.ai_credit_total ? `${gaugeBalance(g)} left` : `${g.window} ${g.left_pct}%`))
				.join(' ');
			const word =
				(f.tank === 'key' ? keyFuelWords(f.spent_usd, f.cap_usd) : '') ||
				gauges ||
				(f.state === 'unmetered' && !f.error ? 'no usage readout' : '') ||
				f.error ||
				'';
			const share =
				typeof f.initiative_share === 'number' && f.initiative_share !== 100
					? ` share ${f.initiative_share}%`
					: '';
			const credits = f.state === 'credits' ? ' (on credits)' : '';
			return word ? `${f.shell} ${word}${share}${credits}` : '';
		})
		.filter((line) => line)
		.join('   ');
}

// The header entry's hover above 799 px, where the row keeps only the sort's bar: every window with its reset
// countdown, the state words, and the collector's reason. Below 799 px the full marks show them inline instead.
export function fuelEntryTitle(shell: Fuel, now: number): string {
	const bits: string[] = [];
	if (shell.tank === 'key') {
		bits.push(keyFuelWords(shell.spent_usd, shell.cap_usd));
		const when = resetsIn(shell.resets_at, now);
		if (when) bits.push(`resets ${when}`);
	} else if (shell.gauges?.length) {
		for (const gauge of shell.gauges) {
			const when = resetsIn(gauge.resets_at, now);
			bits.push(
				`${gauge.ai_credit_total ? '' : `${gauge.window} `}${gaugeBalance(gauge)} left${when ? `, resets ${when}` : ''}`
			);
		}
	} else if (shell.state === 'unmetered' && !shell.error) {
		bits.push('no usage readout');
	}
	if (shell.state === 'credits') bits.push('on credits');
	if (shell.state === 'stale') bits.push('stale');
	if (shell.error) bits.push(shell.error);
	if (typeof shell.initiative_share === 'number' && shell.initiative_share !== 100)
		bits.push(`share ${formatPct(shell.initiative_share)}`);
	if (shell.reason) bits.push(shell.reason);
	return bits.join(' · ');
}

function hm(iso: string | undefined): string {
	return iso && iso.length >= 16 ? iso.slice(11, 16) + 'Z' : '';
}

// A person's cloud letter is letter:cloud:telegram:<chat>:<n>. The open row shows n.
function letterName(id: string): string {
	const cut = id.lastIndexOf(':');
	return cut >= 0 ? id.slice(cut + 1) : id;
}

function gaugeBit(
	name: string,
	gauge: { left_pct: number; resets_at?: string } | undefined
): string {
	if (!gauge) return '';
	const reset = hm(gauge.resets_at);
	return `${name} ${gauge.left_pct}% left${reset ? `, resets ${reset}` : ''}.`;
}

// The face is awake while a body holds the inbox seat (working or holding), quiet otherwise.
export const awake = (p: Presence | undefined): boolean =>
	p?.state === 'working' || p?.state === 'holding';

// The seat in the conversation bar (his 12400): the engine, its model, its state. The model is the lease's core as a
// person would say it (claude/fable → Claude Fable, codex/gpt-6.1-sol → Codex GPT-6.1-Sol); with no core the engine
// alone. An empty seat shows only its resting state: no engine, no model.
const ENGINES: Record<string, string> = {
	claude: 'Claude',
	'opencode-go': 'OpenCode Go',
	opencode: 'OpenCode',
	copilot: 'Copilot',
	agy: 'Antigravity',
	codex: 'Codex',
	grok: 'Grok',
	vibe: 'Vibe',
	gemini: 'Gemini'
};
const capital = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);
export function modelWord(shell: string, core: string): string {
	let bare = core.replace(/-\d{8}$/u, '');
	if (bare.toLowerCase().startsWith(shell.toLowerCase() + '-')) bare = bare.slice(shell.length + 1);
	if (/^gpt-/iu.test(bare))
		return bare
			.split('-')
			.map((part, i) => (i ? capital(part) : 'GPT'))
			.join('-');
	// a bare version (grok-4.7 under grok) or a family with a dashed version (fable-5-2 → Fable 5.2)
	const m = /^([a-z]+)?((?:-?\d+(?:\.\d+)*)+)?$/iu.exec(bare);
	if (!m) return bare;
	const family = m[1] ? capital(m[1].toLowerCase()) : '';
	const version = m[2] ? m[2].replace(/^-/u, '').split('-').join('.') : '';
	return [family, version].filter(Boolean).join(' ');
}
export function seatParts(p: Presence | undefined): {
	engine: string;
	model: string;
	how: string;
	state: string;
} {
	if (!p) return { engine: '', model: '', how: '', state: '' };
	if (p.state === 'starting')
		return { engine: '', model: '', how: '', state: p.starting || 'starting' };
	if (!awake(p))
		return {
			engine: '',
			model: '',
			how: '',
			state: !p.state || p.state === 'empty' || p.state === 'idle' ? 'resting' : p.state
		};
	const body = p.body || p.shell || '';
	const cut = body.indexOf('/');
	const shell = cut < 0 ? body : body.slice(0, cut);
	// the model the engine named at its first reply wins over the lease's core: with no core it is the only name
	const core = p.model || (cut < 0 ? '' : body.slice(cut + 1));
	return {
		engine: shell ? (ENGINES[shell.toLowerCase()] ?? capital(shell)) : '',
		model: shell && core ? modelWord(shell, core) : '',
		how: p.chosen ?? '',
		state: p.state ?? ''
	};
}

// A body choice (`claude/haiku`, `claude/opus@key`, `codex`) as a person says it.
export function bodyWords(choice: string): string {
	const at = choice.lastIndexOf('@');
	const tank = at > 0 ? choice.slice(at + 1) : '';
	const label = tank ? choice.slice(0, at) : choice;
	const cut = label.indexOf('/');
	const shell = cut < 0 ? label : label.slice(0, cut);
	const engine = ENGINES[shell.toLowerCase()] ?? capital(shell);
	const base = cut < 0 ? engine : `${engine} ${modelWord(shell, label.slice(cut + 1))}`;
	if (tank === 'key') return `${base} on API credits`;
	return tank ? `${base} on ${tank}` : base;
}

function fuelWords(row: Fuel | undefined): string {
	if (!row) return 'fuel unknown';
	if (row.tank === 'key') return keyFuelWords(row.spent_usd, row.cap_usd);
	if (row.state === 'credits') return 'on credits';
	if (row.gauges?.length)
		return row.gauges.map((g) => `${g.window} ${g.left_pct}% left`).join(', ');
	if (row.state === 'unmetered' && !row.error) return 'no usage readout';
	return 'fuel unknown';
}

// The hover on the seat (issue 3074): what runs and why, the other bodies this install can run with the fuel each has,
// and how to change it. A person changes it by asking; there is no switch here on purpose.
export function seatHover(
	p: Presence | undefined,
	bodies: Bodies | undefined,
	fuel: Fuel[] | undefined
): string {
	const seat = seatParts(p);
	const lines: string[] = [];
	if (seat.engine) {
		const name = [seat.engine, seat.model].filter(Boolean).join(' ');
		lines.push(
			`Running: ${name}${seat.how ? ` (${seat.how})` : ''}${seat.state ? ` · ${seat.state}` : ''}`
		);
		if (p?.model_was) {
			const shell = (p.body || p.shell || '').split('/')[0];
			lines.push(
				`Model changed: the last body ran ${seat.engine} ${modelWord(shell, p.model_was)}.`
			);
		}
	} else if (seat.state) lines.push(`Seat ${seat.state}`);
	const choices = bodies?.choices ?? [];
	if (choices.length) {
		lines.push('', 'Bodies this install can run:');
		for (const choice of choices) {
			const shell = choice.split('/')[0];
			const mark = choice === bodies?.default ? ' (default)' : '';
			const row = (fuel ?? []).find((f) => f.shell === shell);
			lines.push(`  ${bodyWords(choice)}${mark}: ${fuelWords(row)}`);
		}
	}
	lines.push('', 'Ask brnrd to change it.');
	return lines.join('\n');
}

// The resident row, as sentences. Empty when the index has no presence yet.
export function residentText(p: Presence | undefined, fuel: Fuel[] | undefined): string[] {
	if (!p) return [];
	const lines: string[] = [];
	const since = hm(p.since);
	if (p.state === 'working' || p.state === 'holding') {
		const who = p.body || 'a body';
		lines.push(
			`${who} in the seat${since ? ` since ${since}` : ''}${p.wait ? `, ${p.wait}` : ''}.`
		);
	} else if (p.state === 'starting') {
		lines.push(`${p.starting || 'starting a body'}.`);
	} else {
		const last = (p.last_body || p.body || 'unknown').split('/')[0];
		const wait = p.wait ? p.wait.charAt(0).toUpperCase() + p.wait.slice(1) : '';
		lines.push(
			`Seat empty${since ? ` since ${since}` : ''}. Last engine ${last}.${wait ? ` ${wait}.` : ''}`
		);
	}
	if (p.now) {
		const step = p.step ? ` The step still on that wish: ${p.step}.` : '';
		const lead =
			p.doing === 'moved'
				? 'On the wish it moved last, not live work'
				: "Doing the plan's next line, not live work";
		lines.push(`${lead}: ${p.now}.${step}`);
	}
	if (p.letters?.length) {
		const bits = p.letters.map((letter) => {
			const name = letterName(letter.id);
			if (letter.filed === 'wish')
				return `${name} filed as ${letter.wish || 'a wish'} ${letter.state || ''}`.trim();
			if (letter.filed === 'chatter') return `${name} chatter`;
			return `${name} not filed`;
		});
		const more = p.letters_more ? ` ${p.letters_more} more not shown.` : '';
		lines.push(`Letters it has read: ${bits.join('; ')}.${more}`);
	}
	const shell = p.shell || (p.body || p.last_body || '').split('/')[0];
	const row = (fuel ?? []).find((item) => item.shell === shell);
	if (row) {
		const session = row.gauges?.find((gauge) => gauge.window === 'session');
		const week = row.gauges?.find((gauge) => gauge.window === 'week');
		const read = hm(row.read_at);
		const pace = row.pace ? ` ${row.pace}.` : '';
		const taken = read ? ` Reading taken ${read}.` : '';
		if (!session)
			lines.push(
				`No short window. ${gaugeBit('Week', week)}${taken}${pace}`.replace(/\s+/g, ' ').trim()
			);
		else
			lines.push(
				`${gaugeBit('Session', session)} ${gaugeBit('Week', week)}${taken}${pace}`
					.replace(/\s+/g, ' ')
					.trim()
			);
	}
	return lines;
}

// Closed, the row is one line. The plan is the part that shortens. The pace
// appears only when this shell's short window runs dry before its reset.
const PLAN_CUT = 32;

export function residentClosed(
	p: Presence | undefined,
	fuel: Fuel[] | undefined
): { who: string; plan: string; pace: string; line: string } {
	if (!p) return { who: '', plan: '', pace: '', line: '' };
	const since = hm(p.since);
	const who =
		p.state === 'working' || p.state === 'holding'
			? `${p.body || 'a body'} in the seat${since ? ` since ${since}` : ''}`
			: p.state === 'starting'
				? p.starting || 'starting a body'
				: `Seat empty${since ? ` since ${since}` : ''}. Last engine ${(p.last_body || p.body || 'unknown').split('/')[0]}`;
	const raw = (p.now ?? '').replace(/\s+/g, ' ').trim();
	const plan = raw.length > PLAN_CUT ? raw.slice(0, PLAN_CUT - 1).trimEnd() + '…' : raw;
	const shell = p.shell || (p.body || p.last_body || '').split('/')[0];
	const paceText = (fuel ?? []).find((item) => item.shell === shell)?.pace ?? '';
	const pace = paceText.includes('before the reset')
		? paceText.replace(/^session pace:\s*/, '')
		: '';
	const line = [who, plan, pace].filter((part) => part).join(' · ');
	return { who, plan, pace, line };
}

// The header's room count. The loom measured the bytes on the last reap pass; a render does not walk rooms/.
function roomSize(bytes: number): string {
	if (bytes >= 1024 ** 3)
		return `${(bytes / 1024 ** 3).toFixed(bytes >= 10 * 1024 ** 3 ? 0 : 1)} GB`;
	if (bytes >= 1024 ** 2) return `${Math.round(bytes / 1024 ** 2)} MB`;
	if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
	return `${bytes} B`;
}

export function roomLine(rooms: { count: number; bytes: number } | undefined): string {
	if (!rooms || typeof rooms.count !== 'number' || typeof rooms.bytes !== 'number') return '';
	const n = rooms.count;
	return `${n} room${n === 1 ? '' : 's'} · ${roomSize(rooms.bytes)}`;
}

// The leading machine, and on hover every machine this install has heard of. `seen` is the newest router beat
// that reached this install, not liveness: a peer's facts come through the shuttle a couple of minutes late.
export function offerAge(offer: Index['update_offer'], now: number): string {
	if (!offer) return '';
	const minutes = Math.max(0, Math.floor((now - Date.parse(offer.opened)) / 60000));
	if (!Number.isFinite(minutes)) return offer.line;
	const age = minutes >= 60 ? `${Math.floor(minutes / 60)}h` : `${minutes}m`;
	return offer.line.replace(/^offer open \S+/u, `offer open ${age}`);
}

export function leadName(machines: Machine[] | undefined): string {
	if (!machines || machines.length < 2) return '';
	return machines.find((m) => m.lead)?.name || 'Other computer';
}

export function machinesTitle(machines: Machine[] | undefined): string {
	return (machines ?? [])
		.map((m) => {
			const beat = m.seen ? `, beat ${m.seen.slice(11, 19)}Z` : '';
			const gen = m.gen !== undefined ? ` gen ${m.gen}` : '';
			return `${m.name || 'Other computer'}${m.here ? ' (the loom serving this page)' : ''}: ${m.lead ? 'leads' : 'follows'}${gen}${beat}`;
		})
		.join('\n');
}

function join(row: Thread, part?: ThreadPart): Thread {
	if (!part) return row;
	const head: Partial<Thread> = {};
	for (const [k, v] of Object.entries(part))
		if (!PART_ONLY.has(k)) (head as Record<string, unknown>)[k] = v;
	return { ...head, ...row, board: { ...(head.board || {}), ...(row.board || {}) } };
}

// One letter may sit in several thread parts (its `threads`); the board holds it once.
// `loose` is the unthreaded part. When the caller omits it, a fixture's index.unthreaded still counts.
function assemble(index: Index, threads: Map<string, ThreadPart>, loose?: Wish[]): Model {
	const byId = new Map<string, Letter>(),
		tools: Model['tools'] = {},
		live: Model['live'] = {},
		wishes = [...(loose ?? index.unthreaded ?? [])];
	for (const p of threads.values()) {
		for (const l of p.letters)
			if (dated(l) && !byId.has(l.id))
				byId.set(l.id, {
					...l,
					// The loom annotates a letter once per say; several spans can cite the same wish.
					wishes: l.wishes ? [...new Map(l.wishes.map((w) => [w.wish, w])).values()] : undefined
				});
		wishes.push(...p.wishes);
		// Drop undated calls rather than inventing an ordering or a duration for them.
		for (const [id, calls] of Object.entries(p.tools || {})) tools[id] = calls.filter(dated);
		for (const [id, v] of Object.entries(p.live || {}))
			live[id] = {
				...v,
				open: (v.open || []).filter(dated),
				last_end: time(v.last_end) || undefined,
				paused: v.paused,
				paused_at: time(v.paused_at) || undefined
			};
	}
	const letters = [...byId.values()].sort(byAt);
	for (const part of threads.values())
		for (const letter of part.ask_sources ?? [])
			if (dated(letter) && !byId.has(letter.id)) byId.set(letter.id, letter);
	return {
		goals: index.goals,
		desk_projects: index.desk_projects,
		reply_times: index.reply_times,
		activity: index.activity,
		conversation: Object.entries(index.parts)
			.filter(([name]) => name.startsWith('conversation/'))
			.sort(([a], [b]) => Number(a.slice(13)) - Number(b.slice(13))),
		threads: index.threads.map((t) => join(t, threads.get(t.id))),
		letters,
		byId,
		wishes,
		tools,
		live,
		fuel: [...new Map((index.fuel || []).map((s) => [s.shell, s])).values()],
		presence: index.presence,
		bodies: index.bodies,
		machines: index.machines || [],
		update_offer: index.update_offer,
		rooms: index.rooms,
		faces: index.faces,
		drafts: index.drafts,
		closed_drafts: index.closed_drafts,
		person: index.person,
		person_names: index.person_names,
		via: index.via,
		topics: []
	};
}

// The thread parts whose hash moved since `held`, and the ones the index no longer names.
export function moved(
	index: Index,
	held: Map<string, string>
): { fetch: string[]; drop: string[] } {
	const names = Object.keys(index.parts).filter((n) => n.startsWith('thread/'));
	return {
		fetch: names.filter((n) => held.get(n) !== index.parts[n]),
		drop: [...held.keys()].filter((n) => n.startsWith('thread/') && !(n in index.parts))
	};
}

// A refetched part is the newest window again; the older letters scrolled in before it stay, so a new letter
// does not drop the history a reader loaded.
function keep(was: ThreadPart | undefined, got: ThreadPart): ThreadPart {
	const first = got.letters[0];
	if (!was || !first || !got.more) return got;
	const have = new Set(got.letters.map((l) => l.id));
	const prior = was.letters.filter(
		(l) => !have.has(l.id) && (l.at < first.at || (l.at === first.at && l.id < first.id))
	);
	return prior.length ? { ...got, letters: [...prior, ...got.letters], more: was.more } : got;
}

// Thread parts in flight at once. A fresh tab moves every part; unbounded, two hundred reads each held a
// database session on brnrd.dev and starved its pool (500s to the reader, timeouts on the loom's own PUTs).
export const PARTS_AT_ONCE = 4;

// `f` over `items` with at most `n` calls in flight, the results in `items`' order.
async function inTurns<T, R>(items: T[], n: number, f: (item: T) => Promise<R>): Promise<R[]> {
	const out: R[] = new Array(items.length);
	let next = 0;
	const lane = async () => {
		while (next < items.length) {
			const i = next++;
			out[i] = await f(items[i]);
		}
	};
	await Promise.all(Array.from({ length: Math.min(n, items.length) }, lane));
	return out;
}

// `run` one call at a time: a call made while one runs is folded into a single rerun after it, and both callers
// await the same settling. The board's load is asked by mount, by every index event and by the poll; unfolded,
// each overlapping sync fetched every part not held yet.
export function oneAtATime(run: () => Promise<void>): () => Promise<void> {
	let running: Promise<void> | null = null;
	let again = false;
	return () => {
		if (running) {
			again = true;
			return running;
		}
		running = (async () => {
			try {
				do {
					again = false;
					await run();
				} while (again);
			} finally {
				running = null;
			}
		})();
		return running;
	};
}

export class Store {
	index: Index | null = null;
	// A cold sync's index while its parts still arrive: model() paints from it, so the board shows before the last part.
	cold: Index | null = null;
	threads = new Map<string, ThreadPart>();
	beads: Beads | null = null;
	topics: Topic[] = [];
	unthreaded: Wish[] = [];
	yours: View | null = null;
	work: View | null = null;
	made: View | null = null;
	held = new Map<string, string>();
	private get: Get;
	private loading: Promise<Beads> | null = null;
	// Told the index once every part it names is held: the cache keeps it only then (cache.ts rememberIndex).
	private synced?: (index: Index) => unknown;
	constructor(get: Get, synced?: (index: Index) => unknown) {
		this.get = get;
		this.synced = synced;
	}

	// Primed from the last page's cache (cache.ts): model() answers at once, and the first sync fetches only the parts
	// whose hash moved since. A part the index names but the cache lacks is left unheld, so sync fetches it.
	prime(held: Held) {
		this.index = held.index;
		this.threads = new Map(held.threads);
		for (const [n, h] of Object.entries(held.index.parts))
			if (n.startsWith('thread/') && held.threads.has(n.slice(7))) this.held.set(n, h);
		if (held.topics && held.index.parts.topics) {
			this.topics = held.topics;
			this.held.set('topics', held.index.parts.topics);
		}
		if (held.unthreaded && held.index.parts.unthreaded) {
			this.unthreaded = held.unthreaded;
			this.held.set('unthreaded', held.index.parts.unthreaded);
		}
		if (held.beads && held.index.parts.beads) {
			this.beads = held.beads;
			this.held.set('beads', held.index.parts.beads);
		}
	}

	// Parts the index names that this store does not hold: evicted under the cache cap, or left out by a partial
	// restore. A byte-equal index still syncs while any is missing (a frozen cloud snapshot never moves it). Beads
	// stay out: they load lazily on the first press (loadBeads) and follow the index by patch, as on a cold board.
	private missing(index: Index): boolean {
		if (moved(index, this.held).fetch.length) return true;
		for (const name of ['topics', 'unthreaded'])
			if (index.parts[name] && this.held.get(name) !== index.parts[name]) return true;
		return ['view/yours', 'view/work', 'view/made'].some(
			(path) => !!index.parts[path] && this.held.get(path) !== index.parts[path]
		);
	}

	// Bring every part to the index's hashes; true when anything changed. Thread parts load PARTS_AT_ONCE at a time;
	// on a cold sync (nothing held yet) each arriving part is kept at once and `arrived` is told, so the board paints early.
	async sync(arrived?: () => void): Promise<boolean> {
		const index = (await this.get(`${BASE}/index`)) as Index;
		if (this.index && JSON.stringify(this.index) === JSON.stringify(index) && !this.missing(index))
			return false;
		const { fetch, drop } = moved(index, this.held);
		if (!this.index) this.cold = index;
		const got = await inTurns(fetch, PARTS_AT_ONCE, async (n) => {
			const p = (await this.get(`${BASE}/${n}`)) as ThreadPart;
			if (this.cold) {
				this.threads.set(n.slice(7), p);
				arrived?.();
			}
			return p;
		});
		fetch.forEach((n, i) => {
			this.threads.set(n.slice(7), keep(this.threads.get(n.slice(7)), got[i]));
			this.held.set(n, index.parts[n]);
		});
		for (const n of drop) {
			this.threads.delete(n.slice(7));
			this.held.delete(n);
		}
		if (this.beads && this.held.get('beads') !== index.parts.beads) await this.patchBeads(index);
		if (index.parts.topics && this.held.get('topics') !== index.parts.topics) {
			this.topics = (await this.get(`${BASE}/topics`)) as Topic[];
			this.held.set('topics', index.parts.topics);
		}
		if (!index.parts.topics) {
			this.topics = [];
			this.held.delete('topics');
		}
		if (index.parts.unthreaded && this.held.get('unthreaded') !== index.parts.unthreaded) {
			this.unthreaded = (await this.get(`${BASE}/unthreaded`)) as Wish[];
			this.held.set('unthreaded', index.parts.unthreaded);
		}
		if (!index.parts.unthreaded) {
			this.unthreaded = [];
			this.held.delete('unthreaded');
		}
		for (const name of ['yours', 'work', 'made'] as const) {
			const path = `view/${name}`;
			const hash = index.parts[path];
			if (hash && this.held.get(path) !== hash) {
				this[name] = (await this.get(`${BASE}/${path}`)) as View;
				this.held.set(path, hash);
			}
			if (!hash) {
				this[name] = null;
				this.held.delete(path);
			}
		}
		this.index = index;
		this.cold = null;
		void this.synced?.(index);
		return true;
	}

	// Apply the index's last delta when we hold its `since`; otherwise GET ?since= and fall back to the whole part.
	private async patchBeads(index: Index) {
		const since = this.held.get('beads');
		const want = index.parts.beads;
		if (!this.beads || !since || since === want) return;
		const delta = index.beads_delta;
		if (delta && delta.since === since) {
			this.beads = patchBeads(this.beads, delta);
			this.held.set('beads', delta.hash || want);
			return;
		}
		const got = await this.get(`${BASE}/beads?since=${encodeURIComponent(since)}`);
		if (isDelta(got)) {
			this.beads = patchBeads(this.beads, got);
			this.held.set('beads', got.hash || want);
			return;
		}
		this.beads = got as Beads;
		this.held.set('beads', want);
	}

	// Beads load on the first press, then follow the index by patch. One in-flight GET: selection and link resolution
	// both ask, and a second 1 MB fetch is the thing this diet exists to stop.
	async loadBeads(): Promise<Beads> {
		if (this.beads) return this.beads;
		if (this.loading) return this.loading;
		if (!this.index) return {};
		const index = this.index;
		this.loading = this.get(`${BASE}/beads`)
			.then((got) => {
				this.beads = got as Beads;
				this.held.set('beads', index.parts.beads);
				return this.beads;
			})
			.finally(() => {
				this.loading = null;
			});
		return this.loading;
	}

	async conversationPage(name: string): Promise<Letter[]> {
		const got = await this.get(`${BASE}/${name}`);
		if (!Array.isArray(got)) throw new Error('Invalid conversation page');
		return got as Letter[];
	}

	// History: the 200 letters before the oldest one held, or back to `until` (a verdict, bead or link's letter).
	async older(thread: string, opts: { until?: string } = {}): Promise<boolean> {
		const p = this.threads.get(thread);
		if (!p || !p.more) return false;
		const q = opts.until
			? `until=${encodeURIComponent(opts.until)}`
			: `before=${encodeURIComponent(p.letters[0]?.id || '')}`;
		const cut = (await this.get(`${BASE}/thread/${encodeURIComponent(thread)}?${q}`)) as ThreadPart;
		const have = new Set(p.letters.map((l) => l.id));
		this.threads.set(thread, {
			...p,
			letters: [...cut.letters.filter((l) => !have.has(l.id)), ...p.letters],
			more: cut.more
		});
		return true;
	}

	model(): Model | null {
		const index = this.index ?? this.cold;
		if (!index) return null;
		const loose =
			this.held.has('unthreaded') || index.parts.unthreaded ? this.unthreaded : undefined;
		const m = assemble(index, this.threads, loose);
		m.topics = this.topics;
		if (this.yours) m.yours = this.yours;
		if (this.work) m.work = this.work;
		if (this.made) m.made = this.made;
		if (!this.index) m.partial = true;
		return m;
	}
}

// The chain up from an item to its source (the beads' labelled parent map, design §D3), nearest first.
export function ancestors(beads: Beads, id: string): { id: string; edge: string | null }[] {
	const out: { id: string; edge: string | null }[] = [],
		seen = new Set([id]);
	let cur = beads[id];
	while (cur && cur[0] && !seen.has(cur[0])) {
		out.push({ id: cur[0], edge: cur[1] });
		seen.add(cur[0]);
		cur = beads[cur[0]];
	}
	return out;
}

// What hangs directly below an item, oldest first. The parent map is inverted once per beads object (a patch makes a
// new one): a scan of every bead on each press and each selection was most of panelIds' walk.
const below = new WeakMap<Beads, Map<string, string[]>>();
export function children(beads: Beads, id: string): string[] {
	let m = below.get(beads);
	if (!m) {
		m = new Map();
		for (const [k, b] of Object.entries(beads)) {
			if (!b[0]) continue;
			const l = m.get(b[0]);
			if (l) l.push(k);
			else m.set(b[0], [k]);
		}
		for (const l of m.values())
			l.sort((a, c) => String(beads[a][3] || '').localeCompare(String(beads[c][3] || '')));
		below.set(beads, m);
	}
	return m.get(id) || [];
}
