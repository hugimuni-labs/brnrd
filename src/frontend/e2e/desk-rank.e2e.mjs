// The asks on the desk in the resident's order (board.py rank_asks, letter 12064): what holds a goal before what
// holds only a wish, then the oldest; each card says why in one line, and the first says it is first.
import { after, before, test } from 'node:test';
import { deepEqual, equal, match } from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const home = () => {
	const parts = fixture();
	const calls = parts['thread/inbox'].board.calls;
	const charlie = calls.find((c) => c.kind === 'ask');
	// the older ask holds only a wish; the newer one holds the growth goal and the loom ranks it first
	Object.assign(charlie, {
		rank: 2,
		why: 'holds only its wish, no goal; open since 11-28 06:56Z'
	});
	calls.push({
		kind: 'ask',
		wish: 'w-growth00000000',
		line: 'four people to write to: send the notes?',
		at: new Date().toISOString(),
		waits: 'ada',
		rank: 1,
		why: 'first: holds the growth goal; open since 11-30 07:00Z'
	});
	return reindex(parts);
};

let B;
before(async () => {
	B = await open({ parts: home(), viewport: { width: 1200, height: 871 }, opened: null });
});
after(() => B?.close());

test('the desk lists the asks by the loom’s rank, not by age, each with its reason', async () => {
	const desk = B.page.locator('#desk');
	await desk.waitFor();
	const asks = await desk
		.locator('.call.ask')
		.evaluateAll((cs) =>
			cs.map((c) => [c.dataset.wish, c.querySelector('.desk-why')?.textContent])
		);
	deepEqual(asks, [
		['w-growth00000000', 'first: holds the growth goal; open since 11-30 07:00Z'],
		['w-charlie0000000', 'holds only its wish, no goal; open since 11-28 06:56Z']
	]);
	match(
		await desk.locator('.desk-why[data-rank="1"]').innerText(),
		/^first: holds the growth goal/
	);
	equal(await desk.locator('.desk-why').count(), 2, 'a verdict carries no rank line');
	deepEqual(B.errors, []);
});
