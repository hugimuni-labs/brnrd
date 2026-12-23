import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';
for (const width of [390, 1440])
	for (const status of ['awake', 'asleep']) {
		test(`pinned computer ${width} ${status}`, async () => {
			const parts = fixture();
			parts['thread/alpha'].computer = { install: 'mac', name: 'MacBook', status };
			const B = await open({ parts: reindex(parts), viewport: { width, height: 900 } });
			try {
				await B.page.locator('[data-phone-place="work"]').click();
				const row = B.page.locator('.work-row[data-thread="alpha"]');
				assert.match(await row.innerText(), status === 'asleep' ? /MacBook · asleep/ : /MacBook/);
				await row.click();
				const head = B.page.locator('[data-column="alpha"] .heading');
				await head.waitFor();
				assert.match(await head.innerText(), status === 'asleep' ? /MacBook · asleep/ : /MacBook/);
				if (process.env.COMPUTER_SHOTS)
					await B.page.screenshot({ path: `${process.env.COMPUTER_SHOTS}/${width}-${status}.png` });
				assert.deepEqual(B.errors, []);
			} finally {
				await B.close();
			}
		});
	}

test('390 waiting row keeps computer, asleep and wait word readable', async () => {
	const parts = fixture();
	parts['thread/echo'].computer = { install: 'mac', name: 'Arseni MacBook Pro', status: 'asleep' };
	parts['thread/echo'].blocked_on = 'pr:app#12';
	const B = await open({ parts: reindex(parts), viewport: { width: 390, height: 900 } });
	try {
		await B.page.locator('[data-phone-place="work"]').click();
		const row = B.page.locator('.work-row[data-thread="echo"]');
		await row.waitFor();
		assert.match(await row.innerText(), /Arseni MacBook Pro · asleep/);
		assert.match(await row.locator('.wait-word').innerText(), /PR #12/);
		for (const selector of ['.computer', '.wait-word']) {
			const label = row.locator(selector);
			const box = await label.boundingBox();
			assert.ok(box && box.x >= 0 && box.x + box.width <= 390);
			assert.ok(await label.evaluate((el) => el.scrollWidth <= el.clientWidth));
		}
		assert.ok(await B.page.evaluate(() => document.documentElement.scrollWidth <= 390));
		if (process.env.COMPUTER_SHOTS)
			await B.page.screenshot({ path: `${process.env.COMPUTER_SHOTS}/390-asleep.png` });
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
