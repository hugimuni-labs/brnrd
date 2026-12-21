import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { focusLists } from './focus.ts';
import { judgingThreads, workFromView, workLists, workWait, workGroups } from './work.ts';
import type { Thread, Wish } from './types.ts';
import type { View } from '../views.gen.ts';

type Fixture = {
	threads: Thread[];
	wishes: Wish[];
	expect: Record<'live' | 'quiet' | 'settled', string[]> & { words: Record<string, string> };
};
const fx = JSON.parse(
	readFileSync(new URL('./work.fixture.json', import.meta.url), 'utf8')
) as Fixture;
const lists = () =>
	workLists(fx.threads, judgingThreads(focusLists(fx.threads, fx.wishes, []).judge, fx.wishes));
const ids = (ts: Thread[]) => ts.map((t) => t.id);

// The same board the loom's work_view is held to (tests/test_views.py): one fixture, one answer, two builders.
test('workLists gives the shared fixture its expected lists, as the loom view/work does', () => {
	const got = lists();
	deepEqual(ids(got.live), fx.expect.live);
	deepEqual(ids(got.quiet), fx.expect.quiet);
	deepEqual(ids(got.settled), fx.expect.settled);
	const words = Object.fromEntries(
		[...got.live, ...got.quiet, ...got.settled].map((t) => [t.id, got.word(t)])
	);
	deepEqual(words, fx.expect.words);
});

// server-ui step 5: with view/work held, Work draws in the view's order and sections; a thread the view does not
// name yet follows in the web's order instead of vanishing.
test('workFromView orders and places the threads by the view, keeps unnamed ones after', () => {
	const row = (id: string) => ({
		key: `thread:${id}`,
		kind: 'thread',
		mark: { kind: 'thread', state: 'one' },
		title: id
	});
	const view: View = {
		view: 'work',
		v: 1,
		at: '2026-12-10T00:00:00Z',
		title: 'Work',
		sections: [
			{ id: 'live', title: 'Threads', rows: ['stalled', 'old-seat', 'shelf-old'].map(row) },
			{ id: 'quiet', title: 'Quiet', rows: ['new-seat'].map(row) }
		]
	};
	const got = workFromView(lists(), view);
	const rest = fx.expect.live.filter((id) => !['stalled', 'old-seat', 'new-seat'].includes(id));
	deepEqual(ids(got.live), ['stalled', 'old-seat', 'shelf-old', ...rest]);
	deepEqual(ids(got.quiet), ['new-seat', 'shelf-new']);
	deepEqual(ids(got.settled), ['done-thing']);
	const plain = lists();
	equal(workFromView(plain, null), plain);
});

test('Work translates wait references without exposing unresolved expressions', () => {
	const wishes = new Map([
		['w-dep', { wish: 'w-dep', line: 'Ship the sample', state: 'heard', stamps: [] }],
		['w-long', { wish: 'w-long', line: 'a'.repeat(90), state: 'heard', stamps: [] }]
	]);
	const cases = [
		['pr:hugimuni-labs/brnrd#3297', 'PR #3297'],
		['ci:hugimuni-labs/brnrd@abcd', 'a test run'],
		['at:2026-12-27T13:45:59Z', 'Until 2026-12-27 13:45 UTC'],
		['wish:w-dep', 'Ship the sample'],
		['wish:w-long', 'a'.repeat(63) + '…'],
		['wish:w-missing', 'a dependency'],
		['letter:any', 'a reply'],
		['sense:relay~/ready/', 'a check'],
		['file:/private/file', 'a check'],
		['any(wish:w-missing, all(wish:w-dep, letter:any))', 'Ship the sample'],
		['all(wish:w-missing, letter:any)', 'a reply'],
		['unknown:a-secret', 'a dependency'],
		['/private/file', 'a dependency']
	];
	for (const [blocked_on, expected] of cases)
		equal(workWait({ id: 'one', blocked_on }, wishes), expected, blocked_on);
	const prose = 'Hosted gate for the updated desktop test';
	const work = { kind: 'wait', line: prose, plan: '', owner: 'resident' };
	const board: Thread['board'] = { why: 'The forge is coming back' };
	equal(workWait({ id: 'one', blocked_on: 'pr:app#12', work, board }, wishes), 'PR #12');
	equal(workWait({ id: 'one', blocked_on: 'wish:w-missing', work, board }, wishes), prose);
	equal(
		workWait({ id: 'one', work: { ...work, line: 'file:/private/file' }, board }, wishes),
		board.why
	);
	equal(workWait({ id: 'one', work: { ...work, kind: 'active' }, board }, wishes), board.why);
	equal(workWait({ id: 'one', board }, wishes), board.why);
	equal(
		workWait(
			{
				id: 'one',
				work: { ...work, line: 'any(letter:any, sense:relay)' },
				board: { why: 'then(pr:app#12, ci:app@abc)' }
			},
			wishes
		),
		'a dependency'
	);
	equal(workWait({ id: 'one', board: { why: '/private/file' } }, wishes), 'a dependency');
});

test('Work keeps stalled live threads and moves open wishes from settled threads to Main conversation', () => {
	const threads: Thread[] = [
		{ id: 'stalled', board: { state: 'mine', stall: true } },
		{ id: 'closed', board: { state: 'settled' } },
		{ id: 'quiet', board: { state: 'quiet' } }
	];
	const w: Wish = {
		wish: 'w-open',
		line: 'Still due',
		thread: 'closed',
		state: 'heard',
		stamps: []
	};
	const groups = workGroups(workLists(threads, new Set()), [], [w]);
	deepEqual(
		groups.unstarted.map((t) => t.id),
		['stalled']
	);
	deepEqual(
		groups.quiet.map((t) => t.id),
		['quiet']
	);
	deepEqual(groups.byHome.get('inbox'), [{ w, state: 'open' }]);
});
