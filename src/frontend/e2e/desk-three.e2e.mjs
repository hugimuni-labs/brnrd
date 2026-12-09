// The desktop board on the phone flow (desk-flow, layout A). From 1200 px three columns stand side by side: the phone's
// places (Yours, Work, Made) at 390, the brnrd chat at 400, and the thread of whatever he picked, drawn as the phone's
// thread screen. From 800 to 1199 the places and one column: the chat, or the picked thread until Esc or its close
// brings the chat back. Whatever he picks on any place, its thread is what stands; a News line has none and leaves it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';

const box = async (B, sel) => {
	const b = await B.page.locator(sel).first().boundingBox();
	assert.ok(b, `${sel} has a box`);
	return b;
};
// a Work row, as a person picks it: the Work place, then the row
const pickRow = async (B, id) => {
	await B.page.locator('#overview [data-phone-place="work"]').click();
	await B.page.locator(`#overview .work-row[data-thread="${id}"]`).click();
	await B.page.locator(`#board > .slot.opened [data-column="${id}"]`).waitFor();
};
const thread = '#board > .slot.opened .column.threadcol';
const shownThread = (B) =>
	B.page.evaluate(
		() => document.querySelector('#board > .slot.opened [data-column]')?.dataset.column ?? null
	);

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 1440px the places, the chat and the picked thread stand side by side`, async () => {
		const B = await open({ browserType, viewport: { width: 1440, height: 900 } });
		try {
			const page = B.page;
			// the places, as on a phone: Yours with its cards, Work, Made
			for (const place of ['yours', 'work', 'made'])
				assert.ok(await page.locator(`#overview [data-phone-place="${place}"]`).isVisible(), place);
			assert.ok(
				await page.locator('#overview [data-yours-wish]').first().isVisible(),
				'Yours cards'
			);
			// the old desktop is gone: no switch, no tree, no waits bar, no help line
			for (const sel of [
				'[data-focus-switch]',
				'[data-work-tree]',
				'#resident',
				'#waits',
				'#filters',
				'#tabs'
			])
				assert.equal(await page.locator(sel).count(), 0, `${sel} is cut`);
			assert.doesNotMatch(await page.locator('footer').innerText(), /what waits in the middle/);
			assert.ok(await page.locator('footer [data-page-version]').isVisible(), 'the version stays');
			// the chat, with its face and its box, and the main conversation timeline where the thread will stand
			const chat = await box(B, '#board > .desk-chat');
			assert.match(await page.locator('.desk-chat .chat-head').innerText(), /brnrd/);
			assert.ok(await page.locator('.desk-chat .chat-head .face').isVisible(), 'the face');
			assert.ok(await page.locator('.desk-chat #say').isVisible(), "the chat's box");
			assert.ok(await page.getByRole('region', { name: 'Main conversation timeline' }).isVisible());
			const first = await box(B, '#overview');
			assert.ok(Math.abs(first.width - 390) < 1, `the places are 390 wide: ${first.width}`);
			assert.ok(Math.abs(chat.width - 400) < 1, `the chat is 400 wide: ${chat.width}`);
			assert.ok(first.x + first.width <= chat.x + 1, 'the chat stands right of the places');

			// a click on a Yours card (not its buttons) picks it, marks it, and its thread stands on the right
			const card = page.locator('#overview [data-yours-wish="w-bravo0000000"]');
			await card.locator('p').first().click();
			await page.locator(`${thread}[data-column="bravo"]`).waitFor();
			assert.match(await card.getAttribute('class'), /selected/, 'the card carries the mark');
			assert.equal(await page.locator('[aria-label="Main conversation timeline"]').count(), 0);
			const third = await box(B, '#board > .slot.opened');
			assert.ok(chat.x + chat.width <= third.x + 1 && third.width > 500, 'the thread at the right');
			assert.ok(await page.locator(`${thread} .timeline`).isVisible(), "the phone's timeline");
			assert.ok(
				await page.locator('#board > .slot.opened #say-thread').isVisible(),
				"the thread's box"
			);
			assert.ok(await page.locator('.desk-chat').isVisible(), 'the chat stays');
			assert.equal(await page.locator('[data-sheet]').count(), 0, 'no phone sheet');
			assert.equal(await page.evaluate(() => window.__board.selected), 'call:w-bravo0000000:');

			// a News line has no thread: it is marked, and the thread stays
			const news = page.locator('#overview .news-line').first();
			await news.click();
			assert.match(await news.getAttribute('class'), /selected/);
			assert.equal(await shownThread(B), 'bravo', 'the thread column is as it was');
			assert.doesNotMatch(await card.getAttribute('class'), /selected/, 'one mark at a time');

			// the ask's thread name picks that card
			await page.locator('#overview [data-yours-wish="w-charlie0000000"] .thread-name').click();
			await page.locator(`${thread}[data-column="charlie"]`).waitFor();
			assert.match(
				await page.locator('#overview [data-yours-wish="w-charlie0000000"]').getAttribute('class'),
				/selected/
			);

			// a Work row puts its thread there, and stays marked
			await pickRow(B, 'alpha');
			assert.equal(await shownThread(B), 'alpha');
			assert.match(
				await page.locator('#overview .work-row[data-thread="alpha"]').getAttribute('class'),
				/selected/
			);
			// Esc closes the thread: the main conversation timeline returns, no mark
			await page.keyboard.press('Escape');
			await page.locator('[aria-label="Main conversation timeline"]').waitFor();
			assert.equal(await page.evaluate(() => window.__board.selected), null);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: at 1024px one column beside the places: the chat, or the picked thread until Esc`, async () => {
		const B = await open({ browserType, viewport: { width: 1024, height: 768 } });
		try {
			const page = B.page;
			const first = await box(B, '#overview');
			assert.ok(first.width >= 340 && first.width <= 390, `the places: ${first.width}`);
			const chat = await box(B, '#board > .desk-chat');
			assert.ok(
				chat.x >= first.x + first.width - 1 && chat.x + chat.width > 1000,
				'the chat fills the rest'
			);
			assert.equal(
				await page.locator('[aria-label="Main conversation timeline"]').count(),
				0,
				'no third column at this width'
			);
			assert.ok(await page.locator('.desk-chat #say').isVisible(), "the chat's box, in its column");

			// a card: its thread takes the chat's place
			await page.locator('#overview [data-yours-wish="w-bravo0000000"] p').first().click();
			await page.locator(`${thread}[data-column="bravo"]`).waitFor();
			assert.equal(await page.locator('.desk-chat').count(), 0, 'the chat gave way');
			const col = await box(B, '#board > .slot.opened');
			assert.ok(col.x >= first.x + first.width - 1 && col.x + col.width > 1000, 'one column');
			assert.ok(await page.locator('#board > .slot.opened #say-thread').isVisible(), 'its box');
			assert.equal(await page.locator('[data-sheet]').count(), 0, 'no phone sheet');

			// Esc brings the chat back and clears the mark
			await page.keyboard.press('Escape');
			await page.locator('.desk-chat').waitFor();
			assert.equal(await page.locator('#board > .slot.opened').count(), 0);
			assert.equal(
				await page.locator('#overview [data-yours-wish].selected').count(),
				0,
				'no mark left'
			);

			// a Work row; then a News line leaves that thread standing; the close control brings the chat back
			await pickRow(B, 'charlie');
			await page.locator('#overview [data-phone-place="yours"]').click();
			await page.locator('#overview .news-line').first().click();
			assert.equal(await shownThread(B), 'charlie', 'a News line leaves the thread');
			await page.locator(`${thread} h2 .shut`).click();
			await page.locator('.desk-chat').waitFor();
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

// The phone does not move: an ask card's thread name opens the thread as a sheet, a tap on the card itself opens nothing.
test('chromium: at 390px an ask card opens its thread as a sheet, as before', async () => {
	const B = await open({
		browserType: chromium,
		viewport: { width: 390, height: 844 },
		hasTouch: true
	});
	try {
		const page = B.page;
		assert.equal(await page.locator('.desk-chat').count(), 0, 'no chat column on a phone');
		const card = page.locator('#overview [data-yours-wish="w-charlie0000000"]');
		await card.locator('p').first().click();
		await page.waitForTimeout(300);
		assert.equal(await page.locator('[data-sheet]').count(), 0, 'a tap on the card opens nothing');
		assert.doesNotMatch(await card.getAttribute('class'), /selected/, 'and marks nothing');
		await card.locator('.thread-name').click();
		await page.locator('[data-sheet="charlie"] [data-column="charlie"]').waitFor();
		assert.ok(await page.locator('[data-sheet="charlie"] .timeline').isVisible(), 'its timeline');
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
		const B = await open({ browserType, viewport: TALL });
		try {
			await pickRow(B, 'charlie');
			const page = B.page;
			assert.equal(await page.locator('#say').count(), 1, 'one bare box at this width');
			assert.equal(await page.locator('#board > .desk-chat #say').count(), 1);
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
			const kept = page.locator('#board > .desk-chat .draft-count');
			await kept.click();
			const shelf = page.locator('#board > .desk-chat .draft-shelf');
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
		const B = await open({ browserType, viewport: TALL });
		try {
			await pickRow(B, 'charlie');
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
		const B = await open({ browserType, viewport: TALL });
		try {
			await pickRow(B, 'charlie');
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
			viewport: { width: 1261, height: 871 }
		});
		try {
			const page = B.page;
			await pickRow(B, 'charlie');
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
