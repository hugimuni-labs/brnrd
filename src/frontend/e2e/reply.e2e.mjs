// A reply to one of my messages (self threads/reply-gesture): at 390 px a finger swiped left on my message starts it,
// and a long press stays the phone's own, to select and copy. The reply is a dot in the message's gutter, never a row
// above the box (board-lens), with an x on the box's edge to drop it, and the letter names the message it answers by
// `re`, the field a chat's reply carries. The newest press takes the dot: an ask's answer after a reply takes it. A desktop pointer gets a control on
// hover or focus, and a mouse held on the text selects it as before.
import { after, before, test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const MINE = 'out-1';
const WORDS = 'The chat is up: tap my face to open it, then tell me what it misses.';
function talk() {
	const parts = fixture();
	const message = (id, when, body, person = false) => ({
		id,
		at: at(when),
		from: person ? 'person:ada' : 's-inbox/x',
		body,
		person,
		threads: ['inbox']
	});
	parts['conversation/0'] = [
		message('in-1', 200, 'Can I see the chat tonight?', true),
		message(MINE, 210, WORDS)
	];
	return reindex(parts);
}

const shot = async (B, name) => {
	if (process.env.BRNRD_REPLY_SHOTS)
		await B.page.screenshot({ path: join(process.env.BRNRD_REPLY_SHOTS, name + '.png') });
};
const chat = (B) => B.page.getByRole('region', { name: 'brnrd', exact: true });
const mine = (B) => chat(B).locator(`article[data-letter="${MINE}"]`);
// the box's dot, wherever it stands; none on the screen when no reply is started
const quote = (B) => B.page.locator('[data-about-dot]');
const posted = (B) =>
	B.page.waitForRequest(
		(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
	);
// A finger held still on the message, as a phone sends it: touch points, not a mouse.
const hold = async (B, locator, ms = 700) => {
	const box = await locator.boundingBox();
	const cdp = await B.page.context().newCDPSession(B.page);
	const point = { x: box.x + 24, y: box.y + box.height / 2 };
	await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] });
	await B.page.waitForTimeout(ms);
	await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
	await cdp.detach();
};
// A finger swiped left across the message, in steps, as a phone sends it.
const swipe = async (B, locator) => {
	const box = await locator.boundingBox();
	const cdp = await B.page.context().newCDPSession(B.page);
	const y = box.y + box.height / 2,
		x = box.x + box.width - 24;
	await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
	for (let i = 1; i <= 6; i++)
		await cdp.send('Input.dispatchTouchEvent', {
			type: 'touchMove',
			touchPoints: [{ x: x - i * 20, y }]
		});
	await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
	await cdp.detach();
};
// The words of a message selected, as a phone's long press leaves them; the phone's menu is not refused.
const selectIn = (locator) =>
	locator.locator('.body').evaluate((el) => {
		getSelection().selectAllChildren(el);
		return String(getSelection()).length;
	});
const menuRefused = (locator) =>
	locator.evaluate(
		(el) => !el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))
	);
const openChat = async (B) => {
	await B.page.locator('#compose .face').click();
	await chat(B).waitFor();
	await mine(B).waitFor();
};
const back = async (B) => {
	await chat(B).getByRole('button', { name: 'Back', exact: true }).click();
	await chat(B).waitFor({ state: 'detached' });
};

let B;
before(async () => {
	B = await open({ parts: talk(), viewport: { width: 390, height: 844 }, hasTouch: true });
	await B.page.getByRole('navigation', { name: 'Board places' }).waitFor();
});
after(() => B?.close());

test('a long press on my message or on his keeps the text to copy and starts no reply', async () => {
	await openChat(B);
	const his = chat(B).locator('article[data-letter="in-1"]');
	for (const message of [mine(B), his]) {
		ok((await selectIn(message)) > 3, 'text selected');
		await hold(B, message);
		ok(
			String(await B.page.evaluate(() => String(getSelection()))).length > 3,
			'the selection stays'
		);
		equal(await menuRefused(message), false, "the phone's own menu is not refused");
		equal(await quote(B).count(), 0, 'a hold starts no reply');
	}
	// a swipe on his own message starts none either
	await swipe(B, his);
	equal(await quote(B).count(), 0);
	await back(B);
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('a swipe left on my message quotes it above the box, and the send names it by re', async () => {
	await openChat(B);
	await swipe(B, mine(B));
	const dot = mine(B).locator('[data-about-dot]');
	await dot.waitFor();
	ok((await B.page.locator('#about-what').textContent()).includes('The chat is up'));
	const [mark, said] = [await dot.boundingBox(), await mine(B).locator('.say').boundingBox()];
	ok(mark.width <= 12 && mark.height <= 12, `a dot: ${mark.width}x${mark.height}`);
	ok(mark.x + mark.width <= said.x + 1, 'in the gutter, left of the words');
	equal(await B.page.locator('.reply-context').count(), 0, 'no row above the box');
	await B.page.locator('#compose.about .about-x').waitFor();
	equal(await B.page.evaluate(() => document.activeElement?.id), 'say', 'the box takes the focus');
	await shot(B, 'reply-quote');

	await B.page.locator('#say').fill('It misses a reply.');
	const post = posted(B);
	await chat(B).locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
	const payload = (await post).postDataJSON();
	equal(payload.body, 'It misses a reply.');
	equal(payload.re, MINE);
	equal(payload.wish, undefined);
	await B.page.locator('#compose:not(.about)').waitFor();
	equal(await quote(B).count(), 0);
	// under his sent message, the same thin line
	const sent = chat(B).locator('article.his').filter({ hasText: 'It misses a reply.' });
	await sent.locator('.quote-line').waitFor();
	ok((await sent.locator('.quote-line').innerText()).startsWith('The chat is up'));
	await shot(B, 'reply-sent');
	await back(B);
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('x on the box drops the dot, and the next send names no letter', async () => {
	await openChat(B);
	await swipe(B, mine(B));
	await quote(B).first().waitFor();
	await B.page.getByRole('button', { name: 'Drop what this is about' }).click();
	await quote(B).first().waitFor({ state: 'detached' });
	await B.page.locator('#say').fill('A plain word.');
	const post = posted(B);
	await chat(B).locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
	const payload = (await post).postDataJSON();
	equal(payload.body, 'A plain word.');
	equal(payload.re, undefined);
	await back(B);
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test("an ask's answer after a reply takes the dot and the send", async () => {
	await openChat(B);
	await swipe(B, mine(B));
	await quote(B).first().waitFor();
	await back(B);
	const page = B.page;
	await page.locator('[data-phone-goal="growth"]').tap();
	await page.getByRole('button', { name: 'Close inspector' }).tap();
	await page.getByRole('button', { name: 'Clear goal · growth' }).tap();
	const ask = page.locator('.phone-feed article.ask').filter({ hasText: 'which parser grammar?' });
	await ask.getByRole('button', { name: 'other', exact: true }).tap();
	await ask.locator('[data-about-dot]').waitFor();
	equal(await quote(B).count(), 1, 'one dot: the answer took it from the reply');
	await page.locator('#say').fill('The previous grammar.');
	const post = posted(B);
	await page
		.locator('#compose')
		.getByRole('button', { name: /^send(?: to .+)?$/ })
		.tap();
	const payload = (await post).postDataJSON();
	equal(payload.wish, 'w-charlie0000000');
	equal(payload.verdict, 'agree');
	equal(payload.re, undefined);
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('on a desktop pointer the reply control shows on hover and from the keyboard, and a held mouse selects text', async (t) => {
	const D = await open({ parts: talk(), viewport: { width: 1280, height: 900 } });
	t.after(() => D.close());
	// a desktop's chat is the phone's, standing beside the places (desk-flow)
	const letter = D.page.locator(`.desk-chat article[data-letter="${MINE}"]`);
	await letter.waitFor();
	const id = await letter.getAttribute('data-letter');
	const words = (await letter.locator('.body').innerText()).slice(0, 12);
	const control = letter.getByRole('button', { name: 'Reply to this message' });
	equal(await control.evaluate((c) => getComputedStyle(c).opacity), '0');
	await letter.hover();
	await D.page.waitForFunction(
		(id) =>
			getComputedStyle(document.querySelector(`article[data-letter="${id}"] .reply-to`)).opacity ===
			'1',
		id
	);
	// a mouse held still on the text, then dragged, selects it and starts no reply
	// along the first line: the message wraps in the desk chat, and a drag along the gap between two lines starts and
	// ends at the same character
	const box = await letter.locator('.body').boundingBox();
	const line = box.y + 10;
	await D.page.mouse.move(box.x + 4, line);
	await D.page.mouse.down();
	await D.page.waitForTimeout(700);
	await D.page.mouse.move(box.x + box.width - 4, line, { steps: 8 });
	await D.page.mouse.up();
	ok((await D.page.evaluate(() => String(getSelection()))).length > 3, 'text is selected');
	equal(await D.page.locator('[data-about-dot]').count(), 0);

	await control.focus();
	await D.page.keyboard.press('Enter');
	await letter.locator('[data-about-dot]').waitFor();
	ok((await D.page.locator('#about-what').textContent()).includes(words));
	// Esc drops it
	await D.page.keyboard.press('Escape');
	await D.page.locator('#compose:not(.about)').waitFor();
	equal(D.errors.length, 0, D.errors.join('\n'));
});

// The dot's rail runs to the end of the chat's list and no further: a rail taller than the pane must not grow the
// pane's scroll (board-lens PR 1; the inbox's read of 2026-12-10 00:29Z). Measured on the last message and on one in
// the middle, at 390 and at 1440.
function longTalk() {
	const parts = fixture();
	const rows = [];
	for (let i = 0; i < 14; i++)
		rows.push({
			// the last is MINE, which openChat waits for
			id: i === 13 ? MINE : 'out-' + (100 + i),
			at: at(200 + i * 5),
			from: 's-inbox/x',
			body:
				'Message ' +
				i +
				': a line of the conversation, long enough to wrap once on a phone screen.',
			person: false,
			threads: ['inbox']
		});
	parts['conversation/0'] = rows;
	return reindex(parts);
}
const paneHeight = (letter) =>
	letter.evaluate((el) => {
		let p = el.parentElement;
		while (p && !/(auto|scroll)/.test(getComputedStyle(p).overflowY)) p = p.parentElement;
		return p ? p.scrollHeight : -1;
	});
for (const width of [390, 1440]) {
	test(`at ${width} the reply dot adds no scroll to the chat's pane, on the last message or one mid-list`, async (t) => {
		const phone = width === 390;
		const D = await open({
			parts: longTalk(),
			viewport: { width, height: phone ? 844 : 900 },
			hasTouch: phone
		});
		t.after(() => D.close());
		if (phone) await openChat(D);
		const scope = phone ? D.page.locator('.conversation-sheet') : D.page.locator('.desk-chat');
		for (const id of [MINE, 'out-106']) {
			const letter = scope.locator(`article[data-letter="${id}"]`);
			await letter.waitFor();
			await letter.scrollIntoViewIfNeeded();
			const before = await paneHeight(letter);
			ok(before > 0, 'a scrolling pane holds the chat');
			if (phone) await swipe(D, letter);
			else {
				await letter.hover();
				await letter.getByRole('button', { name: 'Reply to this message' }).click();
			}
			await letter.locator('[data-about-dot]').waitFor();
			equal(await paneHeight(letter), before, `${id}: the pane's scrollHeight did not grow`);
			await D.page.getByRole('button', { name: 'Drop what this is about' }).click();
			await D.page.locator('#compose:not(.about)').waitFor();
		}
		equal(D.errors.length, 0, D.errors.join('\n'));
	});
}

// Replying to a message more than a screen up (board-lens row 6): the messages between it and the box fold into one
// 'n hidden' row that opens on a click; a reply near the box folds nothing. A message that answers another carries a
// node mark in its gutter, which takes no room in the message (row 1).
function farTalk() {
	const parts = fixture();
	const rows = [];
	for (let i = 0; i < 40; i++)
		rows.push({
			id: i === 39 ? MINE : 'out-' + (100 + i),
			at: at(200 + i * 5),
			from: 's-inbox/x',
			body: 'Message ' + i + ': a line of the conversation, long enough to wrap once on a phone.',
			person: false,
			threads: ['inbox'],
			...(i === 38 ? { re: 'out-100' } : {})
		});
	parts['conversation/0'] = rows;
	return reindex(parts);
}
// Under the chat's 760 px measure (PR 3): the dot's rail is one line down to the x on the box, through a fold if there
// is one, and the box's top bar ends at the box's own edges.
async function railMeetsBox(D, id) {
	const m = await D.page.evaluate((id) => {
		const r = (sel) => document.querySelector(sel)?.getBoundingClientRect();
		const dot = r(`.desk-chat article[data-letter="${id}"] [data-about-dot]`);
		const rail = getComputedStyle(
			document.querySelector(`.desk-chat article[data-letter="${id}"] [data-about-dot]`),
			'::after'
		);
		return {
			dot,
			railLeft: parseFloat(rail.left),
			you: r('.desk-chat .you'),
			compose: r('.desk-chat #compose'),
			box: r('.desk-chat #compose .say-wrap'),
			stub: r('.desk-chat #compose .about-stub')
		};
	}, id);
	const near = (a, b, what) => ok(Math.abs(a - b) <= 1, `${what}: ${a} against ${b}`);
	near(m.compose.left, m.box.left, "the bar's left at the box's left");
	near(m.compose.right, m.box.right, "the bar's right at the box's right");
	near(m.dot.left + m.railLeft, m.stub.left, "the rail and the box's stub on one line");
	ok(
		m.you.bottom >= m.compose.top - 1,
		`the rail runs down to the box: ${m.you.bottom} against ${m.compose.top}`
	);
	ok(m.stub.top <= m.compose.top, 'the stub reaches over the bar');
}
for (const width of [390, 1440]) {
	test(`at ${width} a reply far up folds what lies between into one row; one near the box folds nothing`, async (t) => {
		const phone = width === 390;
		const D = await open({
			parts: farTalk(),
			viewport: { width, height: phone ? 844 : 900 },
			hasTouch: phone
		});
		t.after(() => D.close());
		if (phone) await openChat(D);
		const scope = phone ? D.page.locator('.conversation-sheet') : D.page.locator('.desk-chat');
		const reply = async (id) => {
			const letter = scope.locator(`article[data-letter="${id}"]`);
			await letter.waitFor();
			await letter.scrollIntoViewIfNeeded();
			if (phone) await swipe(D, letter);
			else {
				await letter.hover();
				await letter.getByRole('button', { name: 'Reply to this message' }).click();
			}
			await letter.locator('[data-about-dot]').waitFor();
			return letter;
		};
		// the node mark: absolute, so it takes no room
		const mark = scope.locator('article[data-letter="out-138"] .quote-line');
		await mark.waitFor();
		equal(await mark.evaluate((el) => getComputedStyle(el).position), 'absolute');
		ok((await mark.innerText()).startsWith('Message 0'), 'its words are its name');

		// near the box: nothing folds
		await reply('out-137');
		equal(await scope.locator('.fold').count(), 0, 'two messages below: no fold');
		if (!phone) await railMeetsBox(D, 'out-137');
		await D.page.getByRole('button', { name: 'Drop what this is about' }).click();
		await D.page.locator('#compose:not(.about)').waitFor();

		// far up: 34 messages below it fold into one row, and the replied one stands just above it
		const far = await reply('out-105');
		const fold = scope.locator('.fold');
		await fold.waitFor();
		equal((await fold.innerText()).trim(), '34 hidden');
		equal(await scope.locator(`article[data-letter="${MINE}"]`).count(), 0, 'the newest is folded');
		ok(await far.isVisible(), 'the replied message stays on the screen');
		if (!phone) await railMeetsBox(D, 'out-105');
		await shot(D, 'fold-' + width);
		// a click opens them, and the dot stays
		await fold.click();
		await scope.locator(`article[data-letter="${MINE}"]`).waitFor();
		equal(await fold.count(), 0);
		equal(await far.locator('[data-about-dot]').count(), 1, 'the dot stays');
		equal(D.errors.length, 0, D.errors.join('\n'));
	});
}

// His letter written with a thread's dot on the box stands in the main chat with that thread's dot (board-lens PR 3);
// a click on the dot opens the thread.
test('at 1440 his thread-bound letter carries its thread dot in the chat, and the dot opens the thread', async (t) => {
	const parts = fixture();
	parts['conversation/0'] = [
		{
			id: 'in-bravo',
			at: at(200),
			from: 'person:ada',
			body: 'Bravo should keep the old grammar.',
			person: true,
			threads: ['bravo']
		},
		{
			id: 'in-plain',
			at: at(205),
			from: 'person:ada',
			body: 'And a word for you.',
			person: true,
			threads: ['inbox']
		}
	];
	const D = await open({ parts: reindex(parts), viewport: { width: 1440, height: 900 } });
	t.after(() => D.close());
	const scope = D.page.locator('.desk-chat');
	const dot = scope.locator('article[data-letter="in-bravo"] .thread-dot');
	await dot.waitFor();
	equal(await dot.getAttribute('title'), 'About bravo');
	equal(await scope.locator('article[data-letter="in-plain"] .thread-dot').count(), 0);
	await dot.click();
	await D.page.locator('#board > .slot.opened [data-column="bravo"]').waitFor();
	equal(D.errors.length, 0, D.errors.join('\n'));
});
