import { test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

test('the body menu opens at its trigger, rounds fuel, and dismisses without closing the thread', async () => {
	const parts = fixture();
	parts.index.bodies = { choices: ['claude/opus'] };
	parts.index.fuel[0].gauges[1].left_pct = 48.290079832077026;
	reindex(parts);
	const board = await open({ parts, opened: 'bravo' });
	try {
		const { page } = board;
		const pill = page.locator('.to-body');
		const menu = page.getByRole('menu', { name: 'Switch the body on bravo' });
		await pill.click();
		assert.match(await menu.innerText(), /week 48% left/);
		assert.ok(Math.abs((await pill.boundingBox()).x - (await menu.boundingBox()).x) <= 1);
		await page.keyboard.press('Escape');
		await menu.waitFor({ state: 'hidden' });
		assert.ok(await page.locator('[data-column="bravo"]').isVisible());
		await pill.click();
		await page.locator('[data-column="bravo"] h2 .name').click();
		await menu.waitFor({ state: 'hidden' });
	} finally {
		await board.close();
	}
});
