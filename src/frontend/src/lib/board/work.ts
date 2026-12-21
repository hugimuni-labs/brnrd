// The Work place's lists (PhoneWork), one projection: every thread but the inbox in the column order, split into the
// live ones, quiet and settled. The loom builds the same lists as view/work (board.py work_view, server-ui step 5);
// work.fixture.json holds both builders to one answer.
import { bst, sortThreads } from './order.ts';
import { isAsk, wishState } from './item.ts';
import type { FocusCard } from './focus.ts';
import type { Thread, Wish } from './types.ts';
import type { View } from '../views.gen.ts';

export type WorkWord = 'settled' | 'to judge' | 'working' | 'quiet' | 'waiting';

export type WorkLists = {
	live: Thread[];
	quiet: Thread[];
	settled: Thread[];
	word: (t: Thread) => WorkWord;
};

// The threads a delivery waiting on the person's verdict sits on: the wish's own thread, else the call's home.
export function judgingThreads(judge: FocusCard[], wishes: Wish[]): Set<string> {
	const byWish = new Map(wishes.map((w) => [w.wish, w]));
	return new Set(judge.map(({ thread, call }) => byWish.get(call.wish)?.thread || thread));
}

export function workLists(threads: Thread[], judging: Set<string>): WorkLists {
	const word = (t: Thread): WorkWord => {
		const status = bst(t);
		if (status === 'settled') return 'settled';
		if (judging.has(t.id) || t.row?.some(([, mark]) => mark === 'due')) return 'to judge';
		if (status === 'seated') return 'working';
		if (status === 'quiet') return 'quiet';
		return 'waiting';
	};
	const sorted = sortThreads(threads, new Map());
	return {
		live: sorted.filter((t) => !['quiet', 'settled'].includes(word(t))),
		quiet: sorted.filter((t) => word(t) === 'quiet'),
		settled: sorted.filter((t) => word(t) === 'settled'),
		word
	};
}

const SECTION: Record<string, 'live' | 'quiet' | 'settled'> = {
	live: 'live',
	quiet: 'quiet',
	settled: 'settled'
};

// Work in the loom's order and sections (server-ui step 5): each thread the view names goes where the view puts it,
// in the view's order. A thread the view does not name yet (its index row arrived first) keeps the web's place after
// the named ones, rather than vanish. Without a view, the web's own lists stand.
export function workFromView(lists: WorkLists, view: View | null | undefined): WorkLists {
	if (!view) return lists;
	const place = new Map<string, { section: 'live' | 'quiet' | 'settled'; at: number }>();
	for (const s of view.sections) {
		const section = SECTION[s.id];
		if (!section) continue;
		for (const r of s.rows)
			if (r.key.startsWith('thread:') && !place.has(r.key))
				place.set(r.key.slice('thread:'.length), { section, at: place.size });
	}
	const out: WorkLists = { live: [], quiet: [], settled: [], word: lists.word };
	for (const section of ['live', 'quiet', 'settled'] as const)
		for (const t of lists[section]) out[place.get(t.id)?.section ?? section].push(t);
	const at = (t: Thread) => place.get(t.id)?.at ?? Number.POSITIVE_INFINITY;
	// Array.sort is stable: the threads the view does not name keep the web's order after the rest.
	for (const section of ['live', 'quiet', 'settled'] as const)
		out[section].sort((a, b) => at(a) - at(b) || 0);
	return out;
}

export type WorkWishRow = {
	w: Wish;
	state: 'made' | 'working' | 'yours' | 'waiting' | 'open';
};

export function workGroups(lists: WorkLists, calls: FocusCard[], wishes: Wish[]) {
	const threads = [...lists.live, ...lists.quiet, ...lists.settled];
	const live = new Set(lists.live.map((t) => t.id));
	const working = (t: Thread) => t.strands?.some((s) => s.state === 'working');
	const owners = new Map<string, Thread>();
	for (const t of threads) {
		for (const { wish } of t.opened_for ?? []) {
			if (!owners.has(wish) || working(t)) owners.set(wish, t);
		}
	}
	const threadIndex = new Map(threads.map((t) => [t.id, t]));
	const ownerOf = (w: Wish) =>
		(w.thread && w.thread !== 'inbox' ? threadIndex.get(w.thread) : undefined) ??
		owners.get(w.wish);
	const byWish = new Map(wishes.map((w) => [w.wish, w]));
	const byThread = new Map<string, FocusCard>();
	const byRequest = new Set<string>();
	for (const card of calls) {
		const request = byWish.get(card.call.parent ?? card.call.wish) ?? byWish.get(card.call.wish);
		byRequest.add(request?.wish ?? card.call.wish);
		const home = (request && (ownerOf(request)?.id ?? request.thread)) || card.thread;
		if (!byThread.has(home)) byThread.set(home, card);
	}
	const groups = {
		working: [] as Thread[],
		yours: [] as Thread[],
		waiting: [] as Thread[],
		unstarted: [] as Thread[],
		quiet: [] as Thread[],
		settled: [] as Thread[]
	};
	for (const t of threads) {
		const group =
			bst(t) === 'settled'
				? 'settled'
				: working(t)
					? 'working'
					: byThread.has(t.id)
						? 'yours'
						: t.blocked_on || t.board?.waits || bst(t) === 'waiting'
							? 'waiting'
							: live.has(t.id)
								? 'unstarted'
								: 'quiet';
		groups[group].push(t);
	}
	const byHome = new Map<string, WorkWishRow[]>();
	for (const w of wishes) {
		if (isAsk(w) || wishState(w) === 'done') continue;
		const owner = ownerOf(w);
		const state =
			w.state === 'delivered'
				? 'made'
				: byRequest.has(w.wish) || w.park === 'person'
					? 'yours'
					: w.park === 'stuck'
						? 'waiting'
						: owner && working(owner) && (wishState(w) === 'work' || owners.has(w.wish))
							? 'working'
							: 'open';
		const home = owner && bst(owner) !== 'settled' ? owner.id : 'inbox';
		if (!byHome.has(home)) byHome.set(home, []);
		byHome.get(home)!.push({ w, state });
	}
	const order = { working: 0, yours: 1, waiting: 2, open: 3, made: 4 };
	for (const rows of byHome.values())
		rows.sort(
			(a, b) => order[a.state] - order[b.state] || (b.w.at ?? '').localeCompare(a.w.at ?? '')
		);
	return { ...groups, byThread, byHome };
}

// A wait is an expression from the loom. Only recognized references supply display text.
function waitLabel(wait: string, wishes: ReadonlyMap<string, Wish>): string | undefined {
	const compound = /^(?:any|all|then)\((.*)\)$/.exec(wait);
	if (compound) {
		let depth = 0;
		let start = 0;
		const parts = compound[1];
		for (let i = 0; i < parts.length; i++) {
			if (parts[i] === '(') depth++;
			if (parts[i] === ')') depth--;
			if (parts[i] === ',' && depth === 0) {
				const label = waitLabel(parts.slice(start, i).trim(), wishes);
				if (label) return label;
				start = i + 1;
			}
		}
		return waitLabel(parts.slice(start).trim(), wishes);
	}
	const pr = /^pr:(?:[^#]*?)#(\d+)$/.exec(wait);
	if (pr) return 'PR #' + pr[1];
	const at = /^at:(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/.exec(wait);
	if (at) return 'Until ' + at[1] + ' ' + at[2] + ' UTC';
	if (wait.startsWith('ci:')) return 'a test run';
	if (wait.startsWith('letter:')) return 'a reply';
	if (wait.startsWith('sense:') || wait.startsWith('file:') || wait.startsWith('cond:'))
		return 'a check';
	if (wait.startsWith('wish:')) {
		const words = wishes.get(wait.slice(5))?.line.trim().replace(/\s+/g, ' ');
		if (words) return words.length > 64 ? words.slice(0, 63).trimEnd() + '…' : words;
	}
}

function waitProse(line: string | undefined): string | undefined {
	const words = line?.trim();
	if (!words || /^(?:[\w-]+:|(?:any|all|then)\s*\(|[~/]|\.\.?\/)/i.test(words)) return;
	return words;
}

export function workWait(t: Thread, wishes: ReadonlyMap<string, Wish>): string {
	return (
		waitLabel(t.blocked_on?.trim() ?? '', wishes) ??
		waitProse(t.work?.kind === 'wait' ? t.work.line : undefined) ??
		waitProse(t.board?.why) ??
		'a dependency'
	);
}
