// The overview counts what waits on him over every thread; the inbox's folded line counts its own share and says so,
// "1 of 2", so the two numbers on one screen read as one question at two scopes (live board, 2026-11-28: 18 and 15).
// Opening that line opens the asks and the verdicts; the unmarked stay behind their own count until it is pressed
// (his 11986: 290 cards on one tap).
import { after, before, test } from 'node:test';
import { equal } from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const parts = () => {
	const p = fixture();
	p['thread/delta'].board = {
		...p['thread/delta'].board,
		calls: [
			{
				kind: 'ask',
				wish: 'w-delta0000000',
				line: 'which door?',
				at: '2026-10-27T09:00:00Z',
				waits: 'ada'
			}
		]
	};
	const stale = (n) => ({
		kind: 'verdict',
		wish: `w-stale${n}0000000`,
		line: `old delivery ${n}`,
		at: '2026-10-01T09:00:00Z',
		stale: true
	});
	p['thread/inbox'].board.calls.push(stale(1), stale(2));
	return reindex(p);
};

let B;
before(async () => {
	B = await open({ parts: parts() });
	await B.page.waitForSelector('[data-column="inbox"] .cfold');
});
after(() => B?.close());

test('the inbox line counts its share of the overview’s asks, in the overview’s own number', async () => {
	const sw = B.page.locator('#overview [data-focus-switch]');
	equal(await sw.locator('[data-place="asks"]').getAttribute('data-count'), '2');
	equal(await sw.locator('[data-place="judge"]').getAttribute('data-count'), '1');
	equal(
		await B.page.locator('[data-column="inbox"] .cfold').innerText(),
		'▸ 1 of 2 asks · 1 to judge · 2 older to judge · 1 answered'
	);
});

test('opening the line opens asks and verdicts; the unmarked open on their own count', async () => {
	const col = B.page.locator('[data-column="inbox"]');
	await col.locator('.cfold').first().click();
	equal(await col.locator('.call').count(), 3, 'the ask, the verdict and the answered one');
	equal(await col.locator('.cunmark').innerText(), '▸ 2 older to judge');
	await col.locator('.cunmark').click();
	equal(await col.locator('.call').count(), 5);
	equal(await col.locator('.cunmark').count(), 0);
	// shut and open again: the unmarked are behind their count once more
	await col.locator('.cfold').first().click();
	await col.locator('.cfold').first().click();
	equal(await col.locator('.call').count(), 3);
	equal(B.errors.length, 0, B.errors.join('\n'));
});
