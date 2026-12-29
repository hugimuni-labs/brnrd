import { webkit } from 'playwright';
import { test } from 'node:test';
import { ok, equal, deepEqual } from 'node:assert/strict';
import { open } from './harness.mjs';

test('iPad keeps the board and unsent message usable across rotation and split view', async (t) => {
	const { page, close, errors } = await open({
		viewport: { width: 834, height: 1112 },
		browserType: webkit,
		hasTouch: true,
		site: { deployment: 'cloud', tree: null, features: ['account', 'consent'] }
	});
	t.after(close);
	await page.addInitScript(() => {
		window.brnrdApp = {
			settings() {
				window.settingsOpened = true;
			}
		};
	});
	await page.reload();
	await page.locator('#say').fill('keep this draft');
	for (const [width, height] of [
		[834, 1112],
		[1112, 834],
		[1366, 1024],
		[768, 1024],
		[375, 1112],
		[834, 1112]
	]) {
		await page.setViewportSize({ width, height });
		await page.waitForFunction(
			(w) => document.querySelector('.brd')?.getBoundingClientRect().width === w,
			width,
			{ timeout: 3000 }
		);
		await page.locator('#say').waitFor();
		if (process.env.BRNRD_VIEWPORT_SHOTS)
			await page.screenshot({ path: process.env.BRNRD_VIEWPORT_SHOTS + '/ipad-' + width + '.png' });
		for (const selector of ['#account', '#say', '#compose .send']) {
			const box = await page.locator(selector).boundingBox();
			ok(
				box &&
					box.x >= 0 &&
					box.y >= 0 &&
					box.x + box.width <= width + 1 &&
					box.y + box.height <= height + 1,
				selector + ' ' + width + ' ' + JSON.stringify(box)
			);
		}
		equal(await page.locator('#say').inputValue(), 'keep this draft');
	}
	await page.locator('#say').focus();
	await page.evaluate(() => {
		Object.defineProperty(visualViewport, 'height', { configurable: true, value: 640 });
		visualViewport.dispatchEvent(new Event('resize'));
	});
	await page.waitForFunction(
		() => document.querySelector('#compose .send').getBoundingClientRect().bottom <= 640,
		null,
		{ timeout: 5000 }
	);
	await page.evaluate(() => {
		delete visualViewport.height;
		visualViewport.dispatchEvent(new Event('resize'));
	});
	await page.waitForFunction(
		() => document.querySelector('.brd').getBoundingClientRect().height === 1112
	);
	await page.locator('#account').tap();
	equal(await page.evaluate(() => window.settingsOpened), true);
	deepEqual(errors, []);
});
