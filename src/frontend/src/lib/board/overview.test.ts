import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import {
	activityLine,
	goalLines,
	marksByWish,
	pressing,
	ROW_MARK,
	rows,
	working
} from './overview.ts';
import type { Goal, Thread, Wish } from './types.ts';

const thread = (id: string, extra: Partial<Thread> = {}): Thread => ({ id, ...extra });

test('a row is the threads in board order, settled ones out, each wish an id and its mark', () => {
	const threads = new Map([
		[
			'inbox',
			thread('inbox', {
				row: [
					['w-a', 'agreed'],
					['w-b', 'asked']
				]
			})
		],
		['old', thread('old', { status: 'settled', row: [['w-c', 'open']] })],
		['quiet', thread('quiet')],
		['web', thread('web', { row: [['w-d', 'due']] })]
	]);
	const got = rows(['web', 'old', 'inbox', 'quiet', 'gone'], threads);
	deepEqual(
		got.map((r) => [r.id, r.marks.map((m) => ROW_MARK[m.mark].kind).join(' ')]),
		[
			['web', 'delivery'],
			['inbox', 'verdict ask'],
			['quiet', '']
		]
	);
	equal(got[1].marks[1].wish, 'w-b');
});

test('with the settled filter on, the settled stack has one row in its place, named by its words', () => {
	const threads = new Map([['web', thread('web')]]);
	const got = rows(['web', '~settled', 'old'], threads, 'Settled 2');
	deepEqual(
		got.map((r) => [r.id, r.label ?? r.id, r.marks.length]),
		[
			['web', 'web', 0],
			['~settled', 'Settled 2', 0]
		]
	);
});

test('a goal counts its asks and its moves: open wishes on it no letter of his asked for', () => {
	const w = (id: string, extra: Partial<Wish>): Wish => ({
		wish: id,
		line: id,
		state: 'read',
		stamps: [],
		...extra
	});
	const goals = [{ id: 'growth', asks: [{}, {}] }, { id: 'ownership' }] as unknown as Goal[];
	const wishes = [
		w('w-1', { goal: 'growth', yours: true }),
		w('w-2', { goal: 'ownership' }),
		w('w-3', { goal: 'ownership', state: 'accepted' }),
		w('w-4', { goal: 'ownership', parent: 'w-2' })
	];
	deepEqual(goalLines(goals, wishes), [
		{ id: 'growth', asks: 2, moves: 0 },
		{ id: 'ownership', asks: 0, moves: 1 }
	]);
});

test('working counts the seated columns', () => {
	equal(
		working([
			thread('a', { board: { state: 'seated' } }),
			thread('b', { board: { state: 'quiet' } }),
			thread('c', { board: { state: 'seated' } })
		]),
		2
	);
});

test('an activity line is its minute, its verb, the thread and the line', () => {
	equal(
		activityLine({
			at: '2026-11-28T15:41:40Z',
			kind: 'delivered',
			thread: 'board-focus',
			line: 'the item view'
		}),
		'15:41 delivered · board-focus · the item view'
	);
	equal(
		activityLine({ at: '2026-11-28T09:00:00Z', kind: 'merged', line: 'brnrd#7' }),
		'09:00 merged · brnrd#7'
	);
});

test('a row with one wish says its line beside the mark; a row with several or none says nothing more', () => {
	const threads = new Map([
		['one', thread('one', { row: [['w-a', 'due']] })],
		[
			'two',
			thread('two', {
				row: [
					['w-b', 'open'],
					['w-c', 'asked']
				]
			})
		],
		['none', thread('none')],
		['cold', thread('cold', { row: [['w-z', 'open']] })]
	]);
	const lines = new Map([
		['w-a', 'The board is one design'],
		['w-b', 'b'],
		['w-c', 'c']
	]);
	const got = rows(['one', 'two', 'none', 'cold'], threads, '', lines);
	deepEqual(
		got.map((r) => [r.id, r.line]),
		[
			['one', 'The board is one design'],
			['two', undefined],
			['none', undefined],
			// its wish not in the parts yet: the mark alone, until they land
			['cold', undefined]
		]
	);
});

test('a desktop name wears its most pressing mark: an ask, else a verdict, else open, else agreed', () => {
	const m = (wish: string, mark: 'open' | 'asked' | 'due' | 'agreed') => ({ wish, mark });
	deepEqual(
		pressing([m('a', 'agreed'), m('b', 'open'), m('c', 'due'), m('d', 'asked')]),
		m('d', 'asked')
	);
	deepEqual(pressing([m('a', 'agreed'), m('b', 'open'), m('c', 'due')]), m('c', 'due'));
	deepEqual(pressing([m('a', 'agreed'), m('b', 'open')]), m('b', 'open'));
	deepEqual(pressing([m('a', 'agreed')]), m('a', 'agreed'));
	equal(pressing([]), undefined);
});

test('every wish carries the mark its thread row draws, so a goal lists them in the same marks', () => {
	const marks = marksByWish([
		thread('alpha', {
			row: [
				['w-1', 'asked'],
				['w-2', 'open']
			]
		}),
		thread('bravo', { row: [['w-3', 'due']] }),
		thread('charlie')
	]);
	deepEqual(
		[...marks],
		[
			['w-1', 'asked'],
			['w-2', 'open'],
			['w-3', 'due']
		]
	);
});
