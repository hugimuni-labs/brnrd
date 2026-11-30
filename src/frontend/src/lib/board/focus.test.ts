import { deepEqual, equal, ok } from 'node:assert/strict';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { after, test } from 'node:test';
import { compile } from 'svelte/compiler';
import { render } from 'svelte/server';
import { focusLists, type FocusCard, type Place } from './focus.ts';
import type { Call, Letter, Thread, Wish } from './types.ts';

const here = dirname(fileURLToPath(import.meta.url));
const ui = join(here, 'ui');
const lib = join(here, '..');
const markGen = join(lib, '.mark.generated.mjs');
const cardGen = join(ui, '.callCard.generated.mjs');
const focusGen = join(ui, '.focusCards.generated.mjs');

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
	rmSync(focusGen, { force: true });
}

async function renderFocus(place: Place, asks: FocusCard[], judge: FocusCard[], work: number) {
	writeFileSync(markGen, compileFile(join(lib, 'Mark.svelte'), 'Mark', []));
	writeFileSync(
		cardGen,
		compileFile(join(ui, 'CallCard.svelte'), 'CallCard', [
			[`from '../../Mark.svelte'`, `from '../../.mark.generated.mjs'`]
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
