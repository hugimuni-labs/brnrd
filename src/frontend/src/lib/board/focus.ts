// The first screen's three lists, one projection (rule 5: the number on a switch
// position is the length of the list it opens). Asks and verdicts sit in the
// resident's order: the rank the loom already keeps, else a goal first and then
// the oldest (board.py rank_asks). Work is the same projection as a tree: a
// thread once, under the goal of its oldest unfinished wish. The rows are the
// ledger's goals, in that order, even with nothing under them.
import { allCalls, answered } from './calls.ts';
import { CLOSED } from './item.ts';
import type { Call, Goal, Letter, Thread, Wish } from './types.ts';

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

// A finished result waiting on a verdict is `delivered`. Closed wishes are the same set item.ts exports.
const FINISHED = new Set<string>([...CLOSED, 'delivered']);

export type WorkThread = {
	id: string;
	line: string;
	ask: boolean;
	also: string[];
};

export type WorkGroup = {
	goal: string | null;
	threads: WorkThread[];
};

export type WorkTree = {
	groups: WorkGroup[];
	count: number;
};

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

function unfinishedOf(id: string, wishes: Wish[]): Wish[] {
	return wishes
		.filter((w) => w.thread === id && !FINISHED.has(w.state))
		.sort((a, b) => (a.at ?? '').localeCompare(b.at ?? '') || a.wish.localeCompare(b.wish));
}

// An ask is filed on whichever board holds the call. The thread it marks is the wish's thread.
function askThreads(threads: Thread[], wishes: Wish[], pending: Letter[]): Set<string> {
	const byWish = new Map(wishes.map((w) => [w.wish, w]));
	const ids = new Set<string>();
	for (const t of threads) {
		for (const c of t.board?.calls ?? []) {
			if (c.kind !== 'ask' || c.stale || answered(c, pending)) continue;
			ids.add(byWish.get(c.wish)?.thread || t.id);
		}
	}
	return ids;
}

export function workTree(
	threads: Thread[],
	wishes: Wish[],
	pending: Letter[],
	goals: Pick<Goal, 'id'>[] = []
): WorkTree {
	const byId = new Map(wishes.map((w) => [w.wish, w]));
	const asks = askThreads(threads, wishes, pending);
	const rows: (WorkThread & { goal: string | null; at: string })[] = [];
	for (const t of threads) {
		if (t.status === 'settled' || t.board?.state === 'settled') continue;
		const open = unfinishedOf(t.id, wishes);
		if (!open.length) continue;
		const goal = wishGoal(open[0], byId) ?? null;
		const also: string[] = [];
		for (const w of open.slice(1)) {
			const other = wishGoal(w, byId);
			if (other && other !== goal && !also.includes(other)) also.push(other);
		}
		rows.push({
			id: t.id,
			line: t.board?.why || open[0].line,
			ask: asks.has(t.id),
			also,
			goal,
			at: open[0].at ?? ''
		});
	}
	rows.sort((a, b) => a.at.localeCompare(b.at) || a.id.localeCompare(b.id));
	// The ledger's order, including a goal with nothing under it. A goal that only a wish names follows them.
	const groups: WorkGroup[] = [];
	const byGoal = new Map<string, WorkGroup>();
	for (const g of goals) {
		if (!g.id || byGoal.has(g.id)) continue;
		const group: WorkGroup = { goal: g.id, threads: [] };
		byGoal.set(g.id, group);
		groups.push(group);
	}
	const none: WorkGroup = { goal: null, threads: [] };
	for (const row of rows) {
		const thread: WorkThread = { id: row.id, line: row.line, ask: row.ask, also: row.also };
		if (!row.goal) {
			none.threads.push(thread);
			continue;
		}
		let group = byGoal.get(row.goal);
		if (!group) {
			group = { goal: row.goal, threads: [] };
			byGoal.set(row.goal, group);
			groups.push(group);
		}
		group.threads.push(thread);
	}
	if (none.threads.length) groups.push(none);
	return { groups, count: rows.length };
}
