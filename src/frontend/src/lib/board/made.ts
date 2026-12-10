// Made on a phone: finished things by day, a search and one row of chips (self threads/made-screen). The chips come
// from what judged deliveries vary by in the ledger: what was made (the result's kind) and how it was judged. Threads
// are too many for chips (17 among 42 judged on 2026-12-01) and judged work carried no goal, so both go to the search.
import { mark } from '../marks.ts';
import type { Result, Wish } from './types.ts';
import { verdictOf } from './item.ts';
import type { Row, View } from '../views.gen.ts';

export type MadeRow = {
	w: Wish;
	result: Result;
	at: string;
	as?: string;
	resident?: boolean;
	evidence?: string;
};
// A judged delivery's key: its delivery id, else its wish and time. The loom's view/made keys its rows the same way
// (board.py made_key).
export const madeKey = (row: Pick<MadeRow, 'w' | 'result' | 'at'>) =>
	'made:' + (row.result.delivery_id || row.w.wish + row.at);

// Made in the loom's order (server-ui step 6). The loom reads every letter, so it names deliveries judged in a letter
// the web's window does not hold: such a row is rebuilt from its wish. A row the view does not name yet (a verdict
// given since) follows in the web's order rather than vanish. Without a view, the web's own rows stand.
export function madeFromView(
	rows: MadeRow[],
	view: View | null | undefined,
	wishes: Wish[]
): MadeRow[] {
	if (!view) return rows;
	const have = new Map(rows.map((r) => [madeKey(r), r]));
	const named = new Set<string>();
	const out: MadeRow[] = [];
	for (const s of view.sections)
		for (const r of s.rows) {
			if (named.has(r.key)) continue;
			const row = have.get(r.key) ?? fromRow(r, wishes);
			if (!row) continue;
			named.add(r.key);
			out.push(row);
		}
	return [...out, ...rows.filter((r) => !named.has(madeKey(r)))];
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

export type MadeKind = 'code' | 'picture' | 'file' | 'link' | 'letter' | 'other';
export type Chip = { id: string; word: string; axis: 'kind' | 'verdict' };

const IMAGE = /\.(?:png|jpe?g|gif|webp|svg)(?:[?#].*)?$/i;
const KIND_WORD: Record<MadeKind, [string, string]> = {
	code: ['code', 'code'],
	picture: ['picture', 'pictures'],
	file: ['file', 'files'],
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
	if (/^(file|doc|box)$/.test(kind)) return 'file';
	if (/^(url|https?|ui|board)$/.test(kind) || /^https?:\/\//.test(ref)) return 'link';
	if (kind === 'letter') return 'letter';
	return 'other';
}
export const kindName = (k: MadeKind) => KIND_WORD[k][0];

const verdictState = (row: MadeRow) => {
	const v = verdictOf(row.as);
	return v.kind === 'verdict' ? v.state : null;
};

// The chips a person can use: one per value present, and an axis only when it splits the rows.
export function madeChips(rows: MadeRow[]): Chip[] {
	const kinds = (Object.keys(KIND_WORD) as MadeKind[]).filter((k) =>
		rows.some((r) => madeKind(r.result) === k)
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

export function madeFilter(rows: MadeRow[], query: string, chip: Chip | null): MadeRow[] {
	const words = query.toLowerCase().split(/\s+/).filter(Boolean);
	return rows.filter((row) => {
		if (chip?.axis === 'kind' && madeKind(row.result) !== chip.id) return false;
		if (chip?.axis === 'verdict' && verdictState(row) !== chip.id) return false;
		const text = [
			row.result.line,
			row.result.ref,
			row.evidence,
			row.w.line,
			row.w.thread,
			row.w.goal,
			row.w.wish
		]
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
