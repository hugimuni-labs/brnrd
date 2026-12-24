import { test } from 'node:test';
import { equal } from 'node:assert/strict';
import { join } from 'node:path';
import { chromium, webkit } from 'playwright';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const root = 'https://github.com/example/self';
const path = 'threads/bravo/README.md';
const reader = root + '/blob/main/' + path;

for (const browserType of [chromium, webkit]) {
	for (const surface of ['yours', 'timeline']) {
		test(`a delivery file opens from ${surface} in ${browserType.name()}`, async (t) => {
			const parts = fixture();
			const bravo = parts['thread/bravo'];
			const threadUrl = root + '/tree/main/threads/bravo';
			bravo.url = threadUrl;
			parts.index.threads.find((thread) => thread.id === 'bravo').url = threadUrl;
			bravo.wishes[0].results[0].kind = 'file';
			const { page, close } = await open({
				parts: reindex(parts),
				browserType,
				hasTouch: true,
				viewport: { width: 390, height: 844 }
			});
			t.after(close);
			await page
				.context()
				.route(reader, (route) =>
					route.fulfill({ contentType: 'text/html', body: '<h1>Bravo document</h1>' })
				);
			const card = page.locator('.phone-feed [data-yours-wish="w-bravo0000000"]');
			const sheet = page.locator('.column[data-column="bravo"]');
			if (surface === 'timeline')
				await card.getByRole('button', { name: 'delivery', exact: true }).tap();
			const row =
				surface === 'yours'
					? card.locator('[data-strip="file"] .rs-line')
					: sheet.locator('[data-result="file"]').filter({ hasText: path });
			await row.scrollIntoViewIfNeeded();
			if (process.env.DELIVERY_SHOTS && browserType === chromium)
				await page.screenshot({ path: join(process.env.DELIVERY_SHOTS, surface + '.png') });
			const before = await sheet.locator('.trace-selected').count();
			const [document] = await Promise.all([
				page.waitForEvent('popup', { timeout: 3000 }),
				row.tap()
			]);
			await document.getByRole('heading', { name: 'Bravo document' }).waitFor();
			equal(document.url(), reader);
			equal(await sheet.isVisible(), surface === 'timeline');
			equal(await sheet.locator('.trace-selected').count(), before);
		});
	}
}
