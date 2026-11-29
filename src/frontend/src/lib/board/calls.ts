// A call is an open item whose ref is a wish id (board.py calls_of): an ask, or a delivered wish. Both take done/agree
// in one click or correct in the composer, sent as his letter tied to the wish. It collapses once that letter is in
// the ledger (c.closed), or while it is still pending here; nothing else is stored, so a reload shows the same.
import type { Call, Letter, Thread } from './types.ts';
import type { MarkRef } from '../marks.ts';

export type Answer = { verdict: string; at?: string; pending: boolean };

export function answered(c: Call, pending: Letter[]): Answer | null {
	if (c.closed) return { verdict: c.closed.verdict, at: c.closed.at, pending: false };
	const p = pending.find(
		(l) => l.wish === c.wish && l.verdict && (!l.delivery_id || l.delivery_id === c.delivery_id)
	);
	return p ? { verdict: p.verdict!, pending: true } : null;
}

// once per threads array and per calls array: every wish's pips ask both, on every sync
const all = new WeakMap<Thread[], Call[]>(),
	asks = new WeakMap<Call[], Set<string>>();
export const allCalls = (threads: Thread[]): Call[] => {
	let c = all.get(threads);
	if (!c) all.set(threads, (c = threads.flatMap((t) => t.board?.calls || [])));
	return c;
};
export const openAsks = (calls: Call[]): Set<string> => {
	let s = asks.get(calls);
	if (!s)
		asks.set(
			calls,
			(s = new Set(calls.filter((c) => c.kind === 'ask' && !c.closed).map((c) => c.wish)))
		);
	return s;
};

// The inbox's stack is one counted line ("7 ask you · 19 verdicts wait on you") that unfolds the whole stack on a tap;
// only a card he opened stands while folded (ug2om 1: 12 cards in a 34% box hid the pane; wvut8 1: 7 open asks still
// took the inbox's first screen and sliced its last bar).
export type Stack = {
	shown: Call[];
	fold: { asks: number; verdicts: number; answered: number; stale: number } | null;
	// unmarked cards kept behind their own count while the fold is open (his 11986: 290 cards on one tap)
	unmarked: number;
};
export function stack(
	calls: Call[],
	pending: Letter[],
	open: Set<string>,
	unfold: boolean,
	unmark = false
): Stack {
	const stand = (c: Call) => !answered(c, pending) && open.has(c.wish);
	const folded = calls.filter((c) => !stand(c));
	const live = folded.filter((c) => !answered(c, pending));
	const stale = live.filter((c) => c.stale).length;
	const asks = live.filter((c) => c.kind === 'ask').length;
	const behind = (c: Call) => !!c.stale && !answered(c, pending) && !stand(c);
	const tucked = folded.length >= 2 && unfold && !unmark && stale > 0;
	return {
		shown:
			folded.length < 2
				? calls
				: unfold
					? calls.filter((c) => !tucked || !behind(c))
					: calls.filter(stand),
		fold:
			folded.length < 2
				? null
				: {
						asks,
						verdicts: live.length - asks - stale,
						answered: folded.length - live.length,
						stale
					},
		unmarked: tucked ? stale : 0
	};
}

// The letter a press sends. A done on an ask goes as agree: the intake accepts only a delivered wish.
export const verdictLetter = (act: 'done' | 'agree', wish: string) => ({
	body: `${act} &${wish}`,
	wish,
	verdict: 'agree'
});
// A correct click arms the composer; the letter carries verdict=correct while the &ref is still in it.
export const correctDraft = (wish: string) => `Not quite on &${wish}, I think: `;
export const armedVerdict = (armed: string | null, body: string) =>
	armed && body.includes('&' + armed) ? { wish: armed, verdict: 'correct' } : {};

// A card's mark, from the one table: an ask waits for him until answered; a delivery waits to be judged until his
// verdict is in.
export const callMark = (c: Call, answeredYet: boolean): MarkRef =>
	c.kind === 'ask'
		? { kind: 'ask', state: answeredYet ? 'done' : 'open' }
		: { kind: 'delivery', state: answeredYet ? 'done' : 'open' };
