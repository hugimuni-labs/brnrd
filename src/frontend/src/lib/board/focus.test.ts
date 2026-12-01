import { deepEqual, equal, ok } from 'node:assert/strict';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { after, test } from 'node:test';
import { compile } from 'svelte/compiler';
import { render } from 'svelte/server';
import { focusLists, workTree, type FocusCard, type Place, type WorkGroup } from './focus.ts';
import type { Call, Letter, Thread, Wish } from './types.ts';

const here = dirname(fileURLToPath(import.meta.url));
const ui = join(here, 'ui');
const lib = join(here, '..');
const markGen = join(lib, '.mark.generated.mjs');
const cardGen = join(ui, '.callCard.generated.mjs');
const resultGen = join(ui, '.resultStrip.generated.mjs');
const focusGen = join(ui, '.focusCards.generated.mjs');
const treeGen = join(ui, '.workTree.generated.mjs');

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

function compileFile(path: string, name: string, rewrite: [string, string][]): string {
	const compiled = compile(readFileSync(path, 'utf8'), {
		generate: 'server',
		runes: true,
		filename: path,
		name
	});
	let code = compiled.js.code;
	for (const [from, to] of rewrite) code = code.replaceAll(from, to);
	return code;
}

function wipe() {
	rmSync(markGen, { force: true });
	rmSync(cardGen, { force: true });
	rmSync(resultGen, { force: true });
	rmSync(focusGen, { force: true });
	rmSync(treeGen, { force: true });
}

async function renderFocus(place: Place, asks: FocusCard[], judge: FocusCard[], work: number) {
	writeFileSync(markGen, compileFile(join(lib, 'Mark.svelte'), 'Mark', []));
	writeFileSync(resultGen, compileFile(join(ui, 'ResultStrip.svelte'), 'ResultStrip', []));
	writeFileSync(
		cardGen,
		compileFile(join(ui, 'CallCard.svelte'), 'CallCard', [
			[`from '../../Mark.svelte'`, `from '../../.mark.generated.mjs'`],
			[`from './ResultStrip.svelte'`, `from './.resultStrip.generated.mjs'`]
		])
	);
	writeFileSync(
		focusGen,
		compileFile(join(ui, 'FocusCards.svelte'), 'FocusCards', [
			[`from './CallCard.svelte'`, `from './.callCard.generated.mjs'`],
			[`from '../../Mark.svelte'`, `from '../../.mark.generated.mjs'`]
		])
	);
	try {
		const module = await import(`${focusGen}?t=${process.pid}-${Math.random()}`);
		return render(module.default, {
			props: {
				place,
				work,
				asks,
				judge,
				fresh: false,
				onPlace: () => {},
				onPick: () => {},
				onWrite: () => {},
				onTag: () => {},
				onOpen: () => {}
			}
		}).body;
	} finally {
		wipe();
	}
}

after(() => wipe());

test("asks and verdicts are the resident's order, and the counts are those lists", () => {
	const lists = focusLists(threads, wishes, pending);
	deepEqual(
		lists.asks.map((c) => c.call.wish),
		['w-growth', 'w-live'],
		'rank 1 before rank 2, though rank 2 is newer'
	);
	deepEqual(
		lists.judge.map((c) => c.call.wish),
		['w-goal', 'w-late', 'w-page'],
		'a goal first, then the oldest; the newer one with no goal is last'
	);
	equal(lists.asks.length, 2);
	equal(lists.judge.length, 3);
	equal(lists.asks[0].goal, 'growth');
	equal(lists.asks[0].thread, 'first-people');
	ok(!lists.asks.some((c) => c.call.wish === 'w-done' || c.call.wish === 'w-sent'));
	ok(!lists.judge.some((c) => c.call.wish === 'w-old'));
});

test('the switch shows those counts and the asks list is that order', async () => {
	const lists = focusLists(threads, wishes, pending);
	const html = await renderFocus('asks', lists.asks, lists.judge, 5);
	ok(html.includes('data-place="work"'), 'work is a position');
	ok(/data-place="work"[^>]*data-count="5"/.test(html), 'work shows the length it was given');
	ok(html.includes('data-place="asks"'), 'the asks position is there');
	ok(html.includes('data-count="2"'), 'asks shows the length of the asks list');
	ok(html.includes('data-count="3"'), 'to judge shows the length of the verdict list');
	ok(html.includes('aria-pressed="true"'), 'the open position is pressed');
	ok(html.includes('>work<'), 'work is the way back');
	const wishesInOrder = [...html.matchAll(/data-wish="([^"]+)"/g)].map((m) => m[1]);
	deepEqual(wishesInOrder, ['w-growth', 'w-live']);
	ok(html.includes('in my order'));
	ok(html.includes('first: nothing on growth moves without it'));
	ok(html.includes('data-kind="goal"'), 'the goal star is the table mark');
	ok(html.includes('class="goal"'), 'the goal name sits with its mark');
	ok(html.includes('data-tag="first-people"'));
	ok(html.includes('>done<'), "the first button is the resident's pick");
	ok(html.includes('>write…<'), 'the last button is write…');
	ok(!html.includes('>open'), 'there is no open button');
	const asksButton = html.slice(
		html.indexOf('data-place="asks"'),
		html.indexOf('data-place="judge"')
	);
	ok(asksButton.includes('aria-pressed="true"'), 'asks is the pressed position');
	ok(!html.slice(0, html.indexOf('data-place="asks"')).includes('aria-pressed="true"'));
});

test('a tap on work is the pressed way back, and to judge uses the same card', async () => {
	const lists = focusLists(threads, wishes, pending);
	const html = await renderFocus('work', lists.asks, lists.judge, 5);
	ok(html.includes('data-place="work"'));
	const workButton = html.slice(
		html.indexOf('data-place="work"'),
		html.indexOf('data-place="asks"')
	);
	ok(workButton.includes('aria-pressed="true"'));
	ok(!html.includes('data-focus-list'), 'work does not open the card list');
	const judged = await renderFocus('judge', lists.asks, lists.judge, 5);
	const order = [...judged.matchAll(/data-wish="([^"]+)"/g)].map((m) => m[1]);
	deepEqual(order, ['w-goal', 'w-late', 'w-page']);
	ok(judged.includes('>accept<'), "a verdict's pick is accept");
	ok(judged.includes('data-act="agree"'), 'accept is the existing agree action');
	ok(judged.includes('data-act="correct"'), 'write… is the existing correct action');
});

const openWish = (
	id: string,
	thread: string,
	at: string,
	goal?: string,
	parent?: string,
	state = 'read'
): Wish => ({
	wish: id,
	line: `${id} line`,
	state,
	stamps: [],
	thread,
	at,
	goal,
	parent
});

async function renderTree(groups: WorkGroup[]) {
	writeFileSync(markGen, compileFile(join(lib, 'Mark.svelte'), 'Mark', []));
	writeFileSync(
		treeGen,
		compileFile(join(ui, 'WorkTree.svelte'), 'WorkTree', [
			[`from '../../Mark.svelte'`, `from '../../.mark.generated.mjs'`]
		])
	);
	try {
		const module = await import(`${treeGen}?t=${process.pid}-${Math.random()}`);
		return render(module.default, {
			props: { groups, opened: null, onOpen: () => {}, onGoal: () => {} }
		}).body;
	} finally {
		wipe();
	}
}

test('work lists a thread once, under its oldest unfinished wish, goals in ledger order, and the count is that list', async () => {
	const workThreads: Thread[] = [
		thread('inbox', [call('w-b'), call('w-n'), call('w-d', { kind: 'verdict' })]),
		{ id: 'setup-flow', board: { why: 'queued · 4 steps' } },
		thread('first-people', []),
		thread('live-pages', []),
		thread('reap-cost', []),
		thread('judged-acts', []),
		thread('craft-notes', []),
		thread('bravo', []),
		{ id: 'foxtrot', status: 'settled', board: { state: 'settled' } }
	];
	const workWishes: Wish[] = [
		openWish('w-p', 'judged-acts', '2026-11-01T00:00:00Z', 'ownership'),
		openWish('w-c', 'judged-acts', '2026-10-01T00:00:00Z', undefined, 'w-p'),
		openWish('w-b', 'first-people', '2026-11-01T00:00:00Z', 'growth'),
		openWish('w-a', 'setup-flow', '2026-11-02T00:00:00Z', 'growth'),
		openWish('w-o', 'setup-flow', '2026-11-03T00:00:00Z', 'ownership'),
		openWish('w-n', 'live-pages', '2026-10-01T00:00:00Z'),
		openWish('w-early', 'reap-cost', '2026-11-04T00:00:00Z'),
		openWish('w-late', 'reap-cost', '2026-11-05T00:00:00Z', 'ownership'),
		openWish('w-craft', 'craft-notes', '2026-09-01T00:00:00Z', 'craft'),
		openWish('w-d', 'bravo', '2026-11-01T00:00:00Z', 'growth', undefined, 'delivered'),
		openWish('w-x', 'foxtrot', '2026-11-01T00:00:00Z', 'growth', undefined, 'read')
	];
	// Oldest wish is craft, then ownership. The ledger lists growth first, then a goal with no thread.
	const tree = workTree(
		workThreads,
		workWishes,
		[],
		[{ id: 'growth' }, { id: 'paid-subscriptions' }, { id: 'ownership' }]
	);
	deepEqual(tree, {
		count: 6,
		groups: [
			{
				goal: 'growth',
				threads: [
					{ id: 'first-people', line: 'w-b line', ask: true, also: [] },
					{ id: 'setup-flow', line: 'queued · 4 steps', ask: false, also: ['ownership'] }
				]
			},
			{ goal: 'paid-subscriptions', threads: [] },
			{
				goal: 'ownership',
				threads: [{ id: 'judged-acts', line: 'w-c line', ask: false, also: [] }]
			},
			{
				goal: 'craft',
				threads: [{ id: 'craft-notes', line: 'w-craft line', ask: false, also: [] }]
			},
			{
				goal: null,
				threads: [
					{ id: 'live-pages', line: 'w-n line', ask: true, also: [] },
					{ id: 'reap-cost', line: 'w-early line', ask: false, also: ['ownership'] }
				]
			}
		]
	});
	deepEqual(
		tree.groups.flatMap((g) => g.threads.map((t) => t.id)),
		['first-people', 'setup-flow', 'judged-acts', 'craft-notes', 'live-pages', 'reap-cost']
	);
	const html = await renderTree(tree.groups);
	deepEqual(
		[...html.matchAll(/data-thread="([^"]+)"/g)].map((m) => m[1]),
		['first-people', 'setup-flow', 'judged-acts', 'craft-notes', 'live-pages', 'reap-cost']
	);
	deepEqual(
		[...html.matchAll(/data-goal="([^"]+)"/g)].map((m) => m[1]),
		['growth', 'paid-subscriptions', 'ownership', 'craft']
	);
	ok(!html.includes('data-thread="bravo"'), 'a thread waiting only on a verdict is not under work');
	ok(!html.includes('data-thread="foxtrot"'));
	ok(html.includes('>no goal<'), 'threads with no goal sit in their own group');
	ok(html.includes('data-kind="goal"'), 'the goal star is the table mark');
	const people = html.slice(
		html.indexOf('data-thread="first-people"'),
		html.indexOf('data-thread="setup-flow"')
	);
	ok(people.includes('data-ask'), 'an ask marks its thread, from whichever board holds the call');
	const setup = html.slice(
		html.indexOf('data-thread="setup-flow"'),
		html.indexOf('data-thread="judged-acts"')
	);
	ok(!setup.includes('data-ask'));
	ok(setup.includes('ownership'), 'another goal is named at the end of the line');
	const shown = await renderFocus('work', [], [], tree.count);
	ok(new RegExp(`data-place="work"[^>]*data-count="${tree.count}"`).test(shown));
});
