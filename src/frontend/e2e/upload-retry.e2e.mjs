import { test } from 'node:test';
import { deepEqual, equal, match } from 'node:assert/strict';
import { webkit } from 'playwright';
import { open } from './harness.mjs';

for (const failure of ['network', 503]) {
	test(`phone send retries an upload after ${failure}, retaining earlier tokens`, async () => {
		const B = await open({ browserType: webkit, viewport: { width: 375, height: 812 } });
		try {
			const { page } = B;
			const uploads = [];
			let failed = false;
			let releaseRetry;
			const retryReleased = new Promise((resolve) => (releaseRetry = resolve));
			await page.route('**/v1/loom/files**', async (route) => {
				const name = new URL(route.request().url()).searchParams.get('name');
				uploads.push(name);
				if (name === 'second.txt' && !failed) {
					failed = true;
					if (failure === 'network') await route.abort('failed');
					else await route.fulfill({ status: failure, json: { error: 'temporarily unavailable' } });
					return;
				}
				if (name === 'second.txt') await retryReleased;
				await route.fulfill({ json: { file: name + '-token' } });
			});
			await page.evaluate(() => window.__board.go('inbox'));
			await page.locator('.conversation-sheet').waitFor();
			const composer = page.locator('#compose:visible').locator('..');
			await composer.locator('input[type=file]').setInputFiles(
				['first.txt', 'second.txt'].map((name) => ({
					name,
					mimeType: 'text/plain',
					buffer: Buffer.from(name)
				}))
			);
			await composer.locator('#say').fill('both attachments, once');
			await composer.getByRole('button', { name: 'send', exact: true }).click();
			await composer.locator('.err').waitFor();
			match(await composer.locator('.err').innerText(), /not sent yet, trying again/);
			releaseRetry();
			await page.waitForFunction(() => !window.__board.sendingMessage);
			equal(B.loom.sent.length, 1, 'one letter, without a second press');
			deepEqual(uploads, ['first.txt', 'second.txt', 'second.txt']);
			deepEqual(B.loom.sent[0].files, ['first.txt-token', 'second.txt-token']);
			equal(B.loom.sent[0].body, 'both attachments, once');
			equal(await composer.locator('#say').inputValue(), '');
			equal(await composer.locator('.attached-file').count(), 0);
			equal(B.errors.length, 0, B.errors.join('\n'));
		} finally {
			await B.close();
		}
	});
}
