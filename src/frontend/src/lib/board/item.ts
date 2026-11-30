// Distance three, the item view (self threads/board-focus design.md): one item seen in two orders that share one
// selection. Related walks what the ledger links to it, above and below; Time puts it among its thread's letters. Each
// thing wears its mark from the one table (../marks.ts), by kind and state.
import type { Letter, Model, Result, Wish } from './types.ts';
import type { MarkRef } from '../marks.ts';
import { personLabel } from './sides.ts';

export type Order = 'related' | 'time';
export const ORDERS: Order[] = ['time', 'related'];

const CLOSED = new Set(['accepted', 'dropped', 'declined', 'answered', 'expired']);
const STARTED = new Set(['scoped', 'granting', 'delivered']);
// How far along a wish is, by its ledger state: not started, in work, closed. An agreeing or dropping verdict closes
// it; a correcting one sends it back to work (wishes.py keeps that verdict on the wish until the next delivery).
const CLOSING = /^(accepted|agree|agreed|done|drop|declin)/;
export const wishState = (w: Pick<Wish, 'state' | 'verdict'>): 'open' | 'work' | 'done' =>
	CLOSED.has(w.state) || CLOSING.test(w.verdict?.as || '')
		? 'done'
		: STARTED.has(w.state) || /^correct/.test(w.verdict?.as || '')
			? 'work'
			: 'open';

// One mark per wish, by what it is: an ask (a wish with a parent), a resident's own step toward a goal (a move), any
// other a wish. An open ask on a wish is its own mark, never the wish's.
export function wishMark(w: Wish): MarkRef {
	const s = wishState(w);
	if (w.parent) return { kind: 'ask', state: s === 'done' ? 'done' : 'open' };
	if (w.goal && !w.yours) return { kind: 'move', state: s };
	return { kind: 'wish', state: s };
}

// A letter's mark: his, sent until something came of it (a wish, a reply, a filing) and processed after; the
// resident's; or the loom's notice.
export function letterMark(l: Letter): MarkRef {
	if (l.person)
		return {
			kind: 'letter',
			state: l.wishes?.length || l.chatter?.length || l.triage ? 'processed' : 'sent'
		};
	return { kind: 'letter', state: l.notice || l.from === 'loom' ? 'loom' : 'res' };
}

// Who wrote it, and to whom: "Ada to resident", "resident to Ada", "loom to resident".
export function who(l: Letter, names?: Record<string, string>): string {
	if (l.person) return personLabel(l.from, names);
	if (l.notice || l.from === 'loom') return 'loom';
	return 'resident';
}
export function direction(l: Letter, model: Model | null): string {
	const names = model?.person_names,
		from = who(l, names),
		to = String(l.to || '');
	if (l.person) return `${from} to resident`;
	if (to.startsWith('channel:') && model?.person)
		return `${from} to ${personLabel('person:' + model.person, names)}`;
	if (to.startsWith('thread:')) return `${from} to ${to.slice(7)}`;
	return from;
}

// What a person's letter became (dispositions.py), one line each: the wishes it feeds, else chatter, else the triage a
// body wrote (silent, held, correction), else "not filed", in words.
export type Filing = {
	k: 'wish' | 'chatter' | 'silent' | 'held' | 'correction' | 'none';
	text: string;
	mark?: MarkRef;
	at?: string;
	wish?: string;
};
export function filings(l: Letter, model: Model | null): Filing[] {
	const byWish = new Map((model?.wishes || []).map((w) => [w.wish, w]));
	const fed = l.wishes || [];
	if (fed.length)
		return fed.map((x) => {
			const w = byWish.get(x.wish);
			return {
				k: 'wish',
				wish: x.wish,
				mark: w ? wishMark(w) : { kind: 'wish', state: 'open' },
				text: x.line,
				at: w?.at || x.stamps?.[0]?.at
			};
		});
	if (l.chatter?.length)
		return [{ k: 'chatter', text: 'chatter', at: model?.byId.get(l.chatter[0])?.at }];
	const t = String(l.triage || '').trim();
	if (t) {
		const [k, ...rest] = t.split(' ');
		if (k === 'silent' || k === 'held' || k === 'correction')
			return [{ k, text: [k, rest.join(' ')].filter(Boolean).join(' · ') }];
	}
	return [{ k: 'none', text: 'not filed' }];
}

// A wish's deliveries, newest first: each is one version he judges (11969), with the verdict on it and what he said.
// The loom keeps only the verdict on the newest delivery; an older one shows his letters about it.
export type Delivery = {
	result: Result;
	verdict?: { as: string; at: string };
	said: Letter[];
};
export function deliveries(w: Wish, letters: Letter[]): Delivery[] {
	const done = (w.results || []).filter((r) => r.delivered || r.delivery_id);
	const rows = [...done].sort((a, b) => String(b.at || '').localeCompare(String(a.at || '')));
	return rows.map((result, i) => {
		const said = letters.filter(
			(l) =>
				l.person &&
				l.wish === w.wish &&
				l.verdict &&
				(result.delivery_id ? l.delivery_id === result.delivery_id : i === 0 && !l.delivery_id)
		);
		const v = w.verdict;
		const mine = v && (v.delivery_id ? v.delivery_id === result.delivery_id : i === 0);
		return { result, said, verdict: mine ? { as: v.as, at: v.at } : undefined };
	});
}

// The verdict under a delivery: agreed, corrected, dropped, or to judge while none is given.
export function verdictMark(d: Delivery): MarkRef & { kind: 'verdict' } {
	const as = d.verdict?.as || d.said.at(-1)?.verdict;
	if (!as) return { kind: 'verdict', state: 'wait' };
	if (/^(accepted|agree|agreed|done)$/.test(as)) return { kind: 'verdict', state: 'agree' };
	if (/^correct/.test(as)) return { kind: 'verdict', state: 'correct' };
	if (/^(drop|declin)/.test(as)) return { kind: 'verdict', state: 'drop' };
	return { kind: 'verdict', state: 'wait' };
}

// Above a wish: every letter it cites, not only the first (the bead has one parent), oldest first, with the goal it
// serves and, for an ask, the wish it unblocks.
export function cited(w: Wish, model: Model | null): Letter[] {
	const ids = [...new Set((w.says || []).map((s) => s.id))];
	return ids
		.map((id) => model?.byId.get(id))
		.filter((l): l is Letter => !!l)
		.sort((a, b) => a.at.localeCompare(b.at));
}
export const asksOn = (w: Wish, model: Model | null): Wish[] =>
	(model?.wishes || []).filter((x) => x.parent === w.wish);

// Time: the thread the item is read in, and its letters just before and after. A letter is read in the column it was
// pressed in when it sits there, else its own thread before the inbox; a wish in its thread.
export function threadOf(
	item: { letter?: Letter; wish?: Wish },
	col: string | null
): string | null {
	if (item.wish) return item.wish.thread || null;
	const ts = item.letter?.threads || [];
	if (col && ts.includes(col)) return col;
	return ts.find((t) => t !== 'inbox') || ts[0] || null;
}
export function around(
	letters: Letter[],
	thread: string | null,
	at: string,
	id: string,
	before = 2,
	after = 5
): { before: Letter[]; after: Letter[] } {
	if (!thread) return { before: [], after: [] };
	const here = letters.filter((l) => l.id !== id && (l.threads || []).includes(thread));
	const cut = here.findIndex((l) => l.at > at);
	const i = cut < 0 ? here.length : cut;
	return { before: here.slice(Math.max(0, i - before), i), after: here.slice(i, i + after) };
}
