import { test } from 'node:test';
import assert from 'node:assert/strict';
import { foldBetween } from './fold.ts';

const ids = 'abcdefgh'.split('');
const shape = (pieces: ReturnType<typeof foldBetween<string>>) =>
	pieces.map((p) => ('fold' in p ? `[${p.items.join('')}]` : p.item)).join(' ');

test('a run between two chain nodes folds; the ends stay open', () => {
	const chain = new Set(['b', 'e', 'f']);
	assert.equal(shape(foldBetween(ids, (x) => chain.has(x), String)), 'a b [cd] e f g h');
});

test('every run between chain nodes folds on its own, keyed by its first item', () => {
	const chain = new Set(['a', 'c', 'h']);
	const pieces = foldBetween(ids, (x) => chain.has(x), String);
	assert.equal(shape(pieces), 'a [b] c [defg] h');
	assert.deepEqual(
		pieces.flatMap((p) => ('fold' in p ? [p.fold] : [])),
		['b', 'd']
	);
});

test('an opened run shows its items again, the others stay folded', () => {
	const chain = new Set(['a', 'c', 'h']);
	assert.equal(
		shape(foldBetween(ids, (x) => chain.has(x), String, new Set(['d']))),
		'a [b] c d e f g h'
	);
});

test('no chain, or a chain of one, folds nothing', () => {
	assert.equal(shape(foldBetween(ids, () => false, String)), ids.join(' '));
	assert.equal(shape(foldBetween(ids, (x) => x === 'd', String)), ids.join(' '));
});
