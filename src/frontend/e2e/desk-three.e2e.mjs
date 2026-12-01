// Slice 5 of the first screen: from 1200 px three columns stand side by side, the first the phone screen whole at 390,
// the second the conversation, always open, the third the one opened thread drawn as the phone's sheet is drawn. The
// switch turns the first column only. Below 1200 the desktop is what it was.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const WIDE = { width: 1280, height: 420 };
// the conversation and charlie each with forty more letters, so that both panes have somewhere to scroll to
function manyLetters() {
	const parts = fixture();
	for (const id of ['inbox', 'charlie']) {
		const part = parts['thread/' + id];
		const seed = part.letters[0];
		for (let i = 0; i < 40; i++)
			part.letters.push({
				...seed,
				id: `s-test-many/${id}${i}`,
				at: at(50 + i),
				body: `a later letter, number ${i + 1}, so that the pane has to scroll`,
				shown: undefined,
				wishes: undefined
			});
		part.count = part.letters.length;
	}
	return reindex(parts);
}
const box = async (B, sel) => {
	const b = await B.page.locator(sel).first().boundingBox();
	assert.ok(b, `${sel} has a box`);
	return b;
};
const sameBox = (a, b, what) => {
	for (const k of ['x', 'y', 'width', 'height'])
		assert.ok(Math.abs(a[k] - b[k]) < 1, `${what}: ${k} ${a[k]} -> ${b[k]}`);
};
// scrollTop is set by script because a wheel's distance is the browser's choice; the click that follows is real
const scroll = (B, sel, top) =>
	B.page
		.locator(sel)
		.first()
		.evaluate((el, top) => (el.scrollTop = top), top);
const scrolled = (B, sel) =>
	B.page
		.locator(sel)
		.first()
		.evaluate((el) => el.scrollTop);

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 1280px three columns stand side by side, the first 390 wide, and the switch turns the first only`, async () => {
		const B = await open({ browserType, parts: manyLetters(), viewport: WIDE, opened: null });
		try {
			await B.page.locator('#overview [data-focus-switch]').waitFor();
			// open a thread by its tag in the first column, as a person does
			await B.page.locator('#overview [data-work-tree] [data-tag="charlie"]').click();
			const third = B.page.locator('#board > .slot.opened [data-column="charlie"]');
			await third.waitFor();
			const first = await box(B, '#overview');
			const second = await box(B, '#board > .slot.conv [data-column="inbox"]');
			const thirdBox = await box(B, '#board > .slot.opened [data-column="charlie"]');
			assert.ok(Math.abs(first.width - 390) < 1, `the first column is 390 wide: ${first.width}`);
			assert.ok(
				first.x + first.width <= second.x + 1,
				'the conversation stands right of the first'
			);
			assert.ok(second.x + second.width <= thirdBox.x + 1, 'the thread stands right of it');
			assert.ok(thirdBox.width > 300 && second.width > 300, 'both are wide enough to read');
			assert.equal(
				await B.page.locator('[data-sheet]').count(),
				0,
				'a tap on a tag opens no sheet here'
			);
			// both panes have somewhere to scroll to, and sit away from the top
			const conv = '[data-column="inbox"] .messages',
				thr = '[data-column="charlie"] .messages';
			await scroll(B, conv, 30);
			await scroll(B, thr, 20);
			const before = {
				conv: await box(B, '#board > .slot.conv'),
				thr: await box(B, '#board > .slot.opened'),
				convTop: await scrolled(B, conv),
				thrTop: await scrolled(B, thr),
				first: await box(B, '#overview')
			};
			assert.ok(before.convTop > 0 && before.thrTop > 0, 'the two panes are scrolled');
			const lists = [];
			for (const place of ['asks', 'judge', 'work']) {
				await B.page.locator(`#overview [data-place="${place}"]`).click();
				await B.page.waitForFunction(
					(p) => document.querySelector(`#overview [data-place="${p}"]`)?.ariaPressed === 'true',
					place
				);
				lists.push(await B.page.locator('#overview').innerHTML());
				sameBox(before.first, await box(B, '#overview'), place + ': the first column');
				sameBox(before.conv, await box(B, '#board > .slot.conv'), place + ': the conversation');
				sameBox(before.thr, await box(B, '#board > .slot.opened'), place + ': the thread');
				assert.equal(await scrolled(B, conv), before.convTop, place + ': the conversation scroll');
				assert.equal(await scrolled(B, thr), before.thrTop, place + ': the thread scroll');
			}
			assert.notEqual(lists[0], lists[1], 'pressing asks changed what the first column shows');
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

// the width the layout starts at, and the one just under it, where the desktop is what it was
test('chromium: at 1200px three columns stand, at 1199px the one-column desktop does', async () => {
	const B = await open({
		browserType: chromium,
		viewport: { width: 1200, height: 700 },
		opened: null
	});
	try {
		await B.page.locator('#overview [data-work-tree] [data-tag="charlie"]').click();
		await B.page.locator('#board > .slot.opened [data-column="charlie"]').waitFor();
		const first = await box(B, '#overview');
		const second = await box(B, '#board > .slot.conv [data-column="inbox"]');
		const third = await box(B, '#board > .slot.opened [data-column="charlie"]');
		assert.ok(Math.abs(first.width - 390) < 1, `1200: the first is 390 wide: ${first.width}`);
		assert.ok(first.x + first.width <= second.x + 1 && second.x + second.width <= third.x + 1);
		assert.ok(third.width >= 400, `1200: the thread column is 400 or more wide: ${third.width}`);
		await B.page.setViewportSize({ width: 1199, height: 700 });
		await B.page.waitForFunction(() => !window.__board.wide);
		const old = await box(B, '#overview');
		assert.ok(Math.abs(old.width - 300) < 1, `1199: the first is today's 300: ${old.width}`);
		assert.equal(
			await B.page.locator('[data-column="inbox"]').isVisible(),
			false,
			'1199: the conversation is not a second column beside the opened thread'
		);
		assert.ok(
			await B.page.locator('[data-column="charlie"]').isVisible(),
			'1199: the thread shows'
		);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
