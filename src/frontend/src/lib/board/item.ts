// A wish's marks and its deliveries (self threads/board-focus marks.html): each thing wears its mark from the one
// table (../marks.ts), by kind and state.
import type { Letter, Result, Wish } from './types.ts';
import { mark, type MarkRef } from '../marks.ts';

export const CLOSED = new Set(['accepted', 'dropped', 'declined', 'answered', 'expired']);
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

// The word a person reads for a wish's life: not started, in work, closed (the five stages live in the outline's history).
export const wishWord = (w: Pick<Wish, 'state' | 'verdict'>): string =>
	mark('wish', wishState(w)).word;

// The word for a verdict as the ledger keeps it (accepted, agree, correct, drop...): agreed, corrected, dropped.
export const verdictWord = (as: string | undefined): string =>
	mark('verdict', verdictOf(as).state).word;

// One mark per wish, by what it is: an ask (a wish with a parent), a resident's own step toward a goal (a move), any
// other a wish. An open ask on a wish is its own mark, never the wish's.
export function wishMark(w: Wish): MarkRef {
	const s = wishState(w);
	if (w.parent) return { kind: 'ask', state: s === 'done' ? 'done' : 'open' };
	if (w.goal && !w.yours) return { kind: 'move', state: s };
	return { kind: 'wish', state: s };
}

// A wish's deliveries, newest first: each is one version he judges (11969), with the verdict on it and what he said.
// The loom keeps only the verdict on the newest delivery; an older one shows his letters about it.
type Delivery = {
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
	return verdictOf(d.verdict?.as || d.said.at(-1)?.verdict);
}
// The mark of one verdict word as the ledger keeps it (accepted, agree, correct, drop...); none given is to judge.
export function verdictOf(as: string | undefined): MarkRef & { kind: 'verdict' } {
	if (!as) return { kind: 'verdict', state: 'wait' };
	if (/^(accepted|agree|agreed|done)$/.test(as)) return { kind: 'verdict', state: 'agree' };
	if (/^correct/.test(as)) return { kind: 'verdict', state: 'correct' };
	if (/^(drop|declin)/.test(as)) return { kind: 'verdict', state: 'drop' };
	return { kind: 'verdict', state: 'wait' };
}
