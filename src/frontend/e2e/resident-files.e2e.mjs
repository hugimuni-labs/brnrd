import { test } from 'node:test';
import { equal, deepEqual, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { mkdir } from 'node:fs/promises';
import { deflateSync } from 'node:zlib';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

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

const picture = png(240, 140);
for (const width of [390, 1440]) {
	test(`resident files survive a chat reload at ${width}px`, async (t) => {
		if (process.env.BRNRD_CHAT_FILES_SHOTS)
			await mkdir(process.env.BRNRD_CHAT_FILES_SHOTS, { recursive: true });
		const parts = fixture();
		const sha = 'a'.repeat(64),
			doc = 'b'.repeat(64);
		parts['conversation/0'] = [
			{
				id: 's-inbox/files',
				at: at(250),
				from: 's-inbox',
				to: 'channel:cloud/loom:ada',
				threads: ['inbox'],
				body: 'The picture and report you asked for.',
				blobs: [
					{ sha, mime: 'image/png', size: picture.length, name: 'board.png' },
					{ sha: doc, mime: 'application/octet-stream', size: 12, name: 'report.txt' }
				]
			}
		];
		const B = await open({ parts: reindex(parts), viewport: { width, height: 900 } });
		t.after(() => B.close());
		await B.page.route('**/v1/loom/file/**', (route) =>
			route.fulfill({ body: picture, contentType: 'image/png' })
		);
		for (let reload = 0; reload < 2; reload++) {
			await B.page.reload();
			await B.page.locator('.boot-glitch').waitFor({ state: 'detached' });
			if (width < 800) await B.page.locator('#compose .face').click();
			else await B.show('inbox');
			const chat = B.page.getByRole('region', { name: 'brnrd', exact: true });
			const img = chat.getByRole('img', { name: 'board.png', exact: true });
			await img.waitFor();
			equal(await img.evaluate((el) => el.decode().then(() => el.naturalWidth)), 240);
			const link = chat.getByRole('link', { name: 'report.txt', exact: true });
			equal(await link.getAttribute('href'), `/v1/loom/file/${doc}?name=report.txt`);
			const box = await img.boundingBox();
			ok(box.x >= 0 && box.x + box.width <= width);
			if (process.env.BRNRD_CHAT_FILES_SHOTS && reload)
				await B.page.screenshot({
					path: join(process.env.BRNRD_CHAT_FILES_SHOTS, `resident-files-${width}.png`)
				});
		}
		deepEqual(B.errors, []);
	});
}
