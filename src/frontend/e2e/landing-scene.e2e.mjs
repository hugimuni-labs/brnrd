import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';

let harness;
before(async () => (harness = await open()));
after(() => harness?.close());

test('the playground loads settings from its hash and can export and restore them', async (t) => {
	const page = await harness.browser.newPage({ viewport: { width: 900, height: 650 } });
	t.after(() => page.close());
	await page.goto(new URL('/landing-playground#session=0.25&copy=false&real=0', harness.base).href);
	await page.getByText('Scene playground', { exact: true }).waitFor();
	assert.equal(await page.locator('meta[name=robots]').getAttribute('content'), 'noindex,nofollow');
	assert.equal(await page.getByRole('heading').count(), 0);
	await page.getByText('Show settings as text', { exact: true }).click();
	const settings = page.getByRole('textbox', { name: 'Scene settings JSON' });
	const values = JSON.parse(await settings.inputValue());
	assert.equal(values.session, 0.25);
	assert.equal(values.real, 0);
	assert.equal(values.slabs, 96);
	assert.equal(values.body, 'iris');
	await settings.fill(JSON.stringify({ session: 0.657, copy: true, real: 2.29 }));
	await page.getByRole('button', { name: 'Load settings' }).click();
	await page.getByRole('heading', { name: /Keep Claude Code/ }).waitFor();
	assert.equal(new URL(page.url()).hash, '');
});

test('graphic studies preserve the scene and share independent representation settings', async (t) => {
	const page = await harness.browser.newPage({ viewport: { width: 900, height: 650 } });
	t.after(() => page.close());
	await page.goto(
		new URL(
			'/landing-playground#medium=etch&projection=orthographic&ground=paper&copy=false&freeze=true',
			harness.base
		).href
	);
	await page.getByText('Scene playground', { exact: true }).waitFor();
	const graphic = page.locator('canvas.study-graphic');
	await graphic.waitFor();
	await page.waitForFunction(() => {
		const canvas = document.querySelector('canvas.study-graphic');
		const ctx = canvas?.getContext('2d');
		if (!canvas || !ctx) return false;
		const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
		// The plate must contain actual marks, not just an opaque paper background.
		for (let i = 4; i < pixels.length; i += 4) {
			if (pixels[i + 3] === 255 && Math.abs(pixels[i] - pixels[0]) > 25) return true;
		}
		return false;
	});
	assert.equal(await page.locator('div.stage').getAttribute('data-medium'), 'etch');
	await page.getByText('Show settings as text', { exact: true }).click();
	const settings = page.getByRole('textbox', { name: 'Scene settings JSON' });
	const values = JSON.parse(await settings.inputValue());
	assert.equal(values.medium, 'etch');
	assert.equal(values.projection, 'orthographic');
	assert.equal(values.freeze, true);
	assert.equal(values.slabs, 96);
	await settings.fill(JSON.stringify({ medium: 'field', ground: 'night', showBody: false }));
	await page.getByRole('button', { name: 'Load settings' }).click();
	assert.equal(await page.locator('div.stage').getAttribute('data-medium'), 'field');
	await page.getByText('Reset', { exact: true }).click();
	await graphic.waitFor({ state: 'hidden' });
	assert.equal(await page.locator('div.stage').getAttribute('data-medium'), 'cinema');
});
