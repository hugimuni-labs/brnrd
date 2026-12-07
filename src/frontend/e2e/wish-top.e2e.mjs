// The thread's wish on top of its page (his 12798, 12809): always open as its rows on a desktop, rows and letters
// lighting each other, and a line saying where rows no longer on the list went. On a phone the thread still opens at
// its newest letters, and the wish rides over them as one pinned line that opens to its rows on a tap.
import { after, test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const LETTER = 's-test-brav1/a2';
const parts = () => {
	const p = fixture();
	const wish = p['thread/bravo'].wishes[0];
	wish.state = 'granting';
	wish.needs = {
		total: 3,
		met: 1,
		open: 2,
		proposed: 0,
		checked: 1,
		rows: [
			{ n: 1, words: 'one screen', state: 'changed', by_row: 5, letter: LETTER },
			{ n: 2, words: 'a link', state: 'changed', by_row: 6, letter: LETTER },
			{ n: 3, words: 'a film', state: 'dropped', letter: LETTER },
			{ n: 4, words: 'the headline', state: 'met', met_by: 'checked', letter: LETTER },
			{ n: 5, words: 'six screens', state: 'open', letter: LETTER },
			{ n: 6, words: 'a playground link', state: 'open', letter: LETTER }
		]
	};
	// enough letters that the pane scrolls, so the pin is seen holding over them
	const t = p['thread/bravo'];
	const base = t.letters.find((l) => l.id === LETTER);
	for (let i = 0; i < 30; i++)
		t.letters.push({
			...base,
			id: `s-test-brav1/f${i}`,
			body: `step ${i} landed`,
			at: `2026-10-27T10:${String(i).padStart(2, '0')}:00Z`
		});
	return reindex(p);
};

let B;
after(() => B?.close());

const show = async (page) => {
	await page.evaluate(() => window.__board.go('bravo'));
	await page.waitForFunction(() => window.__board.onScreen === 'bravo');
	const top = page.locator('[data-column="bravo"] .wish-top[data-wish="w-bravo0000000"]');
	await top.waitFor({ state: 'attached' });
	return top;
};

test('on a desktop the wish sits open as its rows, and a row and its letter light each other', async () => {
	B = await open({ viewport: { width: 1440, height: 900 }, parts: parts() });
	const top = await show(B.page);
	assert.equal(await top.locator('.wish-pin').isVisible(), false);
	assert.deepEqual(
		await top
			.locator(':scope .wish-body > .wish-top-rows > li')
			.evaluateAll((l) => l.map((x) => x.dataset.row)),
		['5', '6']
	);
	assert.equal(await top.locator('.rows-met summary').innerText(), '1 met');
	assert.match(
		await top.locator('.rows-gone').innerText(),
		/^rows 1, 2 rewritten as later rows; row 3 dropped; a row's earlier words open under it on a tap$/
	);
	await top.locator('li[data-row="5"] .row-pick').click();
	assert.match(
		await top.locator('li[data-row="5"] .row-earlier').innerText(),
		/one screen\s+row 1/
	);
	await B.page.locator(`[data-column="bravo"] [data-letter="${LETTER}"].wish-lit`).waitFor();
	const change = B.page.locator(`[data-column="bravo"] [data-letter="${LETTER}"] .letter-change`);
	assert.match(await change.innerText(), /added rows 1 \(now 5\), 2 \(now 6\), 3, 4/);
	await change.click();
	await top.locator('li[data-row="6"].lit').waitFor();
	await B.close();
	B = undefined;
});

test('on a phone the wish is one pinned line over the newest letters, and a tap opens its rows', async () => {
	B = await open({ viewport: { width: 390, height: 844 }, hasTouch: true, parts: parts() });
	const top = await show(B.page);
	const pin = top.locator('.wish-pin');
	await pin.waitFor();
	assert.match(await pin.innerText(), /1\/3\s+bravo happens/);
	assert.equal(await pin.getAttribute('aria-expanded'), 'false');
	assert.equal(await top.locator('.wish-body').isVisible(), false);
	// the pane opened at its newest letters, and the pin still sits at its top
	const pane = await top.evaluate((el) => {
		const m = el.closest('.messages');
		return {
			scrolled: m.scrollTop > 0,
			bottom: m.scrollTop + m.clientHeight >= m.scrollHeight - 2,
			top: m.getBoundingClientRect().top
		};
	});
	assert.ok(pane.scrolled && pane.bottom, 'the thread opens scrolled to its newest letter');
	const box = await pin.boundingBox();
	assert.ok(Math.abs(box.y - pane.top) < 4, `pin at ${box.y}, pane at ${pane.top}`);
	await pin.tap();
	assert.equal(await pin.getAttribute('aria-expanded'), 'true');
	await top.locator('.wish-body li[data-row="5"]').waitFor();
	if (process.env.HEAD_SHOTS)
		await B.page.screenshot({ path: `${process.env.HEAD_SHOTS}/wish-top-phone.png` });
	await pin.tap();
	assert.equal(await top.locator('.wish-body').isVisible(), false);
});
