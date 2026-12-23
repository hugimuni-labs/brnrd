import { test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { answeredInLetter, deliveries, residentClose, verdictMark, wishMark } from './item.ts';
import { timeline, type TimelineNode } from './timeline.ts';
import type { MarkRef } from '../marks.ts';
import type { Letter, Result, Wish } from './types.ts';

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
	equal(ref(wishMark(wish('w-ask', { parent: 'w-x', sender: 'resident' }))), 'ask open');
	equal(
		ref(wishMark(wish('w-ask', { parent: 'w-x', sender: 'resident', state: 'answered' }))),
		'ask done'
	);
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

// One fixture per member: an ask is a wish the resident asked the person (sender resident); a sub-wish with a
// parent (from a person or the resident's own) is never an ask; a resident's goal step is a move; the rest wishes.
const members = () => {
	const root = wish('w-root', { sender: 'person', line: 'the parent' });
	return {
		root,
		openAsk: wish('w-open-ask', {
			sender: 'resident',
			parent: 'w-root',
			state: 'heard',
			at: at(2),
			line: 'may I?'
		}),
		answeredAsk: wish('w-answered-ask', {
			sender: 'resident',
			parent: 'w-root',
			state: 'answered',
			at: at(3),
			line: 'did it land?',
			verdict: { as: 'answered', at: at(4), evidence: 'letter', ref: 'letter:x' }
		}),
		declinedAsk: wish('w-declined-ask', {
			sender: 'resident',
			parent: 'w-root',
			state: 'declined',
			at: at(5),
			line: 'would you?',
			verdict: { as: 'declined', at: at(6), writer: 'person:ada' }
		}),
		// the w-2wr62orik578 shape: from person, parent set, on a thread, waiting on its CI
		personSub: wish('w-person-sub', {
			sender: 'person',
			parent: 'w-root',
			thread: 'credits',
			state: 'read',
			at: at(7),
			line: 'brief the credits thread'
		}),
		// a sub-wish the resident filed under a wish to hand work to a thread (from self, under a parent)
		residentSub: wish('w-resident-sub', {
			sender: 'self',
			parent: 'w-root',
			thread: 'web',
			state: 'read',
			at: at(8),
			line: 'the resident step'
		}),
		move: wish('w-move', {
			sender: 'person',
			goal: 'growth',
			state: 'read',
			at: at(9),
			line: 'a move'
		}),
		plain: wish('w-plain', { sender: 'person', state: 'read', at: at(10), line: 'a plain wish' })
	};
};

test('wishMark: an ask is from the resident; a sub-wish with a parent keeps its own mark', () => {
	const m = members();
	equal(ref(wishMark(m.openAsk)), 'ask open');
	equal(ref(wishMark(m.answeredAsk)), 'ask done');
	equal(ref(wishMark(m.declinedAsk)), 'ask done');
	equal(ref(wishMark(m.personSub)), 'wish open');
	equal(ref(wishMark(m.residentSub)), 'wish open');
	equal(ref(wishMark(m.move)), 'move open');
	equal(ref(wishMark(m.plain)), 'wish open');
});

test('timeline: asks read as asks (done once answered), sub-wishes as wishes named handoff to their thread', () => {
	const m = members();
	const nodes = timeline({ id: 'inbox' }, Object.values(m), [], [], []).filter(
		(n): n is TimelineNode => 'mark' in n
	);
	const nodesOf = (wish: string) => nodes.filter((n) => n.wish === wish);
	// real asks: no plain wish node; the ask node (and day it was closed, the ask done node)
	deepEqual(
		nodesOf(m.openAsk.wish).map((n) => [n.id, ref(n.mark)]),
		[['w-open-ask:ask', 'ask open']]
	);
	const has = (id: string, mark: string) => nodes.some((n) => n.id === id && ref(n.mark) === mark);
	ok(has('w-answered-ask:ask:answered', 'ask done'));
	ok(has('w-declined-ask:ask:answered', 'ask done'));
	ok(!nodes.some((n) => n.id === m.answeredAsk.wish));
	ok(!nodes.some((n) => n.id === m.declinedAsk.wish));
	// sub-wishes: their own wish node, never an ask, named handoff → their thread and linked to their parent
	const psub = nodesOf(m.personSub.wish);
	deepEqual(
		psub.map((n) => [n.id, ref(n.mark), n.handoff]),
		[['w-person-sub', 'wish open', { thread: 'credits', parent: 'w-root' }]]
	);
	const rsub = nodesOf(m.residentSub.wish);
	deepEqual(
		rsub.map((n) => [n.id, ref(n.mark), n.handoff]),
		[['w-resident-sub', 'wish open', { thread: 'web', parent: 'w-root' }]]
	);
	// a goal move and a plain wish: no handoff
	deepEqual(
		nodesOf(m.move.wish).map((n) => [ref(n.mark), n.handoff]),
		[['move open', undefined]]
	);
	deepEqual(
		nodesOf(m.plain.wish).map((n) => [ref(n.mark), n.handoff]),
		[['wish open', undefined]]
	);
});

test('timeline: an open ask the loom calls leaves no second ask node', () => {
	const m = members();
	const call = {
		kind: 'ask' as const,
		wish: m.openAsk.wish,
		line: m.openAsk.line,
		at: at(2),
		waits: 'person:ada'
	};
	const nodes = timeline({ id: 'inbox' }, [m.openAsk], [], [call], []).filter(
		(n): n is TimelineNode => 'mark' in n
	);
	deepEqual(
		nodes.filter((n) => n.wish === m.openAsk.wish).map((n) => [n.id, ref(n.mark)]),
		[['w-open-ask:ask', 'ask open']]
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

test('a result noted first and delivered after shows as one delivery', () => {
	const refs = (results: Result[]) =>
		deliveries(wish('w', { results }), []).map((d) => d.result.delivery_id);
	const noted = { delivery_id: 'd1', ref: 'a.md', at: at(1), delivered: false };
	deepEqual(refs([noted, { delivery_id: 'd2', ref: 'a.md', at: at(2), delivered: true }]), ['d2']);
	// another thing noted, or the same one noted again later, is its own row
	deepEqual(refs([noted, { delivery_id: 'd2', ref: 'b.md', at: at(2), delivered: true }]), [
		'd2',
		'd1'
	]);
	deepEqual(
		refs([
			{ ...noted, at: at(3) },
			{ delivery_id: 'd2', ref: 'a.md', at: at(2), delivered: true }
		]),
		['d1', 'd2']
	);
});

test("an ask answered in the person's letter is undoable, apart from a resident close", () => {
	const v = (as: string, evidence: string, writer = 'strand:s-1') => ({
		verdict: { as, evidence, writer, at: at(5), id: 'wish.verdict:x', ref: 'p-test/abc' }
	});
	const answered = wish('w-ask', v('answered', 'letter'));
	equal(answeredInLetter(answered)?.ref, 'p-test/abc');
	equal(residentClose(answered), undefined);
	equal(answeredInLetter(wish('w-ask', v('answered', 'letter', 'person:ada'))), undefined);
	equal(answeredInLetter(wish('w-ask', v('accepted', 'implied'))), undefined);
});
