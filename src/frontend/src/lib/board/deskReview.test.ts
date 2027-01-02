import { test } from 'node:test';
import { equal, deepEqual, ok } from 'node:assert/strict';
import { projectDesk } from './desk.ts';
import { detailText, evidenceLabel, shortName, deadline, requestContext } from './deskReview.ts';
import type { Call, Model, Wish } from './types.ts';

function project(wishes: Wish[], calls: Call[] = []) {
	const model: Model = {
		tools: {},
		live: {},
		fuel: [],
		machines: [],
		person: null,
		threads: [{ id: 'inbox', board: { state: 'seated', calls } }],
		wishes,
		letters: [],
		byId: new Map()
	};
	return projectDesk(model, [], []);
}

test('same titles, paths and timestamps do not connect unrelated results or expose ledger keys', () => {
	const result = {
		line: 'Reading list',
		ref: 'list.md',
		delivered: true,
		at: '2027-01-02T03:00:00Z'
	};
	const wish = { line: 'Books', state: 'delivered', stamps: [] };
	const first = { ...result, delivery_id: 'wish.result:first' };
	const desk = project([
		{ ...wish, wish: 'w-a', results: [first, { ...result, delivery_id: 'wish.result:second' }] },
		{
			...wish,
			wish: 'w-b',
			results: [{ ...result, delivery_id: 'wish.result:third', replaces: first.delivery_id }]
		},
		{ ...wish, wish: 'w-c', results: [{ ...result, at: undefined }] }
	]);
	const rows = desk.entries.filter((e) => e.kind === 'result');
	equal(rows.length, 4);
	equal(desk.previous.size, 0);
	equal(desk.successors.size, 0);
	equal(new Set(rows.map(desk.revision)).size, 4);
	for (const row of rows) {
		ok(!/wish\.result|w-c/.test(desk.revision(row)));
		equal(row.call, undefined);
	}
});

test('historical requests keep details and only quote explicit deadlines', () => {
	const line = 'Run the sign-in check with the account created on 2026-12-01.';
	const call: Call = {
		wish: 'w-auth',
		kind: 'ask',
		at: '2027-01-01',
		line,
		blocks: 'Archive access',
		steps: ['Finish by 2027-01-04 10:00 UTC'],
		choices: ['Continue', 'Wait']
	};
	const desk = project([], [call]);
	const entry = desk.entries[0];
	equal(desk.name(entry), 'Archive access');
	equal(entry.label, line);
	equal(requestContext(entry), 'by 2027-01-04 10:00 UTC · Continue / Wait');
	equal(deadline({ ...entry, call: undefined }), undefined);
	deepEqual(
		['w-secret', 'brnrd runtime wish w-secret', 'Click the blue button', 'wish.result:secret'].map(
			shortName
		),
		['', '', '', '']
	);
});

test('headings remove only exact opening sentences, preserving the rest and the destination', () => {
	equal(detailText('Desk appeared', 'Desk appeared. Cause unknown.'), 'Cause unknown.');
	equal(detailText('Keep it?', 'Keep it? Decide today.'), 'Decide today.');
	equal(detailText('Room 2', 'Room 21 is open.'), 'Room 21 is open.');
	equal(detailText('Report…', 'Report text'), 'Report text');
	equal(evidenceLabel('https://github.com/example/project/pull/42'), 'example/project #42');
	equal(evidenceLabel('notes/report.md'), 'notes/report.md');
	equal(
		shortName('Test the first phone setup on the second laptop'),
		'Test the first phone setup on the second laptop'
	);
});
