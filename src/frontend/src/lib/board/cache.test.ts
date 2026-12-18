import { deepEqual } from 'node:assert/strict';
import { test } from 'node:test';
import { CACHE_MAX_BYTES, evictions } from './cache.ts';

const record = (key: string, bytes: number, at: number) => ({ key, bytes, at });

test('the board cache evicts its oldest records first when over the byte cap', () => {
	const records = [
		record('/v1/loom/thread/recent', 400, 3000),
		record('/v1/loom/thread/oldest', 300, 1000),
		record('/v1/loom/thread/middle', 300, 2000)
	];
	deepEqual(evictions(records, 800), ['/v1/loom/thread/oldest']);
	deepEqual(evictions(records, 500), ['/v1/loom/thread/oldest', '/v1/loom/thread/middle']);
	deepEqual(evictions(records, 1000), []);
	deepEqual(evictions([], CACHE_MAX_BYTES), []);
});

test('an undated cached record is the oldest, and a record larger than the cap goes alone', () => {
	const records = [
		record('undated-b', 100, 0),
		record('dated-new', 100, 5000),
		record('undated-a', 100, 0),
		record('dated-old', 100, 4000)
	];
	deepEqual(evictions(records, 300), ['undated-a']);
	deepEqual(evictions(records, 200), ['undated-a', 'undated-b']);
	deepEqual(evictions(records, 199), ['undated-a', 'undated-b', 'dated-old']);
	deepEqual(evictions([record('huge', CACHE_MAX_BYTES + 1, 1)], CACHE_MAX_BYTES), ['huge']);
});
