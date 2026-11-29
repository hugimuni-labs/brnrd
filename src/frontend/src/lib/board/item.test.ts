import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import {
	around,
	cited,
	deliveries,
	filings,
	letterMark,
	threadOf,
	verdictMark,
	wishMark
} from './item.ts';
import type { MarkRef } from '../marks.ts';
import type { Letter, Model, Wish } from './types.ts';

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
const model = (letters: Letter[], wishes: Wish[]): Model =>
	({
		threads: [],
		letters,
		byId: new Map(letters.map((l) => [l.id, l])),
		wishes,
		tools: {},
		live: {},
		fuel: [],
		machines: [],
		person: 'ada'
	}) as Model;

test('a letter feeding two wishes files as both, each with its mark and time', () => {
	const l: Letter = {
		id: 'letter:tg:11946',
		at: at(0),
		from: 'person:ada',
		person: true,
		body: 'the pictures',
		wishes: [
			{ wish: 'w-a', line: 'the row', state: 'read', stamps: [] },
			{ wish: 'w-b', line: 'the redesign', state: 'read', stamps: [] }
		]
	};
	const m = model([l], [wish('w-a', { at: at(2) }), wish('w-b', { at: at(3) })]);
	deepEqual(
		filings(l, m).map((f) => [f.k, f.wish, f.mark && ref(f.mark), f.at]),
		[
			['wish', 'w-a', 'wish open', at(2)],
			['wish', 'w-b', 'wish open', at(3)]
		]
	);
});

test('chatter, silent, held and correction are said in words, and no filing says "not filed"', () => {
	const m = model([{ id: 'r', at: at(4), from: 's-x', body: '' }], []);
	const base = { at: at(0), from: 'person:ada', person: true, body: '' };
	const f = (l: Partial<Letter>) => filings({ id: 'l', ...base, ...l } as Letter, m)[0];
	deepEqual([f({ chatter: ['r'] }).k, f({ chatter: ['r'] }).at], ['chatter', at(4)]);
	equal(f({ triage: 'silent joke' }).text, 'silent · joke');
	equal(f({ triage: 'held sender-mismatch' }).text, 'held · sender-mismatch');
	equal(f({ triage: 'correction people/ada/page.md' }).k, 'correction');
	deepEqual([f({}).k, f({}).text], ['none', 'not filed']);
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

test('his letter is sent until something came of it, then processed; the resident writes, the loom notices', () => {
	const l = (x: Partial<Letter>) =>
		({ id: 'l', at: at(0), from: 'person:ada', body: '', ...x }) as Letter;
	equal(ref(letterMark(l({ person: true }))), 'letter sent');
	equal(ref(letterMark(l({ person: true, triage: 'silent joke' }))), 'letter processed');
	equal(ref(letterMark(l({ from: 's-x' }))), 'letter res');
	equal(ref(letterMark(l({ from: 'loom', notice: true }))), 'letter loom');
});

test('every cited letter is above a wish, oldest first, each once', () => {
	const ls: Letter[] = [
		{ id: 'b', at: at(2), from: 'person:ada', body: '' },
		{ id: 'a', at: at(1), from: 'person:ada', body: '' }
	];
	const w = wish('w', {
		says: [
			{ id: 'b', quote: '', cites: 'whole' },
			{ id: 'a', quote: '', cites: 'span' },
			{ id: 'b', quote: 'x', cites: 'span' }
		]
	});
	deepEqual(
		cited(w, model(ls, [w])).map((l) => l.id),
		['a', 'b']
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
	equal(ref(verdictMark({ result: {}, said: [] })), 'verdict wait');
});

test('time reads a letter in the column it was pressed in, else its own thread, among its neighbours', () => {
	const ls: Letter[] = [0, 1, 2, 3, 4, 5, 6, 7, 8].map((i) => ({
		id: 'l' + i,
		at: at(i),
		from: 's-x',
		body: '',
		threads: i === 4 ? ['inbox', 'web'] : ['web']
	}));
	equal(threadOf({ letter: ls[4] }, 'inbox'), 'inbox');
	equal(threadOf({ letter: ls[4] }, null), 'web');
	equal(threadOf({ wish: wish('w', { thread: 'docs' }) }, 'web'), 'docs');
	const r = around(ls, 'web', at(4), 'l4');
	deepEqual(
		[r.before.map((l) => l.id), r.after.map((l) => l.id)],
		[
			['l2', 'l3'],
			['l5', 'l6', 'l7', 'l8']
		]
	);
	deepEqual(around(ls, null, at(4), 'l4'), { before: [], after: [] });
});
