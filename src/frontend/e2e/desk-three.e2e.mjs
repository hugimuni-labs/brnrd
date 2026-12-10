// The desktop board on the phone flow (board-lens, shape B). From 1200 px the phone's places (Yours, Work, Made) at 390,
// then the lens at 400 (the thread of whatever he picked, drawn as the phone's thread screen, or the main conversation's
// history the face opens), then the brnrd chat in the rest. From 800 to 1199 the places and one column: the chat, or the picked thread until Esc or its close
// brings the chat back. Whatever he picks on any place, its thread is what stands; a News line has none and leaves it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { at, fixture, reindex } from './fixture.mjs';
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
			// nothing picked (shape B): the places and the chat, with its face and its box, in all the rest
			const chat = await box(B, '#board > .desk-chat');
			assert.match(await page.locator('.desk-chat .chat-head').innerText(), /brnrd/);
			assert.ok(await page.locator('.desk-chat .chat-head .face').isVisible(), 'the face');
			assert.ok(await page.locator('.desk-chat #say').isVisible(), "the chat's box");
			const lens = page.getByRole('region', { name: 'Main conversation timeline' });
			assert.equal(await lens.count(), 0, 'no lens at rest');
			const first = await box(B, '#overview');
			assert.ok(Math.abs(first.width - 390) < 1, `the places are 390 wide: ${first.width}`);
			assert.ok(first.x + first.width <= chat.x + 1, 'the chat stands right of the places');
			assert.ok(chat.x + chat.width > 1270, `the chat takes the rest: ${chat.x + chat.width}`);
			// its messages and box keep a 760 px measure
			const say = await box(B, '.desk-chat #say');
			assert.ok(say.width <= 760, `the box keeps the measure: ${say.width}`);
			assert.ok(say.x > chat.x + 40, 'the box is centred in the chat');

			// the face opens the main conversation's lens between the places and the chat; the face again closes it
			await page.locator('.desk-chat .chat-head .face').click();
			await lens.waitFor();
			const opened = await box(B, '#board > .desk-lens');
			const narrowed = await box(B, '#board > .desk-chat');
			assert.ok(Math.abs(opened.width - 400) < 1, `the lens is 400 wide: ${opened.width}`);
			assert.ok(first.x + first.width <= opened.x + 1, 'right of the places');
			assert.ok(opened.x + opened.width <= narrowed.x + 1, 'left of the chat');
			await page.locator('.desk-chat .chat-head .face').click();
			assert.equal(await lens.count(), 0, 'the face closed it');
			// Esc closes it too
			await page.locator('.desk-chat .chat-head .face').click();
			await lens.waitFor();
			await page.locator('#overview').focus();
			await page.keyboard.press('Escape');
			assert.equal(await lens.count(), 0, 'Esc closed it');

			// a click on a Yours card (not its buttons) picks it, marks it, and its thread stands on the right
			const card = page.locator('#overview [data-yours-wish="w-bravo0000000"]');
			await card.locator('p').first().click();
			await page.locator(`${thread}[data-column="bravo"]`).waitFor();
			assert.match(await card.getAttribute('class'), /selected/, 'the card carries the mark');
			assert.equal(await page.locator('[aria-label="Main conversation timeline"]').count(), 0);
			const third = await box(B, '#board > .slot.opened');
			const after = await box(B, '#board > .desk-chat');
			assert.ok(Math.abs(third.width - 400) < 1, `the thread is the 400 px lens: ${third.width}`);
			assert.ok(
				first.x + first.width <= third.x + 1 && third.x + third.width <= after.x + 1,
				'the thread between the places and the chat'
			);
			assert.ok(await page.locator(`${thread} .timeline`).isVisible(), "the phone's timeline");
			// one write box, under the chat (board-lens): the thread draws none of its own
			assert.equal(
				await page.locator('#board > .slot.opened textarea').count(),
				0,
				'no thread box'
			);
			assert.ok(await page.locator('#board > .desk-chat #say').isVisible(), 'the one box');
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
			// Esc closes the thread: back to the places and the chat, no mark
			await page.keyboard.press('Escape');
			await page.locator('#board > .slot.opened').waitFor({ state: 'detached' });
			assert.equal(await lens.count(), 0, 'no lens comes back');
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
			// the one box moves under the thread that took the chat's place, the thread's dot lit
			assert.ok(await page.locator('#board > .slot.opened #say').isVisible(), 'the box');
			assert.equal(await page.locator('textarea[id^="say"]').count(), 1, 'one box');
			await page.locator('#board > .slot.opened #compose.about[data-about="bravo"]').waitFor();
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
	test(`${browserType.name()}: at 1280px one box with a thread open: no id twice, to brnrd, and the title's dot sends to the thread`, async () => {
		const B = await open({ browserType, viewport: TALL });
		try {
			await pickRow(B, 'charlie');
			const page = B.page;
			assert.equal(await page.locator('textarea[id^="say"]').count(), 1, 'one box on the screen');
			assert.equal(await page.locator('#board > .desk-chat #say').count(), 1, 'under the chat');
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

			// typed with charlie open, no dot: it goes to the conversation
			const say = page.locator('#say');
			await say.click();
			await page.keyboard.type('Asked in the conversation.');
			let before = sentCount(B);
			await page.keyboard.press('Control+Enter');
			let sent = await waitSent(B, before);
			assert.equal(sent.thread, undefined, 'the conversation has no thread');

			// the dot on charlie's title: the same box, still to brnrd, sends to charlie
			await pickRow(B, 'charlie');
			await page.locator('[data-about-thread="charlie"]').click();
			await page.locator('#compose.about[data-about="charlie"]').waitFor();
			assert.equal(await page.locator('#compose label').textContent(), 'to brnrd');
			await page.keyboard.type('Asked in charlie.');
			before = sentCount(B);
			await page.keyboard.press('Control+Enter');
			sent = await waitSent(B, before);
			assert.equal(sent.thread, 'charlie');
			assert.equal(sent.body, 'Asked in charlie.');
			// a send ends the dot
			await page.locator('#compose:not(.about)').waitFor();
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: at 1280px the writing page carries the box's text and its dot`, async () => {
		const B = await open({ browserType, viewport: TALL });
		try {
			await pickRow(B, 'charlie');
			const page = B.page;
			await page.locator('[data-about-thread="charlie"]').click();
			await page.keyboard.type('From the box.');
			await page.locator('#compose .say-expand').click();
			const text = page.locator('#say-page');
			await text.waitFor();
			assert.equal(await text.inputValue(), 'From the box.');
			assert.match(
				await page.locator('.write-page .wp-where').innerText(),
				/to brnrd · about charlie/
			);
			const before = sentCount(B);
			await page.locator('.write-page').getByRole('button', { name: 'send', exact: true }).click();
			const sent = await waitSent(B, before);
			assert.equal(sent.thread, 'charlie');
			assert.equal(sent.body, 'From the box.');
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

// The box at his Safari's width: the text area stays wide whatever buttons stand beside it (measured live at 1261,
// where one row left it 125 px), with a thread open beside the chat.
for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 1261px the box keeps its text area wide with a kept draft and a typed character`, async () => {
		const B = await open({
			browserType,
			viewport: { width: 1261, height: 871 }
		});
		try {
			const page = B.page;
			await pickRow(B, 'charlie');
			const say = page.locator('#say');
			const wide = async (what) => {
				const r = await say.boundingBox();
				assert.ok(r.width >= 300, `${what}: the text area is ${r.width} wide`);
				const sideways = await page.evaluate(
					() => document.documentElement.scrollWidth - document.documentElement.clientWidth
				);
				assert.ok(sideways <= 0, `${what}: the page scrolls sideways by ${sideways}`);
			};
			await say.click();
			await page.keyboard.type('kept in the conversation');
			await page.getByRole('button', { name: 'Stash this message' }).click();
			await page.keyboard.type('a');
			await wide('a kept draft and a character');
			// with the title's dot on, the stub and the x stand beside it and the text area stays wide
			await page.locator('[data-about-thread="charlie"]').click();
			await wide('with the dot');
			await page.locator('#board > .desk-chat .draft-shelf').waitFor();
			assert.match(await page.locator('#board > .desk-chat .draft-shelf').innerText(), /1 kept/);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

// The lens opens at the newest letter, as the chat does: his main conversation runs to thousands of letters, and a
// history opened at the oldest is one he cannot use.
test('at 1440 the lens the face opens stands at its newest letter', async () => {
	const parts = fixture();
	parts['conversation/0'] = Array.from({ length: 40 }, (_, i) => ({
		id: 'out-' + (100 + i),
		at: at(200 + i * 5),
		from: 's-inbox/x',
		body: 'Message ' + i + ': a line of the conversation, long enough to wrap once on a phone.',
		person: false,
		threads: ['inbox']
	}));
	const B = await open({ parts: reindex(parts), viewport: { width: 1440, height: 900 } });
	try {
		await B.page.locator('.desk-chat article[data-letter="out-139"]').waitFor();
		await B.page.locator('.desk-chat .chat-head .face').click();
		const lens = B.page.locator('#board > .desk-lens');
		const newest = lens.locator('[data-letter="out-139"]');
		await newest.waitFor();
		const scrolls = await lens.evaluate((el) => el.scrollHeight > el.clientHeight + 100);
		assert.ok(scrolls, 'the history is longer than the lens');
		const pane = await box(B, '#board > .desk-lens');
		await B.page.waitForFunction(() => {
			const el = document.querySelector('#board > .desk-lens');
			return el && el.scrollTop > 0;
		});
		const last = await newest.boundingBox();
		assert.ok(last, 'the newest letter has a box');
		assert.ok(
			last.y >= pane.y - 1 && last.y + last.height <= pane.y + pane.height + 1,
			`the newest letter is in view: ${last.y}..${last.y + last.height} in ${pane.y}..${pane.y + pane.height}`
		);
		const oldest = await lens.locator('[data-letter="out-100"]').boundingBox();
		assert.ok(!oldest || oldest.y + oldest.height < pane.y, 'the oldest is above the view');
		assert.equal(B.errors.length, 0, B.errors.join('\n'));
	} finally {
		await B.close();
	}
});
