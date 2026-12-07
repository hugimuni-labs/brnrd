// A wish's requirement rows on the board (his 12736): the thread's head says rows met of all, a bar solid for rows
// checked against a file and pale for rows met on word, and how many wait on his word; the wish's line in the
// ledger carries its own m/t.
import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

let B;
before(async () => {
	const parts = fixture();
	const wish = parts['thread/bravo'].wishes[0];
	wish.needs = {
		total: 4,
		met: 2,
		open: 1,
		proposed: 1,
		checked: 1,
		rows: [
			{
				n: 3,
				words: 'six screens from the handover file',
				state: 'open',
				source: 'file handover.md'
			},
			{ n: 4, words: 'a playground link', state: 'proposed', source: 'my proposal' },
			{ n: 1, words: "the mock's headline and type", state: 'met', met_by: 'checked' },
			{ n: 2, words: 'the wheel on the first screen', state: 'met', met_by: 'word' }
		]
	};
	// the delivery named a row it leaves for later
	const delivered = (wish.results ?? []).find((r) => r.delivered);
	if (delivered) delivered.not_yet = [3];
	B = await open({ viewport: { width: 1440, height: 900 }, parts: reindex(parts) });
});
after(() => B?.close());

test("the thread's head counts its rows and the ones waiting on his word", async () => {
	await B.page.evaluate(() => window.__board.go('bravo'));
	await B.page.waitForFunction(() => window.__board.onScreen === 'bravo');
	const rows = B.page.locator('[data-column="bravo"] .heading .rows');
	await rows.waitFor();
	assert.match(await rows.innerText(), /rows 2\/4/);
	assert.equal(
		await B.page.locator('[data-column="bravo"] .heading .rows-yours').innerText(),
		'1 yours'
	);
	const title = await rows.getAttribute('title');
	assert.match(title, /^2 of 4 rows met \(1 checked, 1 on word\)\n3\. \[open\] six screens/);
	if (process.env.HEAD_SHOTS) {
		const box = await B.page.locator('[data-column="bravo"] .heading').boundingBox();
		await B.page.screenshot({
			path: `${process.env.HEAD_SHOTS}/wish-rows-head.png`,
			clip: {
				x: box.x - 8,
				y: Math.max(0, box.y - 8),
				width: box.width + 16,
				height: box.height + 16
			}
		});
	}
});

test("the wish's node in the thread carries its own m/t", async () => {
	await B.page.evaluate(() => window.__board.go('bravo'));
	const own = B.page.locator('[data-column="bravo"] .thread-node .outline-rows').first();
	await own.waitFor();
	assert.equal(await own.innerText(), 'rows 2/4');
	if (process.env.HEAD_SHOTS) {
		const row = B.page.locator('[data-column="bravo"] .thread-node:has(.outline-rows)').first();
		await row.screenshot({ path: `${process.env.HEAD_SHOTS}/wish-rows-wish.png` });
	}
});

test('a delivery that leaves rows says which', async () => {
	await B.page.evaluate(() => window.__board.go('bravo'));
	const left = B.page.locator('[data-column="bravo"] .thread-node .not-yet').first();
	await left.waitFor();
	assert.match(await left.innerText(), /leaves row 3 for later/);
	if (process.env.HEAD_SHOTS)
		await B.page
			.locator('[data-column="bravo"] .thread-node:has(.not-yet)')
			.first()
			.screenshot({ path: `${process.env.HEAD_SHOTS}/wish-rows-delivery.png` });
});

test('a thread with no rows shows no count', async () => {
	await B.page.evaluate(() => window.__board.go('alpha'));
	await B.page.waitForFunction(() => window.__board.onScreen === 'alpha');
	await B.page.locator('[data-column="alpha"] .heading .state').waitFor();
	assert.equal(await B.page.locator('[data-column="alpha"] .heading .rows').count(), 0);
});
