import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';

for (const [engine, browserType] of [
	['chromium', chromium],
	['webkit', webkit]
]) {
	let harness;
	before(async () => {
		harness = await open({ browserType, path: '/landing', ready: '.weaver h1' });
	});
	after(() => harness?.close());

	for (const [width, height] of [
		[390, 844],
		[390, 664],
		[360, 620],
		[375, 553]
	]) {
		test(`${engine}: the first weaver panel fits ${width}×${height} before and after three asks`, async (t) => {
			const page = await harness.browser.newPage({
				viewport: { width, height },
				isMobile: true,
				hasTouch: true,
				reducedMotion: 'reduce'
			});
			t.after(() => page.context().close());
			await page.goto(new URL('/landing?wait=600', harness.base).href);
			await page.locator('.pips .on').waitFor({ state: 'attached' });
			const fit = async () => {
				assert.ok((await page.evaluate(() => scrollY)) <= 1);
				const overflow = await page
					.locator('#b1')
					.evaluate((panel) =>
						[panel, ...panel.querySelectorAll('h1, p, form, .chips, .next')]
							.filter((el) => el.getBoundingClientRect().bottom > window.innerHeight + 0.5)
							.map((el) => [el.textContent, el.getBoundingClientRect().bottom])
					);
				assert.deepEqual(overflow, []);
			};
			await fit();
			for (const [index, job] of [
				'Write the brief',
				'Check the fixtures',
				'Read the review'
			].entries()) {
				await page.getByRole('textbox', { name: 'Your ask' }).fill(job);
				await page
					.getByRole('button', { name: index ? 'Ask too' : 'Ask', exact: true })
					.click({ force: true });
				await page.getByRole('status').filter({ hasText: job }).waitFor();
			}
			await fit();
			assert.equal(await page.locator('.weaver .hand').count(), 0);
			assert.equal(
				await page.evaluate(() => JSON.parse(localStorage.getItem('brnrd.firstAsk')).body),
				'Write the brief'
			);
			assert.equal(
				await page.getByRole('link', { name: 'sign in', exact: true }).getAttribute('href'),
				'/login'
			);
			assert.equal(
				await page.getByRole('link', { name: 'pricing', exact: true }).getAttribute('href'),
				'/pricing'
			);
			await page.getByRole('link', { name: 'install', exact: true }).click();
			assert.match(page.url(), /#install$/);
			const code = page.locator('#cmd');
			assert.equal(await code.textContent(), 'curl -fsSL https://brnrd.dev/install | sh');
			assert.ok(await code.evaluate((el) => el.getBoundingClientRect().bottom <= innerHeight));
			assert.match(
				await page.locator('#b3').innerText(),
				/You switch that on once; it is off until you do\./
			);
		});
	}
}
