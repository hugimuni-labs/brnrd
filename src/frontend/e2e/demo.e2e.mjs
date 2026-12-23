import assert from 'node:assert/strict';
import { test } from 'node:test';
import { open } from './harness.mjs';

test('a guest can browse and send in the demo without reaching an API', async () => {
	const B = await open({ path: '/demo', viewport: { width: 440, height: 956 } });
	const shots = process.env.BRNRD_E2E_SHOTS;
	const { page } = B;
	try {
		const exit = page.getByRole('link', { name: 'Exit demo' });
		for (const place of ['yours', 'work', 'made']) {
			await page.locator(`[data-phone-place="${place}"]`).click();
			assert.equal(await exit.isVisible(), true);
			if (shots) await page.screenshot({ path: `${shots}/demo-${place}.png` });
		}
		await page.getByRole('button', { name: 'Open brnrd', exact: true }).click();
		const form = page.locator('#compose:visible');
		await form.locator('textarea').fill('Can we add one more bike?');
		await form.locator('.send').click();
		await page.getByText('This is a demo. Your message stayed on this device.').waitFor();
		await page.locator('.body').getByText('Can we add one more bike?', { exact: true }).waitFor();
		await exit.click({ trial: true });
		if (shots) await page.screenshot({ path: `${shots}/demo-message.png` });
		assert.deepEqual(
			B.requests.filter((path) => path.startsWith('/v1/')),
			[]
		);
		assert.deepEqual(B.errors, []);
		await exit.click();
		await page.waitForURL('**/login');
	} finally {
		await B.close();
	}
});
