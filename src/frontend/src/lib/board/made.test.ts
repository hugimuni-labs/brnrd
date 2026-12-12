import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { judgedDeliveries, verdictOf } from './item.ts';
import {
	isSent,
	madeChips,
	madeFromView,
	madeKey,
	madeRows,
	sentThings,
	type Made
} from './made.ts';
import type { Letter, Wish } from './types.ts';
import type { View } from '../views.gen.ts';

type Fixture = {
	wishes: Wish[];
	letters: Letter[];
	expect: {
		keys: string[];
		days: Record<string, string[]>;
		verdicts: Record<string, string>;
		sent: Record<string, Record<string, string>>;
	};
};
const fx = JSON.parse(
	readFileSync(new URL('./made.fixture.json', import.meta.url), 'utf8')
) as Fixture;

// The same ledger the loom's made_view is held to (tests/test_views.py): one fixture, one answer, two builders.
test('madeRows gives the shared fixture its expected rows, as the loom view/made does', () => {
	const rows = madeRows(fx.wishes, fx.letters);
	deepEqual(rows.map(madeKey), fx.expect.keys);
	const days: Record<string, string[]> = {};
	for (const r of rows) (days[r.at.slice(0, 10)] ??= []).push(madeKey(r));
	deepEqual(days, fx.expect.days);
	const verdicts = Object.fromEntries(
		rows.map((r) => {
			if (isSent(r)) return [madeKey(r), 'res'];
			const v = verdictOf(r.resident ? 'accepted' : r.as);
			return [madeKey(r), v.kind === 'verdict' ? v.state : ''];
		})
	);
	deepEqual(verdicts, fx.expect.verdicts);
});

// self threads/made-shelf: a page, a doc or a picture my letter carried to a person is in Made with no verdict.
test('things my letters carried to a person are rows: once each, at the latest send, folded into a judged one', () => {
	const sent = sentThings(fx.letters, judgedDeliveries(fx.wishes, fx.letters));
	const got = Object.fromEntries(
		sent.map(({ sent: s }) => [
			s.key,
			{
				kind: s.kind,
				title: s.title,
				...(s.url ? { url: s.url } : {}),
				letter: s.letter,
				thread: s.thread
			}
		])
	);
	deepEqual(got, fx.expect.sent);
	const page = sent.find((r) => r.sent.kind === 'page')!;
	equal(page.at, '2026-12-10T14:00:00Z', 'a page sent twice is one row, at its latest send');
	equal(
		sent.some((r) => r.sent.key.endsWith('/main/a.png') || r.sent.key === 'made:file:o/self/a.png'),
		false,
		'a judged delivery names a.png: it stays that one row'
	);
	const blob = sent.find((r) => r.sent.key.startsWith('made:blob:'))!;
	equal(blob.sent.sha, 'ab'.repeat(32));
	deepEqual(
		madeChips(madeRows(fx.wishes, fx.letters))
			.filter((c) => c.axis === 'kind')
			.map((c) => c.id),
		['page', 'file', 'picture', 'code', 'letter'],
		'pages and files first, each with its chip'
	);
});

test('a sent row the view holds is drawn from the view: its own title, and a gone page opens its letter', () => {
	const web = madeRows(fx.wishes, fx.letters);
	const page = web.find((r) => isSent(r) && r.sent.kind === 'page')!;
	const doc = web.find((r) => isSent(r) && r.sent.key.endsWith('design.md'))!;
	const view: View = {
		view: 'made',
		v: 1,
		at: '2026-12-10T14:00:00Z',
		title: 'Made',
		sections: [
			{
				id: '2026-12-10',
				title: '10 Dec',
				rows: [
					{
						key: madeKey(page),
						kind: 'page',
						mark: { kind: 'letter', state: 'res' },
						title: 'Where the buyers are',
						line: 'page expired',
						at: '2026-12-10T14:00:00Z',
						open: { view: 'thread', id: 'inbox' },
						letter: 'r1'
					},
					{
						key: madeKey(doc),
						kind: 'file',
						mark: { kind: 'letter', state: 'res' },
						title: 'The design, decided',
						at: '2026-12-09T16:00:00Z',
						open: { view: 'thread', id: 'research' },
						url: 'https://github.com/o/self/blob/main/threads/x/design.md',
						letter: 'r2'
					}
				]
			}
		]
	};
	const got = madeFromView(web, view, fx.wishes);
	const [p, d] = got as Made[];
	equal(isSent(p) && p.sent.title, 'Where the buyers are');
	equal(isSent(p) && p.sent.url, undefined, 'a gone page has no link');
	equal(isSent(p) && p.sent.gone, 'page expired');
	equal(isSent(d) && d.sent.title, 'The design, decided');
	equal(got.length, web.length, 'every web row once: named ones in the view order, the rest after');
});

// server-ui step 6: with view/made held, Made follows the view's order; a row judged in a letter the web does not
// hold is rebuilt from its wish, and a row the view does not name yet follows instead of vanishing.
test('madeFromView orders by the view, rebuilds rows the web lacks, keeps unnamed ones after', () => {
	const all = judgedDeliveries(fx.wishes, fx.letters);
	// The web's window lost the letter that judged d2, and a verdict on d1 came after the view was built.
	const web = judgedDeliveries(
		fx.wishes,
		fx.letters.filter((l) => l.id !== 'l1')
	);
	equal(
		web.some((r) => madeKey(r) === 'made:d2'),
		false
	);
	const row = (key: string, at: string, kind = 'delivery', state = 'agree', line = 'agreed') => ({
		key,
		kind,
		mark: { kind: 'verdict', state },
		title: key,
		line,
		at,
		moved_at: at
	});
	const view: View = {
		view: 'made',
		v: 1,
		at: '2026-12-10T12:00:00Z',
		title: 'Made',
		sections: [
			{
				id: '2026-12-10',
				title: '10 Dec',
				rows: [
					row(
						'made:d4',
						'2026-12-10T12:00:00Z',
						'closed',
						'agree',
						'brnrd closed it · pr:4 merged'
					),
					row('made:d3', '2026-12-10T11:00:00Z', 'delivery', 'correct', 'corrected')
				]
			},
			{ id: '2026-12-09', title: '9 Dec', rows: [row('made:d2', '2026-12-09T15:00:00Z')] }
		]
	};
	const got = madeFromView(web, view, fx.wishes);
	deepEqual(got.map(madeKey), [
		'made:d4',
		'made:d3',
		'made:d2',
		'made:d1',
		'made:w-dropped2026-12-09T10:00:00Z'
	]);
	const d2 = got.find((r) => madeKey(r) === 'made:d2')!;
	const want = all.find((r) => madeKey(r) === 'made:d2')!;
	if (isSent(d2)) throw new Error('d2 is a judged delivery');
	equal(d2.w.wish, 'w-twice');
	equal(d2.result.line, want.result.line);
	equal(verdictOf(d2.as).kind, 'verdict');
	equal(got[0], web[0], 'a row the web holds is its own, not rebuilt');
	equal(madeFromView(web, null, fx.wishes), web);
});

test('a closed row the web does not hold comes back as the resident close, with its evidence', () => {
	const view: View = {
		view: 'made',
		v: 1,
		at: '2026-12-10T12:00:00Z',
		title: 'Made',
		sections: [
			{
				id: '2026-12-10',
				title: '10 Dec',
				rows: [
					{
						key: 'made:d4',
						kind: 'closed',
						mark: { kind: 'verdict', state: 'agree' },
						title: 'fixed',
						line: 'brnrd closed it · pr:4 merged',
						at: '2026-12-10T12:00:00Z'
					}
				]
			}
		]
	};
	const [row] = madeFromView([], view, fx.wishes);
	if (isSent(row)) throw new Error('d4 is a judged delivery');
	equal(row.resident, true);
	equal(row.evidence, 'pr:4 merged');
	equal(row.result.delivery_id, 'd4');
});
