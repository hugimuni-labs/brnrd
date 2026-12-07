import { deepEqual, equal } from 'node:assert/strict';
import { test } from 'node:test';
import { leftFor, rowsTitle, threadRows } from './needs.ts';
import type { Wish } from './types.ts';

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
