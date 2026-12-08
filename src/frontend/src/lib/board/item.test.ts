import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { answeredInLetter, deliveries, residentClose, verdictMark, wishMark } from './item.ts';
import type { MarkRef } from '../marks.ts';
import type { Letter, Wish } from './types.ts';

const ref = (m: MarkRef) => `${m.kind} ${m.state}`;
const at = (m: number) =>
	new Date(Date.UTC(2026, 10, 28, 9, m)).toISOString().replace('.000Z', 'Z');
const wish = (id: string, extra: Partial<Wish> = {}): Wish => ({
	wish: id,
	line: id + ' line',
	state: 'read',
	stamps: [],
	at: at(1),
	...extra
});
test('the marks, from the one table: an ask, a move, a wish of his, each by how far along it is', () => {
	equal(ref(wishMark(wish('w-ask', { parent: 'w-x' }))), 'ask open');
	equal(ref(wishMark(wish('w-ask', { parent: 'w-x', state: 'answered' }))), 'ask done');
	equal(ref(wishMark(wish('w-move', { goal: 'growth' }))), 'move open');
	equal(ref(wishMark(wish('w-move', { goal: 'growth', state: 'granting' }))), 'move work');
	equal(ref(wishMark(wish('w-his', { goal: 'growth', yours: true }))), 'wish open');
	equal(ref(wishMark(wish('w-his', { yours: true, state: 'accepted' }))), 'wish done');
	const v = (as: string) => ({ as, at: at(5) });
	equal(
		ref(wishMark(wish('w-c', { yours: true, state: 'delivered', verdict: v('correct') }))),
		'wish work'
	);
	equal(
		ref(wishMark(wish('w-a', { yours: true, state: 'delivered', verdict: v('accepted') }))),
		'wish done'
	);
});

test('deliveries come newest first, each with its own verdict or what he said about it', () => {
	const w = wish('w', {
		results: [
			{ delivery_id: 'd1', ref: 'PR #1', at: at(1), delivered: true },
			{ delivery_id: 'd2', ref: 'PR #2', at: at(5), delivered: true },
			{ ref: 'a note', at: at(3) }
		],
		verdict: { as: 'accepted', at: at(6), delivery_id: 'd2' }
	});
	const said: Letter = {
		id: 'c',
		at: at(2),
		from: 'person:ada',
		person: true,
		body: 'not quite',
		wish: 'w',
		verdict: 'correct',
		delivery_id: 'd1'
	};
	const ds = deliveries(w, [said]);
	deepEqual(
		ds.map((d) => [d.result.ref, d.verdict?.as, d.said.map((l) => l.id)]),
		[
			['PR #2', 'accepted', []],
			['PR #1', undefined, ['c']]
		]
	);
	deepEqual(
		ds.map((d) => ref(verdictMark(d))),
		['verdict agree', 'verdict correct']
	);
	equal(ref(verdictMark({ result: {}, said: [] })), 'delivery open');
});

test('an ask answered in the person\'s letter is undoable, apart from a resident close', () => {
	const v = (as: string, evidence: string, writer = 'strand:s-1') => ({
		verdict: { as, evidence, writer, at: at(5), id: 'wish.verdict:x', ref: 'p-test/abc' }
	});
	const answered = wish('w-ask', v('answered', 'letter'));
	equal(answeredInLetter(answered)?.ref, 'p-test/abc');
	equal(residentClose(answered), undefined);
	equal(answeredInLetter(wish('w-ask', v('answered', 'letter', 'person:ada'))), undefined);
	equal(answeredInLetter(wish('w-ask', v('accepted', 'implied'))), undefined);
});
