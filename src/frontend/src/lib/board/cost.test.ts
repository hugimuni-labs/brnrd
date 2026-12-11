import { test } from 'node:test';
import { equal } from 'node:assert/strict';
import { costKinds, costMissing, costShort } from './cost.ts';
import type { Cost } from './types.ts';

// deploy-gap's two bodies at 12:07Z on 2026-12-08, as `brnrd runtime cost` printed them.
const deployGap: Cost = {
	usage: { input: 396, output: 131_766, cache_read: 39_239_899, cache_write: 397_372 },
	weighted: 5_079_930,
	raw: 39_769_433,
	seconds: 7_590,
	bodies: 2,
	molts: 1,
	engines: ['claude'],
	unread: [],
	shared: [],
	teller: 'inbox'
};

test('the row says what the delivered letter says', () => {
	equal(costShort(deployGap), '5.1M weighted (39.8M raw, 99% cache reads) · 2h06m · 2 bodies');
	equal(
		costShort({ ...deployGap, bodies: 1, shared: ['w-other'] }),
		'5.1M weighted (39.8M raw, 99% cache reads) · 2h06m · 1 body · shared with w-other'
	);
});

test('the selected row keeps the kinds apart', () => {
	equal(
		costKinds(deployGap),
		'input 396 · output 131k · cache read 39.2M · cache write 397k · claude'
	);
});

test('what is left out is said, never folded into a number that looks whole', () => {
	equal(costMissing(deployGap), "not counted: inbox's reading and review");
	equal(costMissing({ ...deployGap, teller: null, unread: ['grok'] }), 'not counted: grok bodies');
	equal(costMissing({ ...deployGap, teller: null }), '');
	equal(
		costMissing({ ...deployGap, lost: ['codex'] }),
		"not counted: codex bodies with no record left, inbox's reading and review"
	);
});
