// The first screen's three lists, one projection (rule 5: the number on a switch
// position is the length of the list it opens). Asks and verdicts sit in the
// resident's order: the rank the loom already keeps, else a goal first and then
// the oldest (board.py rank_asks).
import { allCalls, answered } from './calls.ts';
import type { Call, Letter, Thread, Wish } from './types.ts';

export type Place = 'work' | 'asks' | 'judge';

export type FocusCard = {
	call: Call;
	thread: string;
	goal?: string;
};

export type FocusLists = {
	asks: FocusCard[];
	judge: FocusCard[];
};

export function goalOf(call: Call, wishes: Wish[]): string | undefined {
	const own = wishes.find((w) => w.wish === call.wish);
	if (own?.goal) return own.goal;
	const parent = call.parent ? wishes.find((w) => w.wish === call.parent) : undefined;
	return parent?.goal || undefined;
}

const byResident = (a: FocusCard, b: FocusCard) => {
	const ra = a.call.rank ?? Number.POSITIVE_INFINITY;
	const rb = b.call.rank ?? Number.POSITIVE_INFINITY;
	if (ra !== rb) return ra - rb;
	const ga = a.goal ? 0 : 1;
	const gb = b.goal ? 0 : 1;
	if (ga !== gb) return ga - gb;
	return a.call.at.localeCompare(b.call.at) || a.call.wish.localeCompare(b.call.wish);
};

export function focusLists(threads: Thread[], wishes: Wish[], pending: Letter[]): FocusLists {
	const home = new Map<Call, string>();
	for (const t of threads) for (const c of t.board?.calls ?? []) home.set(c, t.id);
	const live = allCalls(threads).filter((c) => !c.stale && !answered(c, pending));
	const cards = live.map((call) => ({
		call,
		thread: home.get(call) ?? 'inbox',
		goal: goalOf(call, wishes)
	}));
	return {
		asks: cards.filter((c) => c.call.kind === 'ask').sort(byResident),
		judge: cards.filter((c) => c.call.kind === 'verdict').sort(byResident)
	};
}
