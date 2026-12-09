import { equal } from 'node:assert/strict';
import { test } from 'node:test';
import { nextPop } from './asksSeen.ts';

const ask = (wish: string, at = '2026-12-09T00:00:00Z') => ({ wish, at });

test('the first whole model seeds the set and pops nothing', () => {
	const r = nextPop(null, [ask('w-a'), ask('w-b')]);
	equal(r.pop, null);
	equal(r.seen.size, 2);
});

test('an ask that goes away and returns does not pop', () => {
	const first = nextPop(null, [ask('w-a'), ask('w-b')]);
	const gone = nextPop(first.seen, [ask('w-b')]);
	equal(gone.pop, null);
	const back = nextPop(gone.seen, [ask('w-a'), ask('w-b')]);
	equal(back.pop, null);
});

test('a new ask pops, once', () => {
	const first = nextPop(null, [ask('w-a')]);
	const r = nextPop(first.seen, [ask('w-a'), ask('w-n')]);
	equal(r.pop, 'w-n');
	equal(nextPop(r.seen, [ask('w-a'), ask('w-n')]).pop, null);
});

test('of two new asks the newest pops, wherever it sits in the list', () => {
	const first = nextPop(null, [ask('w-a')]);
	const r = nextPop(first.seen, [
		ask('w-old', '2026-12-09T01:00:00Z'),
		ask('w-new', '2026-12-09T02:00:00Z'),
		ask('w-a')
	]);
	equal(r.pop, 'w-new');
});
