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

// Two write boxes on one screen: the conversation's and the opened thread's. One live text, shown in its own thread's box.
const TALL = { width: 1280, height: 760 };
const sentCount = (B) => B.loom.sent.length;
const waitSent = async (B, before) => {
	for (let i = 0; i < 100 && sentCount(B) === before; i++) await B.page.waitForTimeout(50);
	assert.equal(sentCount(B), before + 1, 'one letter posted');
	return B.loom.sent.at(-1);
};
for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 1280px the conversation and the thread each have a box, one live text, and no id stands twice`, async () => {
		const B = await open({ browserType, viewport: TALL, opened: null });
		try {
			await B.page.locator('#overview [data-work-tree] [data-tag="charlie"]').click();
			await B.page.locator('#board > .slot.opened [data-column="charlie"]').waitFor();
			const page = B.page;
			assert.equal(await page.locator('#say').count(), 1, 'one bare box at this width');
			assert.equal(await page.locator('#board > .slot.conv #say').count(), 1);
			assert.equal(await page.locator('#board > .slot.opened #say-thread').count(), 1);
			const dup = await page.evaluate(() => {
				const seen = new Set(),
					twice = [];
				for (const el of document.querySelectorAll('[id]')) {
					if (seen.has(el.id)) twice.push(el.id);
					seen.add(el.id);
				}
				return twice;
			});
			assert.deepEqual(dup, [], 'no id occurs twice');

			// type in the conversation's box, then in the thread's: the first text is kept, the second is live
			const conv = page.locator('#say'),
				thr = page.locator('#say-thread');
			await conv.click();
			await page.keyboard.type('Asked in the conversation.');
			assert.equal(await conv.inputValue(), 'Asked in the conversation.');
			await thr.click();
			await page.keyboard.type('Asked in charlie.');
			assert.equal(await conv.inputValue(), '', 'the conversation box lets go of the text');
			assert.equal(await thr.inputValue(), 'Asked in charlie.');
			const kept = page.locator('#board > .slot.conv .draft-count');
			await kept.click();
			const shelf = page.locator('#board > .slot.conv .draft-shelf');
			assert.match(await shelf.innerText(), /1 kept/);
			assert.match(await shelf.innerText(), /Asked in the conversation\./);
			assert.equal(
				await page.locator('#board > .slot.opened .draft-shelf').count(),
				0,
				"the conversation's text is not in the thread's shelf"
			);

			// each send goes to its own thread
			let before = sentCount(B);
			await thr.click();
			await page.keyboard.press('Control+Enter');
			let sent = await waitSent(B, before);
			assert.equal(sent.thread, 'charlie');
			assert.equal(sent.body, 'Asked in charlie.');
			before = sentCount(B);
			// the shelf folded when the thread's box was pressed; the count opens it again
			await kept.click();
			await shelf.locator('.draft-pick', { hasText: 'Asked in the conversation' }).click();
			await page.waitForFunction(
				() => document.querySelector('#say')?.value === 'Asked in the conversation.'
			);
			await page.locator('#say').press('Control+Enter');
			sent = await waitSent(B, before);
			assert.equal(sent.thread, undefined, 'the conversation has no thread');
			assert.equal(sent.body, 'Asked in the conversation.');
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: at 1280px a page opened from the other box sends nothing and leaves the first box's text`, async () => {
		const B = await open({ browserType, viewport: TALL, opened: null });
		try {
			await B.page.locator('#overview [data-work-tree] [data-tag="charlie"]').click();
			await B.page.locator('#board > .slot.opened [data-column="charlie"]').waitFor();
			const page = B.page;
			await page.locator('#say').click();
			await page.keyboard.type('Waiting in the conversation.');
			await page.locator('#compose-thread .say-expand').click();
			const text = page.locator('#say-page-thread');
			await text.waitFor();
			assert.equal(await text.inputValue(), '', "the other box's page is empty");
			const send = page.locator('.write-page').getByRole('button', { name: 'send', exact: true });
			assert.equal(await send.isDisabled(), true, 'its send is off');
			await text.press('Control+Enter');
			await page.waitForTimeout(400);
			assert.equal(sentCount(B), 0, 'nothing posted');
			await page.keyboard.press('Escape');
			assert.equal(await page.locator('#say').inputValue(), 'Waiting in the conversation.');
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: at 1280px the writing page carries its own box's text and sends to its own thread`, async () => {
		const B = await open({ browserType, viewport: TALL, opened: null });
		try {
			await B.page.locator('#overview [data-work-tree] [data-tag="charlie"]').click();
			await B.page.locator('#board > .slot.opened [data-column="charlie"]').waitFor();
			const page = B.page;
			await page.locator('#say-thread').click();
			await page.keyboard.type('From the thread box.');
			await page.locator('#compose-thread .say-expand').click();
			const text = page.locator('#say-page-thread');
			await text.waitFor();
			assert.equal(await text.inputValue(), 'From the thread box.');
			assert.equal(await page.locator('#say-page').count(), 0, 'one page stands');
			const before = sentCount(B);
			await page.locator('.write-page').getByRole('button', { name: 'send', exact: true }).click();
			const sent = await waitSent(B, before);
			assert.equal(sent.thread, 'charlie');
			assert.equal(sent.body, 'From the thread box.');
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

test('chromium: at 390px the corner mark has a 44 by 44 hit area and keeps its own size', async () => {
	const B = await open({
		browserType: chromium,
		viewport: { width: 390, height: 800 },
		hasTouch: true
	});
	try {
		const mark = B.page.locator('#compose .say-expand');
		const r = await mark.boundingBox();
		assert.ok(
			r.width <= 31 && r.height <= 23,
			`the mark keeps its size: ${r.width} by ${r.height}`
		);
		const cx = r.x + r.width / 2,
			cy = r.y + r.height / 2;
		// the loading cover lifts first
		await B.page.waitForFunction(
			([x, y]) =>
				document.elementFromPoint(x, y) === document.querySelector('#compose .say-expand'),
			[cx, cy]
		);
		for (const [dx, dy] of [
			[-21, 0],
			[21, 0],
			[0, 30]
		]) {
			const hit = await B.page.evaluate(
				([x, y]) =>
					document.elementFromPoint(x, y) === document.querySelector('#compose .say-expand'),
				[cx + dx, cy + dy]
			);
			assert.equal(hit, true, `a press ${dx},${dy} from the mark's centre lands on it`);
		}
		const away = await B.page.evaluate(
			([x, y]) =>
				document.elementFromPoint(x, y) === document.querySelector('#compose .say-expand'),
			[cx, cy + 36]
		);
		assert.equal(away, false, '36 px below its centre is not the mark');
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

// The two forms at his Safari's width: the text area stays wide whatever buttons stand beside it (measured live at
// 1261, where one row left it 125 px).
for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 1261px both forms keep their text area wide with a kept draft and a typed character`, async () => {
		const B = await open({
			browserType,
			viewport: { width: 1261, height: 871 },
			opened: null
		});
		try {
			const page = B.page;
			await page.locator('#overview [data-work-tree] [data-tag="charlie"]').click();
			await page.locator('#board > .slot.opened [data-column="charlie"]').waitFor();
			const conv = page.locator('#say'),
				thr = page.locator('#say-thread');
			const wide = async (what) => {
				for (const [sel, name] of [
					['#say', 'the conversation'],
					['#say-thread', 'the thread']
				]) {
					const r = await page.locator(sel).boundingBox();
					assert.ok(r.width >= 300, `${what}: ${name}'s text area is ${r.width} wide`);
				}
				const a = await page.locator('#compose').boundingBox(),
					b = await page.locator('#compose-thread').boundingBox();
				assert.ok(
					Math.abs(a.y + a.height - (b.y + b.height)) < 1,
					`${what}: both forms end at one bottom edge (${a.y + a.height} and ${b.y + b.height})`
				);
				const sideways = await page.evaluate(
					() => document.documentElement.scrollWidth - document.documentElement.clientWidth
				);
				assert.ok(sideways <= 0, `${what}: the page scrolls sideways by ${sideways}`);
			};
			// one kept draft in the conversation
			await conv.click();
			await page.keyboard.type('kept in the conversation');
			await page.getByRole('button', { name: 'Stash this message' }).first().click();
			// a typed character in the thread's box: the conversation's box is empty, with its count beside it
			await thr.click();
			await page.keyboard.type('b');
			await wide('a character in the thread box');
			assert.ok((await conv.boundingBox()).height < 40, 'the empty conversation box is one line');
			assert.ok(await page.locator('#compose .draft-count').isVisible(), 'its draft count stands');
			// and in the conversation's box
			await conv.click();
			await page.keyboard.type('a');
			await wide('a character in the conversation box');
			// the kept draft still opens from its count (the thread's box holds the character kept above)
			await page.locator('#compose-thread .draft-count').click();
			await page.locator('#board > .slot.opened .draft-shelf').waitFor();
			assert.match(await page.locator('#board > .slot.opened .draft-shelf').innerText(), /1 kept/);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}
