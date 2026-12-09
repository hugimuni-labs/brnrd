import { test } from 'node:test';
import { deepEqual, equal, match } from 'node:assert/strict';
import { join } from 'node:path';
import { deflateSync } from 'node:zlib';
import { open } from './harness.mjs';

// A phone screenshot, small: a real PNG, so the preview and the thumbnail draw it.
function png(width, height) {
	const crcTable = Array.from({ length: 256 }, (_, n) => {
		let c = n;
		for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
		return c >>> 0;
	});
	const crc = (buf) => {
		let c = 0xffffffff;
		for (const byte of buf) c = crcTable[(c ^ byte) & 0xff] ^ (c >>> 8);
		return (c ^ 0xffffffff) >>> 0;
	};
	const chunk = (kind, data) => {
		const head = Buffer.alloc(4);
		head.writeUInt32BE(data.length);
		const body = Buffer.concat([Buffer.from(kind), data]);
		const tail = Buffer.alloc(4);
		tail.writeUInt32BE(crc(body));
		return Buffer.concat([head, body, tail]);
	};
	const ihdr = Buffer.alloc(13);
	ihdr.writeUInt32BE(width, 0);
	ihdr.writeUInt32BE(height, 4);
	ihdr.set([8, 2, 0, 0, 0], 8);
	const rows = [];
	for (let y = 0; y < height; y++) {
		const row = [0];
		for (let x = 0; x < width; x++) row.push(40 + (x * 200) / width, 90, 200 - (y * 150) / height);
		rows.push(Buffer.from(row));
	}
	return Buffer.concat([
		Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
		chunk('IHDR', ihdr),
		chunk('IDAT', deflateSync(Buffer.concat(rows))),
		chunk('IEND', Buffer.alloc(0))
	]);
}

test('a picture picked in the box at 390 px is put, previewed, sent on the letter and shown as a thumbnail', async (t) => {
	const B = await open({ viewport: { width: 390, height: 844 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	const shots = process.env.BRNRD_FILES_SHOTS;
	const shot = png(120, 240);
	const put = [];
	await page.route('**/v1/loom/files**', async (route) => {
		const request = route.request();
		put.push({
			name: new URL(request.url()).searchParams.get('name'),
			type: request.headers()['content-type'],
			bytes: request.postDataBuffer()
		});
		await route.fulfill({
			json: { file: 'tok-' + put.length, name: 'x', mime: 'image/png', size: 1 }
		});
	});
	const composer = page.locator('#compose').locator('..');
	const say = composer.locator('#say');
	const attach = composer.getByRole('button', { name: 'Attach a file', exact: true });
	await attach.waitFor();
	// the boot curtain (+layout.svelte) covers the page for about 1.2 s after mount
	await page.locator('.boot-glitch').waitFor({ state: 'detached' });

	// Past the cap: refused in the box with a line he can read, nothing put.
	await composer.locator('input[type=file]').setInputFiles({
		name: 'huge.png',
		mimeType: 'image/png',
		buffer: Buffer.alloc(10 * 1024 * 1024 + 1)
	});
	match(
		await composer.locator('.file-note').innerText(),
		/huge\.png is 10\.0 MB: a file is at most 10 MB/
	);
	equal(await composer.locator('.attached-file').count(), 0);

	if (shots) await page.screenshot({ path: join(shots, 'files-too-big.png') });
	const chooser = page.waitForEvent('filechooser', { timeout: 5000 });
	await attach.tap();
	await (
		await chooser
	).setFiles({ name: 'Screenshot 2026-12-02.png', mimeType: 'image/png', buffer: shot });
	const preview = composer.locator('.attached-file img');
	await preview.waitFor();
	equal(await preview.getAttribute('alt'), 'Screenshot 2026-12-02.png');
	equal(await preview.evaluate((img) => img.decode().then(() => img.naturalWidth)), 120);
	await say.fill('the board on my phone');
	if (shots) await page.screenshot({ path: join(shots, 'files-preview.png') });

	const letter = page.waitForRequest(
		(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
	);
	await composer.getByRole('button', { name: 'send', exact: true }).tap();
	const payload = (await letter).postDataJSON();
	equal(put.length, 1);
	equal(put[0].name, 'Screenshot 2026-12-02.png');
	equal(put[0].type, 'image/png');
	equal(Buffer.compare(put[0].bytes, shot), 0);
	equal(payload.body, 'the board on my phone');
	deepEqual(payload.files, ['tok-1']);
	await composer.locator('.attached-file').waitFor({ state: 'detached' });

	// His message in the chat carries the picture; it opens in a tab of its own.
	const sent = page.locator('[data-letter="letter:test:1"]').first();
	const thumb = sent.locator('.thumbs a img');
	await thumb.waitFor();
	equal(await thumb.evaluate((img) => img.decode().then(() => img.naturalWidth)), 120);
	equal(await sent.locator('.thumbs a').getAttribute('target'), '_blank');
	if (shots) {
		await sent.scrollIntoViewIfNeeded();
		await page.screenshot({ path: join(shots, 'files-sent.png') });
	}

	// A picture alone is a letter; a removed one is not sent.
	await composer.locator('input[type=file]').setInputFiles([
		{ name: 'a.png', mimeType: 'image/png', buffer: shot },
		{ name: 'b.png', mimeType: 'image/png', buffer: shot }
	]);
	await composer.getByRole('button', { name: 'Remove a.png', exact: true }).tap();
	const second = page.waitForRequest(
		(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
	);
	await composer.getByRole('button', { name: 'send', exact: true }).tap();
	const alone = (await second).postDataJSON();
	equal(alone.body, '');
	deepEqual(alone.files, ['tok-2']);
	deepEqual(
		put.map((p) => p.name),
		['Screenshot 2026-12-02.png', 'b.png']
	);
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('a pasted screenshot lands in the box with a name of its own', async (t) => {
	const B = await open({ viewport: { width: 1440, height: 900 } });
	t.after(() => B.close());
	const page = B.page;
	const say = page.locator('#compose #say');
	await say.waitFor();
	await say.focus();
	await page.evaluate(
		(bytes) => {
			const data = new DataTransfer();
			data.items.add(new File([new Uint8Array(bytes)], 'image.png', { type: 'image/png' }));
			document
				.querySelector('#compose #say')
				.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true }));
		},
		[...png(8, 8)]
	);
	const preview = page.locator('.attached-file img').first();
	await preview.waitFor();
	match(await preview.getAttribute('alt'), /^screenshot-\d{4}-\d\d-\d\d-\d\d-\d\d-\d\d\.png$/);
	equal(B.errors.length, 0, B.errors.join('\n'));
});
