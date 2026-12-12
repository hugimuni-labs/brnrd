import { deepEqual, equal, ok } from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { focusLists, placesOrder, yoursLists } from './focus.ts';
import type { Call, Letter, Thread, Wish } from './types.ts';

const call = (wish: string, o: Partial<Call> = {}): Call => ({
	kind: 'ask',
	wish,
	line: wish,
	at: '2026-11-30T12:00:00Z',
	...o
});
const thread = (id: string, calls: Call[]): Thread => ({ id, board: { calls } });
const wish = (id: string, goal?: string): Wish => ({
	wish: id,
	line: id,
	state: 'open',
	stamps: [],
	goal
});

// A closed ask, a stale verdict, and one the person just answered stay out of
// both lists. What remains is the literal order and the literal counts.
const growth = call('w-growth', {
	rank: 1,
	at: '2026-11-28T10:00:00Z',
	why: 'first: nothing on growth moves without it',
	line: 'Four people to write to.'
});
const live = call('w-live', {
	rank: 2,
	at: '2026-11-30T16:41:00Z',
	why: 'second: a worker is stopped on it now',
	line: 'A page opens by its link alone.'
});
const answeredAsk = call('w-done', { at: '2026-11-01T00:00:00Z' });
const withGoal = call('w-goal', {
	kind: 'verdict',
	at: '2026-11-20T10:00:00Z',
	line: 'Where the appeal comes from.'
});
const older = call('w-late', {
	kind: 'verdict',
	at: '2026-11-01T10:00:00Z',
	line: 'The iMac has room.'
});
const newer = call('w-page', {
	kind: 'verdict',
	at: '2026-11-30T17:03:00Z',
	line: 'The board puts goals in focus.'
});
const stale = call('w-old', { kind: 'verdict', stale: true, at: '2026-10-01T00:00:00Z' });
const pending: Letter[] = [
	{
		id: 'letter:a',
		at: '2026-11-30T18:00:00Z',
		from: 'person:arseni',
		body: 'done',
		wish: 'w-sent',
		verdict: 'agree'
	}
];
const sent = call('w-sent', { at: '2026-11-02T00:00:00Z' });

const threads = [
	thread('first-people', [growth]),
	thread('live-pages', [live, sent]),
	thread('setup-flow', [answeredAsk]),
	thread('positioning', [withGoal]),
	thread('disk-room', [older]),
	thread('board-focus', [newer]),
	thread('wake-noise', [stale])
];
answeredAsk.closed = { verdict: 'agree', letter: 'letter:z', at: '2026-11-02T00:00:00Z' };
const wishes = [wish('w-growth', 'growth'), wish('w-goal', 'ownership')];

test('asks are newest first, verdicts keep resident order, and counts match', () => {
	const lists = focusLists(threads, wishes, pending);
	deepEqual(
		lists.asks.map((c) => c.call.wish),
		['w-live', 'w-growth'],
		'newest ask before the older high-ranked ask'
	);
	deepEqual(
		lists.judge.map((c) => c.call.wish),
		['w-goal', 'w-late', 'w-page'],
		'a goal first, then the oldest; the newer one with no goal is last'
	);
	equal(lists.asks.length, 2);
	equal(lists.judge.length, 3);
	equal(lists.asks.find((c) => c.call.wish === 'w-growth')?.goal, 'growth');
	equal(lists.asks.find((c) => c.call.wish === 'w-growth')?.thread, 'first-people');
	ok(!lists.asks.some((c) => c.call.wish === 'w-done' || c.call.wish === 'w-sent'));
	ok(!lists.judge.some((c) => c.call.wish === 'w-old'));
});

// The same board the loom's yours_view is held to (tests/test_views.py): one fixture, one answer, two builders.
test('focusLists gives the shared fixture its expected lists, as the loom view/yours does', () => {
	const fx = JSON.parse(readFileSync(new URL('./yours.fixture.json', import.meta.url), 'utf8')) as {
		threads: Thread[];
		wishes: Wish[];
		pending: Letter[];
		expect: Record<'asks' | 'judge', { wish: string; thread: string; goal?: string }[]>;
	};
	const lists = focusLists(fx.threads, fx.wishes, fx.pending);
	const flat = (cards: typeof lists.asks) =>
		cards.map((c) => ({
			wish: c.call.wish,
			thread: c.thread,
			...(c.goal ? { goal: c.goal } : {})
		}));
	deepEqual(flat(lists.asks), fx.expect.asks);
	deepEqual(flat(lists.judge), fx.expect.judge);
});

// server-ui step 3: with view/yours held, Yours draws in the view's order; the web's own filter still drops what
// this page answered, and a card the view does not name yet follows instead of vanishing.
test('yoursLists orders the cards by the view, keeps unnamed ones after', () => {
	const a = call('w-a', { rank: 1 });
	const b = call('w-b', { rank: 2 });
	const c = call('w-c', { rank: 3 });
	const v = call('w-v', { kind: 'verdict' });
	const lists = focusLists([thread('t', [a, b, c, v])], [], []);
	const row = (wish: string) => ({
		key: `call:${wish}:`,
		kind: 'ask',
		mark: { kind: 'ask', state: 'open' },
		title: wish
	});
	const view = {
		view: 'yours',
		v: 1,
		at: '2026-12-10T12:00:00Z',
		title: 'Yours',
		sections: [
			{ id: 'asks', title: 'Things only you have', rows: [row('w-b'), row('w-gone'), row('w-a')] },
			{ id: 'judge', title: 'Work to judge', rows: [row('w-v')] }
		]
	};
	const got = yoursLists(lists, view);
	deepEqual(
		got.asks.map((x) => x.call.wish),
		['w-b', 'w-a', 'w-c']
	);
	deepEqual(
		got.judge.map((x) => x.call.wish),
		['w-v']
	);
	equal(yoursLists(lists, undefined), lists);
});

// The places' Yours keeps the view order; its fallback also puts newest asks first.
test('placesOrder keeps the view order and newest-first asks without one', () => {
	const late = call('w-late', { rank: 1, at: '2026-12-02T00:00:00Z' });
	const early = call('w-early', { rank: 2, at: '2026-12-01T00:00:00Z' });
	const touched = call('w-touched', {
		kind: 'verdict',
		at: '2026-11-01T00:00:00Z',
		touched_at: '2026-12-03T00:00:00Z'
	});
	const lists = focusLists([thread('t', [late, early, touched])], [], []);
	deepEqual(
		placesOrder(lists, true).map((x) => x.call.wish),
		['w-late', 'w-early', 'w-touched']
	);
	deepEqual(
		placesOrder(lists, false).map((x) => x.call.wish),
		['w-late', 'w-early', 'w-touched']
	);
});

test('asks are newest first without a view, regardless of resident rank or touch', () => {
	const old = call('old', {
		at: '2026-11-01T00:00:00Z',
		rank: 1,
		touched_at: '2026-12-12T00:00:00Z'
	});
	const fresh = call('fresh', { at: '2026-12-11T00:00:00Z', rank: 99 });
	const undated = call('undated', { at: '', rank: 0 });
	const lists = focusLists([thread('t', [old, fresh, undated])], [], []);
	deepEqual(
		lists.asks.map((x) => x.call.wish),
		['fresh', 'old', 'undated']
	);
	deepEqual(
		placesOrder(lists, false).map((x) => x.call.wish),
		['fresh', 'old', 'undated']
	);
});
