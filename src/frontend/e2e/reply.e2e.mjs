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
	// no dot (reply-look): a hook from the message's time into the gutter, where the line runs down to the box
	ok(mark.width <= 20 && mark.height <= 12, `a hook: ${mark.width}x${mark.height}`);
	ok(mark.x + mark.width <= said.x + 1, 'in the gutter, left of the words');
	// what the box answers stands on its top edge, with the x, and takes no room above it
	const [tag, box] = [
		await B.page.locator('#compose .about-tag').boundingBox(),
		await B.page.locator('#compose .say-wrap').boundingBox()
	];
	ok(tag.y < box.y && tag.y + tag.height > box.y, "the tag stands on the box's top edge");
	ok(tag.x >= box.x && tag.x + tag.width <= box.x + box.width, "inside the box's width");
	ok((await B.page.locator('#compose .about-words').innerText()).startsWith('The chat is up'));
	const x = await B.page.locator('#compose .about-x').boundingBox();
	ok(x.width <= 18 && x.height <= 18, `the x is the tag's size: ${x.width}x${x.height}`);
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
			// it may shrink: on a phone the replying box takes a row of its own, and a reply that is now more than a
			// screen up folds what lies below it
			const after = await paneHeight(letter);
			ok(
				after <= before,
				`${id}: the pane's scrollHeight did not grow: ${after} against ${before}`
			);
			await D.page.getByRole('button', { name: 'Drop what this is about' }).click();
			await D.page.locator('#compose:not(.about)').waitFor();
		}
		equal(D.errors.length, 0, D.errors.join('\n'));
	});
}

// Replying to a message more than a screen up (board-lens row 6): the messages between it and the box fold into one
// 'n hidden' row that opens on a click; a reply near the box folds nothing. A message that answers another names it
// on its time's line, after a ↩, which takes no row of its own (row 1; reply-look).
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
// One line from the message to the box, at 390 and under the chat's 760 px measure (PR 3; reply-look): the hook's rail
// runs down the gutter, through a fold if there is one, to the end of the chat's list, which is the top of the write
// area; the stub carries it on to the box's top edge, and the box's left edge stands on the same x.
async function railMeetsBox(D, id, scope) {
	const m = await D.page.evaluate(
		([id, scope]) => {
			const q = (sel) => document.querySelector(scope + ' ' + sel);
			const r = (sel) => q(sel)?.getBoundingClientRect();
			const hook = q(`article[data-letter="${id}"] [data-about-dot]`);
			const rail = getComputedStyle(hook, '::after');
			const h = hook.getBoundingClientRect();
			return {
				// the rail's x: the hook's padding box, plus its left
				railX: h.left + parseFloat(getComputedStyle(hook).borderLeftWidth) + parseFloat(rail.left),
				railEnd: h.bottom + parseFloat(rail.height),
				you: r('.you'),
				compose: r('#compose'),
				box: r('#compose .say-wrap'),
				stub: r('#compose .about-stub')
			};
		},
		[id, scope]
	);
	const near = (a, b, what) => ok(Math.abs(a - b) <= 1, `${what}: ${a} against ${b}`);
	near(m.railX, m.box.left, "the rail and the box's left edge on one line");
	near(m.stub.left, m.box.left, "the stub on the box's left edge");
	ok(
		m.you.bottom >= m.compose.top - 1,
		`the rail runs down to the write area: ${m.you.bottom} against ${m.compose.top}`
	);
	ok(
		m.railEnd >= m.you.bottom - 1,
		`the rail reaches the end of the chat's list: ${m.railEnd} against ${m.you.bottom}`
	);
	ok(m.stub.top <= m.compose.top + 1, `the stub reaches over the box's padding: ${m.stub.top}`);
	ok(m.stub.bottom >= m.box.top - 1, 'the stub reaches the box');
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
		// the line it answers stands on the time's line, inside the message's width
		const mark = scope.locator('article[data-letter="out-138"] .quote-line');
		await mark.waitFor();
		const [m, at, said] = await Promise.all([
			mark.boundingBox(),
			scope.locator('article[data-letter="out-138"] .at').boundingBox(),
			scope.locator('article[data-letter="out-138"] .say').boundingBox()
		]);
		ok(m.y >= at.y - 1 && m.y + m.height <= at.y + at.height + 1, "on the time's line");
		ok(at.height < 24, `one line: ${at.height}`);
		ok(m.x >= said.x && m.x + m.width <= said.x + said.width + 1, 'inside the message');
		ok((await mark.innerText()).startsWith('Message 0'), 'its words are its name');

		// near the box: nothing folds
		await reply('out-137');
		equal(await scope.locator('.fold').count(), 0, 'two messages below: no fold');
		await railMeetsBox(D, 'out-137', phone ? '.conversation-sheet' : '.desk-chat');
		await D.page.getByRole('button', { name: 'Drop what this is about' }).click();
		await D.page.locator('#compose:not(.about)').waitFor();

		// far up: 34 messages below it fold into one row, and the replied one stands just above it
		const far = await reply('out-105');
		const fold = scope.locator('.fold');
		await fold.waitFor();
		equal((await fold.innerText()).trim(), '34 hidden');
		equal(await scope.locator(`article[data-letter="${MINE}"]`).count(), 0, 'the newest is folded');
		ok(await far.isVisible(), 'the replied message stays on the screen');
		await railMeetsBox(D, 'out-105', phone ? '.conversation-sheet' : '.desk-chat');
		await shot(D, 'fold-' + width);
		// a click opens them, and the dot stays
		await fold.click();
		await scope.locator(`article[data-letter="${MINE}"]`).waitFor();
		equal(await fold.count(), 0);
		equal(await far.locator('[data-about-dot]').count(), 1, 'the dot stays');
		equal(D.errors.length, 0, D.errors.join('\n'));
	});
}

// A message taller than the screen, answered: the rail keeps its hold on the box as the message unfolds and folds
// again, and when the messages below it come out of their one row.
for (const width of [390, 1440]) {
	test(`at ${width} the rail reaches the box from a message taller than the screen, folded or not`, async (t) => {
		const phone = width === 390;
		const height = phone ? 844 : 900;
		const parts = farTalk();
		const tall = Array.from({ length: 90 }, (_, i) => `Line ${i} of a long message.`).join('\n');
		for (const row of parts['conversation/0'])
			if (row.id === MINE || row.id === 'out-105') row.body = tall;
		const D = await open({
			parts: reindex(parts),
			viewport: { width, height },
			hasTouch: phone
		});
		t.after(() => D.close());
		if (phone) await openChat(D);
		const pane = phone ? '.conversation-sheet' : '.desk-chat';
		const scope = D.page.locator(pane);
		const wrong = [];
		const meets = async (id, state) => {
			await scope.locator('.messages').evaluate((el) => (el.scrollTop = el.scrollHeight));
			await shot(D, `tall-${width}-${id}-${state.replaceAll(' ', '-')}`);
			await railMeetsBox(D, id, pane).catch((e) => wrong.push(`${id}, ${state}: ${e.message}`));
		};
		for (const id of [MINE, 'out-105']) {
			const letter = scope.locator(`article[data-letter="${id}"]`);
			await letter.waitFor();
			await letter.scrollIntoViewIfNeeded();
			if (phone) await swipe(D, letter);
			else {
				await letter.hover();
				await letter.getByRole('button', { name: 'Reply to this message' }).click();
			}
			await letter.locator('[data-about-dot]').waitFor();
			await meets(id, 'folded');
			// read before the next frame: the rail is long enough the moment the message unfolds
			const short = await letter.evaluate(async (el) => {
				el.querySelector('.more').click();
				for (let i = 0; i < 20; i++) await null;
				if (!el.querySelector('.say[aria-expanded="true"]')) return 'not unfolded yet';
				const hook = el.querySelector('[data-about-dot]');
				const end =
					hook.getBoundingClientRect().bottom +
					parseFloat(getComputedStyle(hook, '::after').height);
				return Math.max(0, Math.round(el.closest('.you').getBoundingClientRect().bottom - end));
			});
			if (short !== 0) wrong.push(`${id}, as it unfolds: the rail is short by ${short}`);
			await letter.locator('.say[aria-expanded="true"]').waitFor();
			ok((await letter.boundingBox()).height > height, 'taller than the screen');
			await meets(id, 'unfolded');
			if (id !== MINE) {
				await scope.locator('.fold').click();
				await scope.locator(`article[data-letter="${MINE}"]`).waitFor();
				await meets(id, 'unfolded with the messages below it shown');
			}
			await letter.locator('.more').click();
			await letter.locator('.say[aria-expanded="false"]').waitFor();
			await meets(id, 'folded again');
			await D.page.getByRole('button', { name: 'Drop what this is about' }).click();
			await D.page.locator('#compose:not(.about)').waitFor();
		}
		equal(wrong.length, 0, wrong.join('\n'));
		equal(D.errors.length, 0, D.errors.join('\n'));
	});
}

// His letter written straight to a thread stands in the main chat as one line, "you to <thread>: <first words>", with
// the thread's answer one line under it; a click on either opens the thread.
test('at 1440 his direct thread letter is one line in the chat with its answer, and a click opens the thread', async (t) => {
	const parts = fixture();
	parts['conversation/0'] = [
		{
			id: 'in-bravo',
			at: at(200),
			from: 'person:ada',
			to: 'thread:bravo',
			body: 'Bravo should keep the old grammar.',
			person: true,
			threads: ['bravo']
		},
		{
			id: 's-test-brav/a1',
			at: at(202),
			from: 's-test-brav',
			to: 'channel:relay/loom:ada',
			re: 'in-bravo',
			body: 'On it: keeping the old grammar.',
			threads: ['bravo']
		},
		{
			id: 'in-plain',
			at: at(205),
			from: 'person:ada',
			to: 'thread:inbox',
			body: 'And a word for you.',
			person: true,
			threads: ['inbox']
		}
	];
	const D = await open({ parts: reindex(parts), viewport: { width: 1440, height: 900 } });
	t.after(() => D.close());
	const scope = D.page.locator('.desk-chat');
	const line = scope.locator('.routed[data-routed="bravo"] .routed-line');
	await line.waitFor();
	equal(await line.innerText(), 'you to bravo: Bravo should keep the old grammar.');
	const answer = scope.locator('.routed[data-routed="bravo"] .routed-answer');
	equal(await answer.innerText(), 'On it: keeping the old grammar.');
	equal(
		await scope.locator('article[data-letter="s-test-brav/a1"]').count(),
		0,
		'the answer is one line'
	);
	await scope.locator('article[data-letter="in-plain"]').waitFor();
	await answer.click();
	await D.page.locator('#board > .slot.opened [data-column="bravo"]').waitFor();
	equal(D.errors.length, 0, D.errors.join('\n'));
});
