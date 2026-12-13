import { test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';

// His phone, 2026-12-02 14:33Z: with the face, +, stash and send beside it, a growing box got 45% of 390 px and wrapped
// at 14 characters. The box now always takes its row; the controls stay in one row beneath it.
test('at 390 px a box of three lines spans the width and its buttons sit in one row under it', async (t) => {
	const B = await open({ viewport: { width: 390, height: 844 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	const shots = process.env.BRNRD_FILES_SHOTS;
	const say = page.locator('#compose #say');
	const box = async (selector) => page.locator(selector).first().boundingBox();
	await say.waitFor();
	// the boot curtain (+layout.svelte) covers the page for about 1.2 s after mount
	await page.locator('.boot-glitch').waitFor({ state: 'detached' });

	// One line keeps the same editor/control rows as a longer message.
	await say.fill('one line');
	const single = await box('#compose #say');
	const sendOne = await box('#compose .send');
	ok(sendOne.y >= single.y + single.height - 1, 'send below the box');
	ok(single.width >= 390 * 0.8, 'even one line has a readable measure');

	await say.fill('Huh, so the desktop version\nis now completely outdated,\nand rightfully so');
	await page.waitForFunction(() => document.querySelector('#compose')?.classList.contains('multi'));
	const text = await box('#compose #say');
	ok(text.width >= 390 * 0.8, `the box is ${text.width} px wide`);
	const row = await Promise.all(
		['#compose .face', '#compose .attach', '#compose .keep-draft', '#compose .send'].map(box)
	);
	for (const b of row) {
		ok(b.y >= text.y + text.height - 1, 'each button sits under the box');
		ok(Math.abs(b.y + b.height / 2 - (row[0].y + row[0].height / 2)) < 8, 'one row');
		ok(b.height >= 32, 'the tap size stays');
	}
	ok(row[0].x < row[1].x && row[1].x < row[2].x && row[2].x < row[3].x, 'same order');
	ok(row[3].x + row[3].width <= 390, 'send stays on the screen');
	equal(row[3].x, sendOne.x, 'growing text keeps send in the same horizontal position');
	// the corner mark stays on the box
	const mark = await box('#compose .say-expand');
	ok(mark.x >= text.x && mark.x + mark.width <= text.x + text.width + 1);
	ok(Math.abs(mark.y + mark.height / 2 - text.y) < 16);
	if (shots) await page.screenshot({ path: join(shots, 'compose-lines.png') });

	// Emptying the box keeps the two-row layout and the same send position.
	await say.fill('');
	await page.waitForFunction(
		() => !document.querySelector('#compose')?.classList.contains('multi')
	);
	const empty = await box('#compose #say');
	const sendEmpty = await box('#compose .send');
	ok(sendEmpty.y >= empty.y + empty.height - 1, 'empty editor keeps controls below');
	equal(sendEmpty.x, sendOne.x, 'emptying text keeps send in place');
	equal(B.errors.length, 0, B.errors.join('\n'));
});
