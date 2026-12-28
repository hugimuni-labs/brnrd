import { deepEqual, equal, ok } from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { test } from 'node:test';
import { chromium, webkit } from 'playwright';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

// A red square at the centre lets us verify the renderer painted this file, not just a blank canvas.
function pdf() {
	const paint = '1 0 0 rg 50 100 100 100 re f\n';
	const objects = [
		'<< /Type /Catalog /Pages 2 0 R >>',
		'<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>',
		'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 300] /Resources << >> /Contents 4 0 R >>',
		`<< /Length ${paint.length} >>\nstream\n${paint}endstream`,
		'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Resources << >> >>'
	];
	let body = '%PDF-1.4\n';
	const offsets = objects.map((object, i) => {
		const offset = body.length;
		body += `${i + 1} 0 obj\n${object}\nendobj\n`;
		return String(offset).padStart(10, '0') + ' 00000 n \n';
	});
	const start = body.length;
	const size = objects.length + 1;
	body += `xref\n0 ${size}\n0000000000 65535 f \n${offsets.join('')}`;
	return Buffer.from(
		body + `trailer\n<< /Size ${size} /Root 1 0 R >>\nstartxref\n${start}\n%%EOF\n`
	);
}

const body = pdf();
const sha = createHash('sha256').update(body).digest('hex');
const name = 'TELOS.pdf';

for (const browserType of [chromium, webkit]) {
	test(`iPhone opens the PDF in chat and Made without leaving the app in ${browserType.name()}`, async (t) => {
		const parts = fixture();
		const letter = {
			id: 's-inbox/telos',
			at: at(574),
			from: 's-inbox',
			to: 'channel:cloud/loom:ada',
			threads: ['inbox'],
			body: 'The full report',
			blobs: [{ sha, mime: 'application/octet-stream', size: body.length, name }]
		};
		parts['conversation/0'] = [letter];
		parts['thread/inbox'].letters.push(letter);
		const { page, close, errors } = await open({
			parts: reindex(parts),
			browserType,
			hasTouch: true,
			viewport: { width: 390, height: 844 }
		});
		t.after(close);
		await page.addInitScript(() => {
			window.brnrdApp = { settings() {} };
		});
		await page.reload();
		const escapes = [];
		page.on('popup', () => escapes.push('popup'));
		page.on('download', () => escapes.push('download'));
		let offline = false;
		await page.route(`**/v1/loom/file/${sha}*`, (route) =>
			offline
				? route.fulfill({ status: 404, headers: { 'Cache-Control': 'no-store' } })
				: route.fulfill({
						body,
						contentType: 'application/octet-stream',
						headers: {
							'Content-Disposition': "attachment; filename*=UTF-8''TELOS.pdf",
							'Content-Security-Policy': 'sandbox',
							'X-Content-Type-Options': 'nosniff'
						}
					})
		);

		const dialog = page.getByRole('dialog', { name, exact: true });
		async function readAndClose() {
			const canvas = dialog.locator('canvas').first();
			await canvas.waitFor();
			await page.waitForFunction(
				(el) => {
					const [r, g, b, a] = el
						.getContext('2d')
						.getImageData(el.width / 2, el.height / 2, 1, 1).data;
					return r > 240 && g < 15 && b < 15 && a === 255;
				},
				await canvas.elementHandle()
			);
			const before = await canvas.boundingBox();
			await dialog.getByRole('button', { name: 'Zoom' }).tap();
			ok((await canvas.boundingBox()).width > 2 * before.width);
			await dialog.getByRole('button', { name: 'Fit' }).tap();
			await dialog.getByRole('button', { name: 'Next' }).tap();
			await page.waitForFunction(
				(el) => el.width > el.height && !el.hidden,
				await canvas.elementHandle()
			);
			await dialog.getByRole('button', { name: 'Previous' }).tap();
			await page.waitForFunction(
				(el) => el.width < el.height && !el.hidden,
				await canvas.elementHandle()
			);
			await dialog.getByRole('button', { name: 'Close', exact: true }).tap();
			await dialog.waitFor({ state: 'hidden' });
		}

		await page.locator('#compose .face').tap();
		const chat = page.locator('.conversation-sheet');
		const file = chat.getByText(name);
		const chatUrl = page.url();
		await file.tap();
		await readAndClose();
		await file.waitFor();
		equal(page.url(), chatUrl);
		await chat.getByRole('button', { name: 'Back', exact: true }).tap();
		await page.locator('[data-phone-place="made"]').tap();
		const title = page.locator(`[data-key="made:blob:${sha}"] .title`);
		offline = true;
		await title.tap();
		await dialog.getByText('Could not open this PDF.').waitFor();
		offline = false;
		await dialog.getByRole('button', { name: 'Retry' }).tap();
		await readAndClose();
		await title.waitFor();
		deepEqual(escapes, []);
		deepEqual(errors, []);
	});
}
