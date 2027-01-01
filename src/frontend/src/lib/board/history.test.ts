import { test } from 'node:test';
import assert from 'node:assert/strict';
import { foldBetween } from './fold.ts';
import { historyLinks, historyTrail, recentMarks } from './history.ts';
import { provenanceGraph } from './provenance.ts';
import { timeline, timelineLetters, type TimelineNode } from './timeline.ts';
import type { Letter, Wish } from './types.ts';

const letter = (id: string, at: string): Letter => ({ id, at, from: 'writer', body: 'Same label' });
const work: Wish = {
	wish: 'w-publication',
	line: 'Prepare a bulletin',
	state: 'granting',
	stamps: [],
	at: '01',
	says: [{ id: 'letter', quote: 'Print', cites: 'span' }],
	needs: {
		total: 1,
		open: 1,
		met: 0,
		proposed: 0,
		rows: [{ n: 1, letter: 'edit', words: 'Add dates', state: 'open' }]
	},
	results: [
		{ delivery_id: 'r1', at: '02', line: 'Document', delivered: true },
		{ delivery_id: 'r2', at: '05', line: 'Document', delivered: true }
	]
};
const ask: Wish = {
	wish: 'w-paper',
	parent: work.wish,
	sender: 'resident',
	line: 'Which paper?',
	state: 'read',
	stamps: [],
	at: '04'
};
const letters = [letter('letter', '00'), letter('edit', '03'), letter('unrelated', '06')];

test('one source can open a delivery and a dependency, and a later edit never produces an earlier revision', () => {
	const known = timelineLetters([work, ask], [letters[2]], new Map(letters.map((l) => [l.id, l])));
	const nodes = timeline({ id: 'bulletin' }, [work, ask], known, [], []).filter(
		(n): n is TimelineNode => 'mark' in n
	);
	const links = historyLinks(nodes, [work, ask]);
	assert.deepEqual(
		links.followed.get('letter')?.map((i) => i.node.id),
		['r1', 'w-paper:ask', 'r2']
	);
	assert.match(links.followed.get('letter')![1].reason, /Needed for/);
	assert.equal(links.followed.has('unrelated'), false);
	assert.deepEqual(
		links.followed.get('edit')?.map((i) => i.node.id),
		['w-paper:ask', 'r2']
	);
	const trace = historyTrail(provenanceGraph(nodes, [work, ask]), 'r2', links, nodes);
	const view = foldBetween(
		nodes,
		(n) => trace.visible.has(n.id),
		(n) => n.id,
		new Set(),
		true
	);
	assert.deepEqual(
		view.map((p) => ('fold' in p ? p.items.length : p.item.id)),
		['letter', 'w-publication', 1, 'edit', 1, 'r2', 1]
	);
});

test('unknown, missing and possible sources stay distinct', () => {
	for (const [says, expected] of [
		[[], 'Source unknown'],
		[[{ id: 'lost', quote: 'Print', cites: 'span' }], 'Source unavailable'],
		[[{ id: 'letter', quote: 'Print', cites: 'unplaced' }], 'Possible source']
	] as [Wish['says'], string][]) {
		const w = { ...work, says, needs: null };
		const nodes = timeline({ id: 'bulletin' }, [w], letters, [], []).filter(
			(n): n is TimelineNode => 'mark' in n
		);
		assert.equal(historyLinks(nodes, [w]).sourceStatus.get('r1'), expected);
	}
});

test('necklace uses the newest six actual marks and skips notices', () => {
	const events = timeline({ id: 'bulletin', opened_at: '09' }, [work, ask], letters, [], []);
	assert.deepEqual(
		recentMarks(events).map((n) => n.id),
		['unrelated', 'r2', 'w-paper:ask', 'edit', 'r1', 'w-publication']
	);
});

test('only an explicit replacement brings the earlier revision and its correction into a delivery trace', () => {
	const correction = {
		...letter('correction', '03'),
		delivery_id: 'r1',
		verdict: 'correct',
		person: true,
		wish: work.wish
	};
	const w = {
		...work,
		results: [
			...work.results!,
			{ ...work.results![0] },
			{ delivery_id: 'r3', at: '07', line: 'Document', delivered: true, replaces: 'r1' }
		]
	};
	const nodes = timeline({ id: 'bulletin' }, [w], [...letters, correction], [], []).filter(
		(n): n is TimelineNode => 'mark' in n
	);
	assert.equal(nodes.filter((n) => n.id === 'r1').length, 1);
	const links = historyLinks(nodes, [w]);
	const trace = historyTrail(provenanceGraph(nodes, [w]), 'r3', links, nodes);
	assert.ok(trace.visible.has('r1'));
	assert.ok(trace.visible.has('correction'));
	assert.ok(!trace.visible.has('r2'));
});

test('a letter can lead to work before the first delivery', () => {
	const w = { ...work, results: [] };
	const nodes = timeline({ id: 'bulletin' }, [w], letters, [], []).filter(
		(n): n is TimelineNode => 'mark' in n
	);
	assert.deepEqual(
		historyLinks(nodes, [w])
			.followed.get('letter')
			?.map((i) => i.node.id),
		[w.wish]
	);
});
