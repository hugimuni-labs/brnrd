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
			const status = page.locator('.conversation-sheet .chat-queue [role=status]').filter({
				hasText: 'not sent yet, trying again'
			});
			await status.waitFor();
			match(await status.innerText(), /not sent yet, trying again/);
			releaseRetry();
			await page.waitForFunction(() => !window.__board.sendingMessage);
			equal(B.loom.sent.length, 1, 'one letter, without a second press');
			deepEqual(uploads, ['first.txt', 'second.txt', 'second.txt']);
			deepEqual(B.loom.sent[0].files, ['first.txt-token', 'second.txt-token']);
			equal(B.loom.sent[0].body, 'both attachments, once');
			await page.waitForFunction(() => document.querySelector('#say')?.value === '');
			await composer.locator('.attached-file').first().waitFor({ state: 'detached' });
			equal(await composer.locator('#say').inputValue(), '');
			equal(await composer.locator('.attached-file').count(), 0);
			equal(B.errors.length, 0, B.errors.join('\n'));
		} finally {
			await B.close();
		}
	});
}

for (const status of [410, 400])
	for (const refusals of [1, 2]) {
		test(`phone send repairs missing-file ${status} once, with ${refusals} refusals`, async () => {
			const B = await open({ browserType: webkit, viewport: { width: 375, height: 812 } });
			try {
				const { page } = B;
				let uploads = 0,
					letters = 0;
				const error = `a file is gone from the ${status === 410 ? 'server' : 'board'}: attach it again`;
				await page.route('**/v1/loom/files**', (route) =>
					route.fulfill({ json: { file: 'token-' + ++uploads } })
				);
				await page.route('**/v1/loom/letters', async (route) => {
					if (++letters <= refusals) await route.fulfill({ status, json: { error } });
					else await route.continue();
				});
				await page.evaluate(() => window.__board.go('inbox'));
				await page.locator('.conversation-sheet').waitFor();
				const composer = page.locator('#compose:visible').locator('..');
				await composer.locator('input[type=file]').setInputFiles({
					name: 'kept.txt',
					mimeType: 'text/plain',
					buffer: Buffer.from('keep this')
				});
				await composer.locator('#say').fill('keep the text too');
				await composer.getByRole('button', { name: 'send', exact: true }).click();
				await page.waitForFunction(() => !window.__board.sendingMessage);
				equal(uploads, 2, 'one repair uploads a fresh token');
				equal(letters, 2, 'only one automatic repair');
				if (refusals === 2) {
					equal(B.loom.sent.length, 0);
					const bubble = page.locator('.conversation-sheet article[data-outbox]');
					equal(await bubble.getByRole('status').innerText(), 'not sent: ' + error);
					equal(await bubble.getByText('keep the text too', { exact: true }).isVisible(), true);
					equal(await bubble.getByText('kept.txt', { exact: true }).isVisible(), true);
					equal(await composer.locator('#say').inputValue(), '');
					await bubble.getByRole('button', { name: 'Retry' }).click();
					await bubble.waitFor({ state: 'detached' });
					equal(uploads, 3, 'a later press replaces the second dead token too');
				}
				equal(B.loom.sent.length, 1);
				deepEqual(B.loom.sent[0].files, ['token-' + uploads]);
				equal(B.loom.sent[0].body, 'keep the text too');
				equal(B.errors.length, 0, B.errors.join('\n'));
			} finally {
				await B.close();
			}
		});
	}
