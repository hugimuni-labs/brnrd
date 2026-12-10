// The Work place's lists (PhoneWork), one projection: every thread but the inbox in the column order, split into the
// live ones, quiet and settled. The loom builds the same lists as view/work (board.py work_view, server-ui step 5);
// work.fixture.json holds both builders to one answer.
import { bst, sortThreads } from './order.ts';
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
