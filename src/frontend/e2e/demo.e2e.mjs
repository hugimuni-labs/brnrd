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
		await page
			.locator('.conversation-sheet')
			.getByText('The sign asks people to bring their bike', { exact: false })
			.waitFor();
		const ask = page.locator('.conversation-sheet [data-item="w-demoshopslot:ask"]');
		await ask.locator('.body').waitFor();
		assert.match(
			await ask.locator('.body').innerText(),
			/Should we keep the last slot for walk-ins\?/
		);
		const form = page.locator('#compose:visible');
		await form.locator('textarea').fill('Can we add one more bike?');
		await form.locator('.send').click();
		const message = page.locator('.body').getByText('Can we add one more bike?', { exact: true });
		const reply = page.getByText('This is a demo. Your message stayed on this device.');
		await message.waitFor();
		await reply.waitFor();
		assert.ok((await message.boundingBox()).y < (await reply.boundingBox()).y);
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
