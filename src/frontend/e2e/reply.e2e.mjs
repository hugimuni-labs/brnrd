// A reply to one of my messages (self threads/reply-gesture): at 390 px a finger swiped left on my message starts it,
// and a long press stays the phone's own, to select and copy. One quoted line stands above the box with a way to cancel, and the letter names the message it answers by `re`, the
// field a chat's reply carries. An ask's answer still wins the box and the send. A desktop pointer gets a control on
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
const quote = (B) => B.page.locator('.reply-context');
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
	await quote(B).waitFor();
	ok((await quote(B).innerText()).startsWith('The chat is up'));
	const [line, say] = [await quote(B).boundingBox(), await B.page.locator('#say').boundingBox()];
	ok(line.height <= 32, `one thin line: ${line.height}px`);
	ok(line.y + line.height <= say.y + 1, 'the line stands above the box');
	const clipped = await quote(B)
		.locator('span')
		.evaluate((s) => s.scrollWidth > s.clientWidth && getComputedStyle(s).textOverflow);
	equal(clipped, 'ellipsis');
	equal(await B.page.evaluate(() => document.activeElement?.id), 'say', 'the box takes the focus');
	await shot(B, 'reply-quote');

	await B.page.locator('#say').fill('It misses a reply.');
	const post = posted(B);
	await chat(B).locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
	const payload = (await post).postDataJSON();
	equal(payload.body, 'It misses a reply.');
	equal(payload.re, MINE);
	equal(payload.wish, undefined);
	await quote(B).waitFor({ state: 'detached' });
	// under his sent message, the same thin line
	const sent = chat(B).locator('article.his').filter({ hasText: 'It misses a reply.' });
	await sent.locator('.quote-line').waitFor();
	ok((await sent.locator('.quote-line').innerText()).startsWith('The chat is up'));
	await shot(B, 'reply-sent');
	await back(B);
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('cancel drops the quote, and the next send names no letter', async () => {
	await openChat(B);
	await swipe(B, mine(B));
	await quote(B).waitFor();
	await quote(B).getByRole('button', { name: 'Cancel the reply' }).click();
	await quote(B).waitFor({ state: 'detached' });
	await B.page.locator('#say').fill('A plain word.');
	const post = posted(B);
	await chat(B).locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
	const payload = (await post).postDataJSON();
	equal(payload.body, 'A plain word.');
	equal(payload.re, undefined);
	await back(B);
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test("an ask's answer wins the box and the send over a reply", async () => {
	await openChat(B);
	await swipe(B, mine(B));
	await quote(B).waitFor();
	await back(B);
	const page = B.page;
	await page.locator('[data-phone-goal="growth"]').tap();
	await page.getByRole('button', { name: 'Clear goal · growth' }).tap();
	const ask = page.locator('.phone-feed article.ask').filter({ hasText: 'which parser grammar?' });
	await ask.getByRole('button', { name: 'Answer', exact: true }).tap();
	await page.locator('#answer-context').waitFor();
	equal(await quote(B).count(), 0, 'the answer takes the place of the quote');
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
	equal(await D.page.locator('.reply-context').count(), 0);

	await control.focus();
	await D.page.keyboard.press('Enter');
	await D.page.locator('.reply-context').first().waitFor();
	ok((await D.page.locator('.reply-context').first().innerText()).startsWith(words));
	equal(D.errors.length, 0, D.errors.join('\n'));
});
