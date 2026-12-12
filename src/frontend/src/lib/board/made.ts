// Made on a phone: finished things by day, a search and one row of chips (self threads/made-screen). The chips come
// from what judged deliveries vary by in the ledger: what was made (the result's kind) and how it was judged. Threads
// are too many for chips (17 among 42 judged on 2026-12-01) and judged work carried no goal, so both go to the search.
import { mark } from '../marks.ts';
import type { Letter, Result, Wish } from './types.ts';
import { judgedDeliveries, verdictOf } from './item.ts';
import type { Row, View } from '../views.gen.ts';

export type MadeRow = {
	w: Wish;
	result: Result;
	at: string;
	as?: string;
	resident?: boolean;
	evidence?: string;
};
// A thing a resident letter carried to a person, read for itself (self threads/made-shelf): a live page, a file on
// GitHub meant for reading or looking at, a file attached. One row per thing, at its latest send; the loom's view
// adds a page's or a self file's own title, and says when a page is gone (then there is no url: the letter opens).
export type Sent = {
	key: string;
	kind: 'page' | 'file' | 'picture';
	title: string;
	url?: string;
	sha?: string;
	letter: string;
	thread: string;
	gone?: string;
};
export type SentRow = { sent: Sent; at: string };
// What Made lists: a judged delivery or a thing sent to read.
export type Made = MadeRow | SentRow;
export const isSent = (row: Made): row is SentRow => 'sent' in row;

// A judged delivery's key: its delivery id, else its wish and time; a sent thing's own key. The loom's view/made keys
// its rows the same way (board.py made_key).
export const madeKey = (row: Pick<MadeRow, 'w' | 'result' | 'at'> | SentRow) =>
	'sent' in row ? row.sent.key : 'made:' + (row.result.delivery_id || row.w.wish + row.at);

// The same rule as the loom's (board.py SENT_PAGE, SENT_FILE, _sent_in, sent_rows); made.fixture.json holds both.
const SENT_PAGE = /https?:\/\/[^\s/()<>]+\/p\/([A-Za-z0-9_-]{43})(?![A-Za-z0-9_-])/g;
const SENT_FILE = /https:\/\/github\.com\/([\w.-]+\/[\w.-]+)\/blob\/[^\s/]+\/([^\s()<>[\]"'`#?]+)/g;
const SENT_READ = /\.(md|html?|pdf|txt|csv|png|jpe?g|gif|webp|svg|mp4|mov|webm)$/i;
const SENT_PICTURE = /\.(png|jpe?g|gif|webp|svg)$/i;
const SENT_TITLE = 200;
const trimEnd = (path: string) => path.replace(/[.,;:!]+$/, '');

type Thing = Omit<Sent, 'letter' | 'thread' | 'title'> & { fold: string; name?: string };
function sentIn(letter: Letter): (Thing & { title: string })[] {
	const body = letter.body ?? '';
	const found = new Map<string, Thing>();
	const pages = [letter.page?.url ?? '', ...[...body.matchAll(SENT_PAGE)].map((m) => m[0])];
	for (const url of pages) {
		const m = new RegExp(`^${SENT_PAGE.source}$`).exec(url);
		const key = m && `made:page:${m[1]}`;
		if (m && key && !found.has(key)) found.set(key, { key, kind: 'page', url, fold: m[1] });
	}
	for (const m of body.matchAll(SENT_FILE)) {
		const path = trimEnd(m[2]);
		const key = `made:file:${m[1]}/${path}`;
		if (!SENT_READ.test(path) || found.has(key)) continue;
		const url = m[0].slice(0, m[0].length - m[2].length) + path;
		const kind = SENT_PICTURE.test(path) ? 'picture' : 'file';
		found.set(key, { key, kind, url, fold: path, name: path.split('/').at(-1) });
	}
	for (const blob of letter.blobs ?? []) {
		const key = `made:blob:${blob.sha}`;
		if (!/^[0-9a-f]{64}$/.test(blob.sha) || found.has(key)) continue;
		const kind = blob.mime.startsWith('image/') ? 'picture' : 'file';
		found.set(key, { key, kind, sha: blob.sha, fold: blob.sha, name: blob.name ?? '' });
	}
	const line = body
		.split('\n')
		.map((l) => l.trim())
		.find(Boolean);
	const first = (line ?? '')
		.replace(/^#+/, '')
		.trim()
		.replace(/:+$/, '')
		.trim()
		.slice(0, SENT_TITLE);
	// One thing: the letter's first line names it. Several: each its own name, where it has one.
	return [...found.values()].map(({ name, ...thing }) => ({
		...thing,
		title: (found.size === 1 || thing.kind === 'page' ? first : name || first) || thing.kind
	}));
}

// The page token or file path a judged delivery's ref names, to meet the same thing sent by letter (board.py _folds).
function folds(result: Result): string | undefined {
	const ref = result.ref ?? '';
	const page = new RegExp(SENT_PAGE.source).exec(ref);
	if (page) return page[1];
	const file = new RegExp(SENT_FILE.source).exec(ref);
	if (file) return trimEnd(file[2]);
	if (SENT_READ.test(ref) && !/^[a-z]+:/.test(ref)) return ref.replace(/^[./]+/, '');
	return undefined;
}

// Each thing a resident letter to a person's channel carried, once, at its latest send. A thing a judged delivery
// already names stays that row (the verdict is the stronger fact).
export function sentThings(letters: Letter[], judged: MadeRow[], inbox = 'inbox'): SentRow[] {
	const named = new Set(judged.map((r) => folds(r.result)).filter(Boolean));
	const out = new Map<string, SentRow>();
	const sorted = [...letters].sort((a, b) => String(a.at ?? '').localeCompare(String(b.at ?? '')));
	for (const letter of sorted) {
		if (letter.person || letter.notice || !String(letter.to ?? '').startsWith('channel:')) continue;
		for (const { fold, ...thing } of sentIn(letter)) {
			if (named.has(fold)) continue;
			const sent = { ...thing, letter: letter.id, thread: letter.threads?.[0] ?? inbox };
			out.set(thing.key, { sent, at: letter.at });
		}
	}
	return newestFirst([...out.values()]);
}

// Newest first, and two rows of one moment by key, as the loom orders its view (made_view): code points, as Python
// compares strings, never the locale's order.
const cmp = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
const newestFirst = <T extends Made>(rows: T[]) =>
	rows.sort((a, b) => cmp(b.at, a.at) || cmp(madeKey(b), madeKey(a)));

// Made as the web builds it from the letters and wishes it holds: judged deliveries and things sent to read.
export function madeRows(wishes: Wish[], letters: Letter[]): Made[] {
	const judged = judgedDeliveries(wishes, letters);
	return newestFirst<Made>([...judged, ...sentThings(letters, judged)]);
}

// Made in the loom's order (server-ui step 6). The loom reads every letter, so it names deliveries judged in a letter
// the web's window does not hold: such a row is rebuilt from its wish. A row the view does not name yet (a verdict
// given since) follows in the web's order rather than vanish. Without a view, the web's own rows stand.
// A sent thing always comes from the view: it holds the thing's own title and knows a page that is gone.
export function madeFromView(rows: Made[], view: View | null | undefined, wishes: Wish[]): Made[] {
	if (!view) return rows;
	const have = new Map(rows.map((r) => [madeKey(r), r]));
	const named = new Set<string>();
	const out: Made[] = [];
	for (const s of view.sections)
		for (const r of s.rows) {
			if (named.has(r.key)) continue;
			const row = fromSentRow(r) ?? have.get(r.key) ?? fromRow(r, wishes);
			if (!row) continue;
			named.add(r.key);
			out.push(row);
		}
	return [...out, ...rows.filter((r) => !named.has(madeKey(r)))];
}

const SENT_KINDS = new Set(['page', 'file', 'picture']);
function fromSentRow(r: Row): SentRow | undefined {
	if (!r.at || !r.letter || !SENT_KINDS.has(r.kind)) return undefined;
	const sha = r.key.startsWith('made:blob:') ? r.key.slice('made:blob:'.length) : undefined;
	const sent: Sent = {
		key: r.key,
		kind: r.kind as Sent['kind'],
		title: r.title,
		letter: r.letter,
		thread: r.open?.id ?? 'inbox',
		...(r.url ? { url: r.url } : {}),
		...(sha ? { sha } : {}),
		...(r.line ? { gone: r.line } : {})
	};
	return { sent, at: r.at };
}

function fromRow(r: Row, wishes: Wish[]): MadeRow | undefined {
	const at = r.at;
	if (!at || !r.key.startsWith('made:')) return undefined;
	const id = r.key.slice('made:'.length);
	const made = (w: Wish, result: Result): MadeRow =>
		r.kind === 'closed'
			? { w, result, at, resident: true, evidence: r.line?.split(' · ')[1] }
			: { w, result, at, as: r.mark.state };
	for (const w of wishes) {
		const result = (w.results ?? []).find((x) => x.delivery_id === id);
		if (result) return made(w, result);
	}
	const w = wishes.find((x) => id === x.wish + at);
	if (!w) return undefined;
	const done = (w.results ?? []).filter((x) => x.delivered || x.delivery_id);
	const newest = [...done].sort((a, b) => String(b.at ?? '').localeCompare(String(a.at ?? '')))[0];
	return made(w, newest ?? {});
}

export type MadeKind = 'code' | 'page' | 'picture' | 'file' | 'link' | 'letter' | 'other';
export type Chip = { id: string; word: string; axis: 'kind' | 'verdict' };

const IMAGE = /\.(?:png|jpe?g|gif|webp|svg)(?:[?#].*)?$/i;
// In the order the chips show them: what was made to read first (self threads/made-shelf, step 2).
const KIND_WORD: Record<MadeKind, [string, string]> = {
	page: ['page', 'pages'],
	file: ['file', 'files'],
	picture: ['picture', 'pictures'],
	code: ['code', 'code'],
	link: ['link', 'links'],
	letter: ['letter', 'letters'],
	other: ['result', 'other']
};

// The ledger's result kinds (wish --result pr:, commit:, file:, url:, letter: ...) folded into what a person sees.
export function madeKind(r: Result): MadeKind {
	const kind = r.kind ?? '';
	const ref = r.ref ?? '';
	if (/^(pr|commit|sha|self|ci)$/.test(kind)) return 'code';
	// a round is a picture or a page sent to him; the letter that carried it holds which
	if (kind === 'round') return 'picture';
	if (IMAGE.test(ref)) return 'picture';
	if (new RegExp(SENT_PAGE.source).test(ref)) return 'page';
	if (/^(file|doc|box)$/.test(kind)) return 'file';
	if (/^(url|https?|ui|board)$/.test(kind) || /^https?:\/\//.test(ref)) return 'link';
	if (kind === 'letter') return 'letter';
	return 'other';
}
export const kindName = (k: MadeKind) => KIND_WORD[k][0];
// What a row is, judged or sent: a sent thing is what its link or file was.
export const rowKind = (row: Made): MadeKind =>
	isSent(row) ? row.sent.kind : madeKind(row.result);

const verdictState = (row: Made) => {
	if (isSent(row)) return null;
	const v = verdictOf(row.as);
	return v.kind === 'verdict' ? v.state : null;
};

// The chips a person can use: one per value present, and an axis only when it splits the rows.
export function madeChips(rows: Made[]): Chip[] {
	const kinds = (Object.keys(KIND_WORD) as MadeKind[]).filter((k) =>
		rows.some((r) => rowKind(r) === k)
	);
	const verdicts = (['agree', 'correct', 'drop'] as const).filter((s) =>
		rows.some((r) => verdictState(r) === s)
	);
	return [
		...(kinds.length > 1
			? kinds.map((k): Chip => ({ id: k, word: KIND_WORD[k][1], axis: 'kind' }))
			: []),
		...(verdicts.length > 1
			? verdicts.map((s): Chip => ({ id: s, word: mark('verdict', s).word, axis: 'verdict' }))
			: [])
	];
}

export function madeFilter<T extends Made>(rows: T[], query: string, chip: Chip | null): T[] {
	const words = query.toLowerCase().split(/\s+/).filter(Boolean);
	return rows.filter((row) => {
		if (chip?.axis === 'kind' && rowKind(row) !== chip.id) return false;
		if (chip?.axis === 'verdict' && verdictState(row) !== chip.id) return false;
		const text = (
			isSent(row)
				? [row.sent.title, row.sent.url, row.sent.thread, row.sent.kind]
				: [
						row.result.line,
						row.result.ref,
						row.evidence,
						row.w.line,
						row.w.thread,
						row.w.goal,
						row.w.wish
					]
		)
			.filter(Boolean)
			.join(' ')
			.toLowerCase();
		return words.every((word) => text.includes(word));
	});
}

// A day's heading: today, yesterday, else the date (UTC, as the ledger keeps it).
export function dayWord(day: string, now = Date.now()): string {
	const today = new Date(now).toISOString().slice(0, 10);
	const yesterday = new Date(now - 86_400_000).toISOString().slice(0, 10);
	if (day === today) return 'today';
	if (day === yesterday) return 'yesterday';
	return new Date(day + 'T00:00:00Z').toLocaleDateString('en-GB', {
		day: 'numeric',
		month: 'short',
		timeZone: 'UTC'
	});
}

// A wish's rounds (self threads/made-screen, step 3): each picture or page sent to him for it is a
// wish.result of kind round whose ref is the letter that carried it, oldest first. The accepted
// one is the round a delivery names (wish --result round:<letter id>); the others are earlier.
export type Round = { n: number; ref: string; line: string; at: string; accepted: boolean };
export function rounds(w: Wish | undefined): Round[] {
	const all = (w?.results ?? []).filter((r) => r.kind === 'round' && r.ref);
	const accepted = new Set(all.filter((r) => r.delivered).map((r) => r.ref));
	const seen = new Map<string, Round>();
	for (const r of [...all].sort((a, b) => String(a.at ?? '').localeCompare(String(b.at ?? '')))) {
		if (seen.has(r.ref!)) continue;
		seen.set(r.ref!, {
			n: seen.size + 1,
			ref: r.ref!,
			line: r.line ?? '',
			at: r.at ?? '',
			accepted: accepted.has(r.ref!)
		});
	}
	return [...seen.values()];
}
