import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { webkit } from 'playwright';
import { open } from './harness.mjs';

const viewport = { width: 390, height: 844 };
for (const scale of [1, 1.15]) {
	test(`sending restores the phone sheet after keyboard dismissal at scale ${scale}`, async (t) => {
		const { page, close } = await open({ viewport, browserType: webkit, hasTouch: true });
		t.after(close);
		const show = () => page.locator('#compose .face').tap();
		await show();
		const sheet = page.locator('[data-sheet="conversation"]');
		const field = sheet.locator('textarea');
		await field.fill('After the keyboard closes');
		await page.evaluate(() => {
			Object.defineProperties(visualViewport, {
				height: { configurable: true, value: 430 },
				offsetTop: { configurable: true, value: 30 }
			});
			visualViewport.dispatchEvent(new Event('resize'));
		});
		const height = () => sheet.evaluate((el) => Math.round(el.getBoundingClientRect().height));
		equal(await height(), 430);
		const [response] = await Promise.all([
			page.waitForResponse(
				(response) =>
					response.url().endsWith('/v1/loom/letters') && response.request().method() === 'POST'
			),
			sheet.locator('.send').tap()
		]);
		equal(response.ok(), true);
		// Desktop WebKit has no iOS keyboard. Model a blur without a resize at 1× and a resize
		// that still reports a non-1 scale after the keyboard has gone at 1.15×.
		await page.evaluate(
			({ scale, full }) => {
				if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
				Object.defineProperties(visualViewport, {
					height: { configurable: true, value: full / scale },
					offsetTop: { configurable: true, value: 0 },
					scale: { configurable: true, value: scale }
				});
				if (scale !== 1) visualViewport.dispatchEvent(new Event('resize'));
				return new Promise((resolve) =>
					requestAnimationFrame(() => requestAnimationFrame(resolve))
				);
			},
			{ scale, full: viewport.height }
		);
		const afterSend = await height();

		// Exercise the actual grip handler, then reopen through the overview's chat button.
		const grip = await sheet.getByRole('button', { name: 'Close sheet' }).boundingBox();
		const x = grip.x + grip.width / 2;
		const y = grip.y + grip.height / 2;
		await page.mouse.move(x, y);
		await page.mouse.down();
		await page.mouse.move(x, y + 90);
		await page.mouse.up();
		await sheet.waitFor({ state: 'detached' });
		await show();
		deepEqual({ afterSend, reopened: await height() }, { afterSend: 844, reopened: 844 });
	});
}
