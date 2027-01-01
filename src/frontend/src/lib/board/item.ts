// A wish's marks and its deliveries (self threads/board-focus marks.html): each thing wears its mark from the one
// table (../marks.ts), by kind and state.
import type { MadeRow } from './made.ts';
import type { Letter, Result, Wish } from './types.ts';
import { mark, type MarkRef } from '../marks.ts';

export const CLOSED = new Set(['accepted', 'dropped', 'declined', 'answered', 'expired']);
const STARTED = new Set(['scoped', 'granting', 'delivered']);
// How far along a wish is, by its ledger state: not started, in work, closed. An agreeing or dropping verdict closes
// it; a correcting one sends it back to work (wishes.py keeps that verdict on the wish until the next delivery).
const CLOSING = /^(accepted|agree|agreed|done|drop|declin)/;
export const wishState = (w: Pick<Wish, 'state' | 'verdict'>): 'open' | 'work' | 'done' =>
	CLOSED.has(w.state) || (!w.verdict?.delivery_only && CLOSING.test(w.verdict?.as || ''))
		? 'done'
		: STARTED.has(w.state) || /^correct/.test(w.verdict?.as || '')
			? 'work'
			: 'open';

// The word a person reads for a wish's life: not started, in work, closed (the five stages live in the outline's history).
export const wishWord = (w: Pick<Wish, 'state' | 'verdict'>): string =>
	mark('wish', wishState(w)).word;

// The word for a verdict as the ledger keeps it (accepted, agree, correct, drop...): agreed, corrected, dropped.
export function verdictWord(as: string | undefined): string {
	const v = verdictOf(as);
	return v.kind === 'verdict' ? mark(v.kind, v.state).word : mark('delivery', 'open').word;
}

// An ask is a wish the resident asked a person: the ask verb's fact is from:resident (the loom's own rule,
// wishes.py: "an ask is sender == resident"). A sub-wish (from person or self, under a parent) is never an ask.
export const isAsk = (w: Pick<Wish, 'sender' | 'internal_assignment'>): boolean =>
	w.sender === 'resident' && !w.internal_assignment;

// One mark per wish, by what it is: an ask, a resident's own step toward a goal (a move), any other a wish. An open
// ask on a wish is its own mark, never the wish's. A sub-wish with a parent keeps the mark it would have without it.
export function wishMark(w: Wish): MarkRef {
	const s = wishState(w);
	if (isAsk(w)) return { kind: 'ask', state: s === 'done' ? 'done' : 'open' };
	if (w.goal && !w.yours) return { kind: 'move', state: s };
	return { kind: 'wish', state: s };
}

// A sub-wish filed under a parent wish that is not an ask: the resident handed it to a thread. The chat names it
// "handoff → <thread>" and links it up to its parent wish.
export function wishHandoff(
	w: Pick<Wish, 'sender' | 'parent' | 'thread' | 'internal_assignment'>
): { thread: string; parent: string } | null {
	return w.parent && !isAsk(w) ? { thread: w.thread ?? '', parent: w.parent } : null;
}

// A wish's deliveries, newest first: each is one version he judges (11969), with the verdict on it and what he said.
// The loom keeps only the verdict on the newest delivery; an older one shows his letters about it.
type Delivery = {
	result: Result;
	verdict?: { as: string; at: string };
	said: Letter[];
};
export function deliveries(w: Wish, letters: Letter[]): Delivery[] {
	const all = w.results || [];
	// a result noted first and delivered in a second step is one delivery, not two (his screenshot, 2026-12-23)
	const noted = (r: Result) =>
		r.delivered === false &&
		all.some((d) => d.delivered && d.ref === r.ref && String(d.at || '') >= String(r.at || ''));
	const done = all.filter((r) => (r.delivered || r.delivery_id) && !noted(r));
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
		return {
			result,
			said,
			verdict: mine
				? { as: v.as, at: v.at }
				: result.decision
					? { as: result.decision, at: result.decision_at ?? said.at(-1)?.at ?? '' }
					: undefined
		};
	});
}

export function residentClose(w: Wish) {
	const v = w.verdict;
	return v?.as === 'accepted' && v.evidence === 'implied' && v.writer?.startsWith('strand:')
		? v
		: undefined;
}

// An ask the resident closed on the person's own letter (wish <ask> --met letter:<id>, #3077): the board says
// "answered in your message at 15:50" and offers an undo, which reopens the ask.
export function answeredInLetter(w: Wish) {
	const v = w.verdict;
	return v?.as === 'answered' && v.evidence === 'letter' && v.writer?.startsWith('strand:')
		? v
		: undefined;
}

// The evident judgments, newest first. Older results rely on their scoped verdict letters.
export function judgedDeliveries(wishes: Wish[], letters: Letter[]): MadeRow[] {
	const byWish = new Map<string, Letter[]>();
	for (const letter of letters) {
		if (!letter.person || !letter.wish || !letter.verdict) continue;
		const list = byWish.get(letter.wish);
		if (list) list.push(letter);
		else byWish.set(letter.wish, [letter]);
	}
	return wishes
		.flatMap<MadeRow>((w) => {
			const rows = deliveries(w, byWish.get(w.wish) ?? []);
			const close = residentClose(w);
			if (close) {
				const result = rows.find((d) => d.verdict)?.result ?? {};
				return [{ w, result, at: close.at, evidence: close.ref, resident: true }];
			}
			return rows.flatMap((d) => {
				const at = d.verdict?.at || d.said.at(-1)?.at;
				const as = d.verdict?.as || d.said.at(-1)?.verdict;
				return at && verdictMark(d).kind === 'verdict' ? [{ w, result: d.result, at, as }] : [];
			});
		})
		.sort((a, b) => b.at.localeCompare(a.at));
}

// The verdict under a delivery: agreed, corrected, dropped, or to judge while none is given.
export function verdictMark(d: Delivery): Extract<MarkRef, { kind: 'verdict' | 'delivery' }> {
	return verdictOf(d.verdict?.as || d.said.at(-1)?.verdict);
}
// The mark of one verdict word as the ledger keeps it (accepted, agree, correct, drop...); none given is to judge.
export function verdictOf(
	as: string | undefined
): Extract<MarkRef, { kind: 'verdict' | 'delivery' }> {
	if (!as) return { kind: 'delivery', state: 'open' };
	if (/^(accepted|agree|agreed|done)$/.test(as)) return { kind: 'verdict', state: 'agree' };
	if (/^correct/.test(as)) return { kind: 'verdict', state: 'correct' };
	if (/^(drop|declin)/.test(as)) return { kind: 'verdict', state: 'drop' };
	return { kind: 'delivery', state: 'open' };
}
