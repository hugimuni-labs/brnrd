// Slice 6 of the first screen: the box grows with the text to six lines then scrolls inside itself, and the corner
// mark opens a writing page that never loses the text (figures G1 to G3). Real input: tap and keyboard.type.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';

const phone = { width: 390, height: 844 };
const desk = { width: 1280, height: 800 };
const SEVEN = Array.from({ length: 7 }, (_, i) => 'line ' + (i + 1)).join('\n');

// the box's geometry in lines, the line height read from the page itself
const lines = (el) =>
	el.evaluate((t) => {
		const css = getComputedStyle(t);
		const line = parseFloat(css.lineHeight);
		const pad = parseFloat(css.paddingTop) + parseFloat(css.paddingBottom);
		return {
			rows: (t.clientHeight - pad) / line,
			scrollHeight: t.scrollHeight,
			clientHeight: t.clientHeight
		};
	});
const closeTo = (a, b, message) => assert.ok(Math.abs(a - b) < 0.6, `${message}: ${a} vs ${b}`);
const active = (page) => page.evaluate(() => document.activeElement?.id);
const caret = (el) => el.evaluate((t) => [t.selectionStart, t.selectionEnd]);
const sentCount = (B) => B.loom.sent.length;
const waitSent = async (B, before) => {
	for (let i = 0; i < 100 && sentCount(B) === before; i++) await B.page.waitForTimeout(50);
	assert.equal(sentCount(B), before + 1, 'one letter posted');
	return B.loom.sent.at(-1);
};

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: the box is one line, grows to six, then scrolls inside itself`, async () => {
		const B = await open({ browserType, viewport: phone, hasTouch: true });
		try {
			const box = B.page.locator('#say');
			closeTo((await lines(box)).rows, 1, 'empty box');
			await box.tap();
			await B.page.keyboard.type('one line');
			closeTo((await lines(box)).rows, 1, 'one line typed');
			await box.fill(SEVEN);
			const seven = await lines(box);
			closeTo(seven.rows, 6, 'seven lines typed');
			assert.ok(seven.scrollHeight > seven.clientHeight, 'the text scrolls inside the box');
			await box.fill('two\nlines');
			closeTo((await lines(box)).rows, 2, 'two lines');
			await box.fill('');
			closeTo((await lines(box)).rows, 1, 'cleared');
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: the writing page fits a short screen, back and send inside it`, async () => {
		for (const height of [844, 500]) {
			const B = await open({ browserType, viewport: { width: 390, height }, hasTouch: true });
			try {
				await B.page.getByRole('button', { name: 'Open the writing page' }).tap();
				const dialog = B.page.locator('dialog.write-page');
				await dialog.waitFor();
				for (const name of [/back/, 'send']) {
					const r = await dialog.getByRole('button', { name }).boundingBox();
					assert.ok(
						r.y >= 0 && r.y + r.height <= height && r.x >= 0 && r.x + r.width <= 390,
						`${name} is on screen at 390 by ${height}`
					);
				}
				const text = await dialog.locator('#say-page').boundingBox();
				assert.ok(text.y + text.height <= height, 'the text area ends on screen');
			} finally {
				await B.close();
			}
		}
	});

	for (const surface of ['page', 'sheet']) {
		test(`${browserType.name()}: ${surface}: the writing page at 390px keeps the text and sends to the box's thread`, async () => {
			const B = await open({ browserType, viewport: phone, hasTouch: true });
			try {
				const { page } = B;
				if (surface === 'sheet') {
					await page.locator('[data-phone-place="work"]').tap();
					await page.locator('#overview [data-work-rows] [data-tag="charlie"]').tap();
					await page.locator('[data-sheet="charlie"] #say').waitFor();
				}
				const box = page.locator('#say');
				const dialog = page.locator('dialog.write-page');
				const mark = page.getByRole('button', { name: 'Open the writing page' });
				const into = surface === 'sheet' ? 'charlie' : undefined;
				if (into) await page.getByRole('button', { name: 'Write to this thread' }).tap();

				await mark.tap();
				await dialog.waitFor();
				const full = await dialog.boundingBox();
				assert.deepEqual([full.x, full.y, full.width], [0, 0, phone.width], 'the whole screen');
				const text = dialog.locator('#say-page');
				await text.tap();
				await page.keyboard.type('Say it plainly, then the price.');
				await dialog.getByRole('button', { name: /back/ }).tap();
				await dialog.waitFor({ state: 'detached' });
				assert.equal(await box.inputValue(), 'Say it plainly, then the price.');
				assert.equal(await active(page), 'say', 'back returns focus to the box');

				// the other way: typed in the box, the page shows it, the caret at its end
				await box.tap();
				await page.keyboard.type(' More.');
				await mark.tap();
				await dialog.waitFor();
				assert.equal(await active(page), 'say-page', 'the page takes the focus');
				assert.deepEqual(await caret(text), [37, 37], 'caret at the end of the text');
				await dialog.getByRole('button', { name: /back/ }).tap();
				await dialog.waitFor({ state: 'detached' });
				await box.fill('Say it plainly, then the price.');

				// again: send from the page goes where the box would have sent
				await mark.tap();
				await dialog.waitFor();
				assert.equal(await text.inputValue(), 'Say it plainly, then the price.');
				const before = sentCount(B);
				await dialog.getByRole('button', { name: 'send', exact: true }).tap();
				const sent = await waitSent(B, before);
				assert.equal(sent.thread, into, 'the explicit composer target');
				assert.equal(sent.body.includes('Say it plainly'), true);
				await dialog.waitFor({ state: 'detached' });
				await page.waitForFunction(() => document.querySelector('#say')?.value === '');

				// keep from the page: one draft with that text, the box empty
				const drafts = B.loom.drafts.length;
				await mark.tap();
				await dialog.waitFor();
				await text.tap();
				await page.keyboard.type('Kept for later');
				await dialog.getByRole('button', { name: 'keep', exact: true }).tap();
				await dialog.waitFor({ state: 'detached' });
				assert.equal(await box.inputValue(), '');
				await page.getByRole('region', { name: 'Unsent drafts' }).waitFor();
				const kept = page.getByRole('button', { name: 'Drop draft Kept for later' });
				assert.equal(await kept.count(), 1, 'one kept draft with that text');
				assert.ok(B.loom.drafts.length > drafts, 'the draft reached the loom');
				assert.deepEqual(B.errors, []);
			} finally {
				await B.close();
			}
		});
	}
}

test('chromium: at 1280px esc and a click outside close the page, and the text stays in the one box', async () => {
	const B = await open({ viewport: desk, opened: 'bravo' });
	try {
		const { page } = B;
		const box = page.locator('#say');
		const dialog = page.locator('dialog.write-page');
		const mark = page.locator('#compose').getByRole('button', { name: 'Open the writing page' });
		const label = await page.locator('#compose label').textContent();
		await box.click();
		await page.keyboard.type('Typed in the box');
		for (const how of ['esc', 'outside', 'back']) {
			await mark.click();
			await dialog.waitFor();
			const d = await dialog.boundingBox();
			assert.ok(d.width > desk.width * 0.7 && d.width < desk.width, 'almost full over the columns');
			const text = dialog.locator('#say-page');
			assert.equal(await text.inputValue(), 'Typed in the box');
			if (how === 'esc') await page.keyboard.press('Escape');
			else if (how === 'outside') await page.mouse.click(4, 4);
			else await dialog.getByRole('button', { name: /back/ }).click();
			await dialog.waitFor({ state: 'detached' });
			assert.equal(await box.inputValue(), 'Typed in the box');
			assert.equal(await page.locator('#compose label').textContent(), label);
		}
		// typed on the page, back, and the same box holds it
		await mark.click();
		await dialog.waitFor();
		await dialog.locator('#say-page').click();
		await page.keyboard.type(' and more');
		await page.keyboard.press('Escape');
		await dialog.waitFor({ state: 'detached' });
		assert.equal(await box.inputValue(), 'Typed in the box and more');
		// the dot on bravo's title sends it there (board-lens: the box itself never switches)
		await page.locator('[data-about-thread="bravo"]').click();
		const before = sentCount(B);
		await page.locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
		assert.equal((await waitSent(B, before)).thread, 'bravo');
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
