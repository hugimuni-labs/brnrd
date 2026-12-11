import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { focusLists } from './focus.ts';
import { judgingThreads, workFromView, workLists } from './work.ts';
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
