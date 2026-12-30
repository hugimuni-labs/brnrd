import { deepEqual, equal, ok } from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import { basename } from 'node:path';
import { chromium, webkit } from 'playwright';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const sample = `<!doctype html>
<meta http-equiv="refresh" content="0;url=/preview-probe">
<link rel="preconnect" href="https://preview.invalid">
<style>body { background: url(/preview-probe) }</style>
<h1>Attachment sample</h1>
<script>document.body.textContent = 'Script ran'; fetch('/preview-probe')</script>
<img src="/preview-probe">
<iframe src="/preview-probe"></iframe>
<details ontoggle="fetch('/preview-probe')">
<summary>Open the evidence</summary><p>Evidence revealed</p>
</details>
<a href="/preview-probe" target="_blank">External link</a>
${'<p>More evidence</p>'.repeat(40)}
<p>End of preview</p>`;

async function check(t, browserType, name, body, interaction) {
	const sha = createHash('sha256').update(body).digest('hex');
	const parts = fixture();
	const letter = {
		id: 's-inbox/html-preview',
		at: at(574),
		from: 's-inbox',
		to: 'channel:cloud/loom:ada',
		threads: ['inbox'],
		body: 'An attachment',
		blobs: [{ sha, mime: 'application/octet-stream', size: body.length, name }]
	};
	parts['conversation/0'] = [letter];
	parts['thread/inbox'].letters.push(letter);
	const { page, close, errors, requests } = await open({
		parts: reindex(parts),
		browserType,
		hasTouch: true,
		viewport: { width: 375, height: 812 }
	});
	t.after(close);
	await page.addInitScript(() => {
		window.brnrdApp = { settings() {} };
		Object.defineProperty(navigator, 'canShare', { value: () => true });
		Object.defineProperty(navigator, 'share', {
			value: async ({ files }) => {
				window.shared = [files[0].name, await files[0].text()];
			}
		});
	});
	await page.reload();
	const popups = [];
	page.on('popup', (popup) => popups.push(popup));
	await page.route('**/preview-probe', (route) => route.abort());
	await page.route(`**/v1/loom/file/${sha}*`, (route) =>
		route.fulfill({ body, contentType: 'application/octet-stream' })
	);
	await page.locator('#compose .face').tap();
	const chat = page.locator('.conversation-sheet');
	const url = page.url();
	await chat.getByText(name, { exact: true }).tap();
	const dialog = page.getByRole('dialog', { name, exact: true });
	await interaction(dialog, page);
	equal(await dialog.getByRole('button', { name: 'Retry' }).count(), 0);
	await dialog.getByRole('button', { name: 'Share' }).tap();
	await page.waitForFunction(() => window.shared);
	deepEqual(await page.evaluate(() => window.shared), [name, body.toString()]);
	await dialog.getByRole('button', { name: 'Close', exact: true }).tap();
	await dialog.waitFor({ state: 'hidden' });
	await chat.getByText(name, { exact: true }).waitFor();
	equal(page.url(), url);
	deepEqual(popups, []);
	equal(requests.includes('/preview-probe'), false);
	deepEqual(errors, []);
}

for (const browserType of [chromium, webkit]) {
	test(`mobile board opens HTML as an isolated, scrollable preview in ${browserType.name()}`, (t) =>
		check(t, browserType, 'sample.html', Buffer.from(sample), async (dialog) => {
			const frame = dialog.frameLocator('iframe');
			await frame.getByRole('heading', { name: 'Attachment sample' }).waitFor();
			await frame.getByText('Open the evidence').tap();
			await frame.getByText('Evidence revealed').waitFor();
			await frame.getByText('External link').tap();
			equal(await frame.getByRole('link').count(), 0);
			await frame.getByText('End of preview').scrollIntoViewIfNeeded();
			ok(await frame.locator('body').evaluate(() => scrollY > 0));
		}));

	test(`unsupported attachments can be shared without Retry in ${browserType.name()}`, (t) =>
		check(t, browserType, 'sample.xyz', Buffer.from('unsupported'), async (dialog) => {
			await dialog.getByText('No preview available for this file.').waitFor();
			equal(await dialog.locator('iframe').count(), 0);
		}));

	test(`script-only HTML shows a clear fallback in ${browserType.name()}`, (t) =>
		check(
			t,
			browserType,
			'script-only.html',
			Buffer.from(
				'<main></main><script>document.querySelector("main").textContent = "Generated";</script>'
			),
			async (dialog) => {
				await dialog
					.getByText('This HTML file has no readable content with scripts disabled.')
					.waitFor();
				equal(await dialog.locator('iframe').count(), 0);
			}
		));

	if (process.env.BRNRD_PRIVATE_HTML) {
		test(`local-only attachment smoke test in ${browserType.name()}`, async (t) => {
			const body = await readFile(process.env.BRNRD_PRIVATE_HTML);
			await check(
				t,
				browserType,
				basename(process.env.BRNRD_PRIVATE_HTML),
				body,
				async (dialog) => {
					const frame = dialog.frameLocator('iframe');
					const summary = frame.locator('summary').first();
					await summary.tap();
					ok(
						await frame
							.locator('details')
							.first()
							.evaluate((element) => element.open)
					);
				}
			);
		});
	}
}
