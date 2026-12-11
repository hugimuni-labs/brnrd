import { deepEqual, equal } from 'node:assert/strict';
import { test } from 'node:test';
import {
	changeLine,
	leftFor,
	letterChanges,
	rowChain,
	rowLetter,
	rowLetters,
	rowsTitle,
	screenNumber,
	threadRows
} from './needs.ts';
import type { Letter, Wish } from './types.ts';

const wish = (id: string, thread: string, extra: Partial<Wish> = {}): Wish => ({
	wish: id,
	line: id,
	state: 'granting',
	thread,
	stamps: [],
	needs: {
		total: 3,
		met: 2,
		open: 1,
		proposed: 0,
		checked: 1,
		rows: [
			{ n: 1, words: 'the headline', state: 'met', met_by: 'checked' },
			{ n: 2, words: 'the wheel', state: 'met', met_by: 'word' },
			{ n: 3, words: 'six screens', state: 'open' }
		]
	},
	...extra
});

test("a thread's rows sum its open wishes, and a judged wish leaves the count", () => {
	const rows = threadRows(
		[
			wish('w-a', 'landing'),
			wish('w-b', 'landing', { verdict: { as: 'accepted' } as Wish['verdict'] }),
			wish('w-c', 'other')
		],
		'landing'
	);
	deepEqual(
		rows && {
			met: rows.met,
			checked: rows.checked,
			total: rows.total,
			yours: rows.yours,
			waiting: rows.waiting.map((r) => r.n)
		},
		{ met: 2, checked: 1, total: 3, yours: 0, waiting: [3] }
	);
	equal(rowsTitle(rows!), '2 of 3 rows met (1 checked, 1 on word)\n3. [open] six screens');
});

test('a thread whose wishes carry no rows shows no count', () => {
	equal(threadRows([wish('w-a', 'landing', { needs: null })], 'landing'), null);
});

test("a delivery names what it leaves in the rows' words, cut to a line", () => {
	const w = wish('w-a', 'landing');
	equal(leftFor(w, [3]), 'six screens');
	equal(leftFor(w, [3, 9]), 'six screens; row 9');
	equal(leftFor(w, [1], 8), 'the hea…');
});

test('a letter says what it changed: rows added, rows rewritten, the wish said, a new headline', () => {
	const w = wish('w-a', 'landing', {
		versions: [
			{ at: '2026-12-07T10:00Z', line: 'first', letters: ['l1'] },
			{ at: '2026-12-07T12:00Z', line: 'second', letters: ['l3'] }
		],
		needs: {
			total: 3,
			met: 0,
			open: 3,
			proposed: 0,
			rows: [
				{ n: 1, words: 'old wheel', state: 'changed', by_row: 4, letter: 'l1' },
				{ n: 2, words: 'six screens', state: 'open', letter: 'l1' },
				{ n: 3, words: 'kept by its own letter', state: 'changed', by_row: 5, letter: 'l2' },
				{ n: 4, words: 'new wheel', state: 'open', letter: 'l2' },
				{ n: 5, words: 'restated', state: 'open', letter: 'l2' },
				{ n: 6, words: 'no letter', state: 'open' }
			]
		}
	});
	const ch = letterChanges([w]);
	deepEqual(ch.get('l1'), [
		{
			wish: 'w-a',
			added: [
				[1, 4],
				[2, undefined]
			],
			rewrote: [],
			headline: false,
			said: true
		}
	]);
	// row 5 rewrote row 3 of the same letter: that is one row, added once, not a rewrite
	deepEqual(ch.get('l2'), [
		{ wish: 'w-a', added: [[3, 5]], rewrote: [[1, 4]], headline: false, said: false }
	]);
	deepEqual(ch.get('l3'), [{ wish: 'w-a', added: [], rewrote: [], headline: true, said: false }]);
	equal(ch.has('none'), false);
	// on screen rows 2, 4, 5, 6 read 1 to 4; row 1 lives on as 4 (screen 2), row 3 as 5 (screen 3)
	const at = screenNumber(w.needs!.rows);
	deepEqual([1, 2, 3, 4, 5, 6].map(at), [2, 1, 3, 2, 3, 4]);
	equal(changeLine(ch.get('l1')![0], at), 'said it · added row 1 · added row 2, reworded since');
	equal(changeLine(ch.get('l2')![0], at), 'added row 3, reworded since · reworded row 2');
	equal(
		changeLine({ wish: 'w-a', added: [], rewrote: [], headline: false, said: false }),
		'asked nothing new'
	);
});

test('a row chains back through the rows it rewrote, and its letters are theirs too', () => {
	const rows = [
		{ n: 1, words: 'a', state: 'changed' as const, by_row: 3, letter: 'l1' },
		{ n: 2, words: 'b', state: 'open' as const, letter: 'l1' },
		{ n: 3, words: 'a2', state: 'changed' as const, by_row: 4, letter: 'l2' },
		{ n: 4, words: 'a3', state: 'open' as const }
	];
	deepEqual(
		rowChain(rows, rows[3]).map((r) => r.n),
		[4, 3, 1]
	);
	deepEqual(
		rowChain(rows, rows[1]).map((r) => r.n),
		[2]
	);
	deepEqual([...rowLetters(rows, rows[3])], ['l2', 'l1']);
	// a loop in by_row ends instead of spinning
	const loop = [
		{ n: 1, words: 'x', state: 'changed' as const, by_row: 2 },
		{ n: 2, words: 'y', state: 'changed' as const, by_row: 1 }
	];
	deepEqual(
		rowChain(loop, loop[0]).map((r) => r.n),
		[1, 2]
	);
});

test("a row's letter reads from the page when held, else from its bead; never the raw id", () => {
	const held = {
		id: 's-a/1',
		from: 'person:arseni',
		at: '2026-12-07T17:38:43Z',
		body: '> an earlier line\nYou are right I was logged in as brnrd-bot'
	} as Letter;
	deepEqual(rowLetter('s-a/1', held, undefined, { arseni: 'Arseni' }), {
		from: 'Arseni',
		at: '2026-12-07T17:38:43Z',
		words: 'You are right I was logged in as brnrd-…'
	});
	const id = 'letter:cloud:telegram:155783668:12777';
	const bead: [string, string, string, string, string] = [
		's-b/2',
		're',
		'person:arseni',
		'2026-12-07T17:38:43Z',
		'You are right I was logged in as brnrd-bot gh account'
	];
	deepEqual(rowLetter(id, undefined, bead, { arseni: 'Arseni' }, 80), {
		from: 'Arseni',
		at: '2026-12-07T17:38:43Z',
		words: 'You are right I was logged in as brnrd-bot gh account'
	});
	equal(rowLetter(id, undefined, undefined), null);
	// a label the loom cut at its 80 characters says so
	const cut = rowLetter(id, undefined, [null, null, 'person:arseni', null, 'x'.repeat(80)], {}, 80);
	equal(cut?.words, 'x'.repeat(79) + '…');
});
