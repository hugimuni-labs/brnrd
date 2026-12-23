import { test } from 'node:test';
import { equal } from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

for (const { viewport, destination, browserType } of [
	{ viewport: { width: 1440, height: 900 }, destination: 'bravo', browserType: chromium },
	{ viewport: { width: 1440, height: 900 }, destination: 'inbox', browserType: chromium },
	{ viewport: { width: 390, height: 844 }, destination: 'bravo', browserType: webkit }
]) {
	test(`at ${viewport.width}, a reply to a delivery in a settled thread follows its opener to ${destination}`, async (t) => {
		const parts = fixture();
		parts.index.threads.find((thread) => thread.id === 'golf').opened_by = 'thread:hotel';
		parts.index.threads.find((thread) => thread.id === 'hotel').opened_by = 'thread:' + destination;
		parts['thread/golf'].letters.push({
			id: 'landing-delivery',
			at: at(990),
			from: 's-test-golf00',
			body: 'The landing look is ready.',
			threads: ['golf']
		});
		const B = await open({ parts: reindex(parts), viewport, browserType });
		t.after(() => B.close());
		const page = B.page;
		await B.show('golf');
		const delivery = page
			.locator('[data-column="golf"] [data-letter="landing-delivery"]:visible')
			.first();
		await delivery.getByRole('button', { name: 'Reply', exact: true }).click({ timeout: 5000 });
		const name = destination === 'inbox' ? 'the main conversation' : destination;
		await page.getByText('Reply goes to ' + name, { exact: true }).waitFor({ timeout: 5000 });
		await page.locator('#say').fill('The landing looks good.');
		const posted = page.waitForRequest(
			(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
		);
		await page.locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
		const payload = (await posted).postDataJSON();
		equal(payload.body, 'The landing looks good.');
		equal(payload.re, 'landing-delivery');
		equal(payload.thread, 'golf');
		if (destination === 'inbox') {
			await page
				.locator('.desk-chat')
				.getByText('The landing looks good.', { exact: true })
				.waitFor();
		} else {
			await page.locator('#board > .slot.opened [data-column="bravo"]').waitFor();
		}
		await page.locator('#board > .slot.opened [data-column="golf"]').waitFor({ state: 'hidden' });
		equal(B.errors.length, 0, B.errors.join('\n'));
	});
}
