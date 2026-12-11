// The first screen's three lists, one projection (rule 5: the number on a switch
// position is the length of the list it opens). Asks and verdicts sit in the
// resident's order: the rank the loom already keeps, else a goal first and then
// the oldest (board.py rank_asks).
import { allCalls, answered, callKey } from './calls.ts';
import type { Call, Letter, Thread, Wish } from './types.ts';
import type { View } from '../views.gen.ts';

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
	const byId = new Map(wishes.map((w) => [w.wish, w]));
	return callGoal(call, byId);
}

function callGoal(call: Call, byId: Map<string, Wish>): string | undefined {
	return wishGoal(byId.get(call.wish) ?? byId.get(call.parent ?? ''), byId);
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
	const byId = new Map(wishes.map((w) => [w.wish, w]));
	const cards = live.map((call) => ({
		call,
		thread: home.get(call) ?? 'inbox',
		goal: callGoal(call, byId)
	}));
	return {
		asks: cards.filter((c) => c.call.kind === 'ask').sort(byResident),
		judge: cards.filter((c) => c.call.kind === 'verdict').sort(byResident)
	};
}

// Yours in the loom's order (server-ui step 3): the view's rows, by key, mapped back to the cards focusLists made, so
// YoursCard draws them as before. The cards keep the web's own filter (stale, answered from this page); a card the
// view does not name yet (its thread part arrived first) follows in the web's order rather than vanish.
export function yoursLists(lists: FocusLists, view: View | null | undefined): FocusLists {
	if (!view) return lists;
	const order = new Map<string, number>();
	for (const s of view.sections)
		for (const r of s.rows) if (!order.has(r.key)) order.set(r.key, order.size);
	const rank = (c: FocusCard) => order.get(callKey(c.call)) ?? Number.POSITIVE_INFINITY;
	// Array.sort is stable: the cards the view does not name keep focusLists' order after the rest.
	const by = (a: FocusCard, b: FocusCard) => rank(a) - rank(b) || 0;
	return { asks: [...lists.asks].sort(by), judge: [...lists.judge].sort(by) };
}

// How long a thing has sat: since it arrived, or since the person's last letter about it when that came later.
// A letter of theirs from before it arrived is not a touch of it.
const sat = (c: { at: string; touched_at?: string }) =>
	c.touched_at && c.touched_at > c.at ? c.touched_at : c.at;

// The places' Yours list, asks and verdicts together. With view/yours held, the loom's rank as yoursLists left it
// (the answer to design §7: the phone's Yours in the loom's rank); without, the oldest sat first, as before.
export function placesOrder(lists: FocusLists, ranked: boolean): FocusCard[] {
	const cards = [...lists.asks, ...lists.judge];
	if (ranked) return cards;
	return cards.sort(
		({ call: a }, { call: b }) =>
			sat(a).localeCompare(sat(b)) || a.at.localeCompare(b.at) || a.wish.localeCompare(b.wish)
	);
}

function wishGoal(wish: Wish | undefined, byId: Map<string, Wish>): string | undefined {
	const seen = new Set<string>();
	let cur: Wish | undefined = wish;
	while (cur && !seen.has(cur.wish)) {
		if (cur.goal) return cur.goal;
		seen.add(cur.wish);
		cur = cur.parent ? byId.get(cur.parent) : undefined;
	}
	return undefined;
}
