// Piece 3 of the board's three-place design (yours-agreed, "The conversation" and "Agreed later"): at 390 px there is one chat, called
// brnrd, with the face on top of it and at the left of the write box, awake while a body works and quiet when none
// does. Three ways in: tap the face, pull the box up, or send with no thread picked. A phone's board never scrolls
// sideways and mounts no conversation column; the chat opens as its own screen and Back returns to the tab.
import { after, before, test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const PHONE = { width: 390, height: 844 };
function talk(state) {
	const parts = fixture();
	if (state) parts.index.presence = { state, body: 'claude', now: 'Building the brnrd chat' };
	const message = (id, when, body, person = false) => ({
		id,
		at: at(when),
		from: person ? 'person:ada' : 's-inbox/x',
		body,
		person,
		threads: ['inbox']
	});
	parts['conversation/0'] = [
		...Array.from({ length: 30 }, (_, i) => message(`old-${i}`, 20 + i, `An earlier word, ${i}.`)),
		message('in-1', 200, 'Can I see the chat tonight?', true),
		message('out-1', 210, 'The chat is up: tap my face to open it.')
	];
	parts.index.reply_times = Array.from({ length: 7 }, (_, i) => ({
		day: '2026-12-' + String(12 - i).padStart(2, '0'),
		messages: 23 - i,
		intake_to_read: { n: 17 - i, median: 22 + i * 6, p90: 82 + i * 35 },
		read_to_reply: { n: 17 - i, median: 121 + i * 21, p90: 289 + i * 55 }
	}));
	parts['conversation/0'].find(({ id }) => id === 'in-1').timing = {
		day: '2026-12-12',
		intake_to_read: 10.429,
		read_to_reply: 113.756,
		replied: true
	};
	return reindex(parts);
}

const shot = async (B, name) => {
	if (!process.env.CHAT_SHOTS) return;
	await B.page.locator('.boot-glitch').waitFor({ state: 'detached' });
	await B.page.screenshot({ path: join(process.env.CHAT_SHOTS, name + '.png') });
};
const chat = (B) => B.page.getByRole('region', { name: 'brnrd', exact: true });
const boxFace = (B) => B.page.locator('#compose .face');
const atNewest = (B) =>
	B.page.waitForFunction(() => {
		const p = document.querySelector('.conversation-sheet .messages');
		return (
			p && p.scrollHeight > p.clientHeight && p.scrollHeight - p.clientHeight - p.scrollTop < 4
		);
	});
const back = async (B) => {
	await chat(B).getByRole('button', { name: 'Back', exact: true }).click();
	await chat(B).waitFor({ state: 'detached' });
};

let B;
before(async () => {
	B = await open({ parts: talk(), viewport: PHONE });
	await B.page.getByRole('navigation', { name: 'Board places' }).waitFor();
});
after(() => B?.close());

test('at 390px the board does not scroll sideways, by swipe or by tab, and mounts no conversation column', async () => {
	const board = B.page.locator('#board');
	equal(await B.page.locator('[data-column="inbox"]').count(), 0);
	const [scroll, client] = await board.evaluate((p) => [p.scrollWidth, p.clientWidth]);
	equal(scroll, client);
	await board.evaluate((p) => p.scrollTo({ left: 1400, behavior: 'instant' }));
	equal(await board.evaluate((p) => p.scrollLeft), 0);
	const places = B.page.getByRole('navigation', { name: 'Board places' });
	for (const place of ['work', 'made', 'yours']) {
		await places.locator(`[data-phone-place="${place}"]`).click();
		equal(await board.evaluate((p) => [p.scrollLeft, p.scrollWidth - p.clientWidth].join()), '0,0');
	}
	equal(await B.page.getByText('You and me').count(), 0);
});

test('the face sits at the left of the controls under the write box, quiet while no body works', async () => {
	const face = boxFace(B);
	equal(await face.getAttribute('aria-label'), 'brnrd is quiet. Open chat');
	equal(await face.getAttribute('data-face'), 'quiet');
	equal(await face.innerText(), 'b-_-d', 'quiet holds the idle frame with its eyes shut');
	const [f, box] = [await face.boundingBox(), await B.page.locator('#say').boundingBox()];
	const attach = await B.page.locator('#compose .attach').boundingBox();
	ok(f.y >= box.y + box.height - 1, 'the face stands in the controls below the box');
	ok(f.x + f.width <= attach.x + 1, 'the face stays left of the controls');
	ok(f.width >= 44 && f.height >= 44, `a 44 px target: ${f.width}x${f.height}`);
	await shot(B, 'face-quiet');
});

test('tap the face: the chat opens over the whole screen, named brnrd, newest at the bottom, and Back returns to the tab and its scroll', async () => {
	const feed = B.page.locator('#overview .messages[aria-label="Yours"]');
	await feed.evaluate((p) => (p.scrollTop = 60));
	const before = await feed.evaluate((p) => p.scrollTop);
	await boxFace(B).click();
	await chat(B).waitFor();
	const sheet = await chat(B).boundingBox();
	deepEqual([sheet.x, sheet.y, sheet.width, sheet.height], [0, 0, 390, 844]);
	equal(await chat(B).getByRole('heading', { name: 'brnrd', exact: true }).count(), 1);
	ok(await chat(B).locator('.chat-head .face').isVisible(), 'the face on top of the chat');
	ok(await chat(B).locator('#compose .face').isVisible(), 'and at the left of its box');
	await atNewest(B);
	ok(await chat(B).getByText('The chat is up: tap my face to open it.').isVisible());
	await shot(B, 'chat');
	await back(B);
	equal(await feed.evaluate((p) => p.scrollTop), before);
	equal(await B.page.locator('#board').evaluate((p) => p.scrollLeft), 0);
});

test('pull the box up: the chat opens', async () => {
	const grip = B.page.getByRole('button', { name: 'Pull up brnrd', exact: true });
	const box = await grip.boundingBox();
	await B.page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
	await B.page.mouse.down();
	await B.page.mouse.move(box.x + box.width / 2, box.y - 120, { steps: 6 });
	await B.page.mouse.up();
	await chat(B).waitFor();
	await atNewest(B);
	await shot(B, 'way-pull');
	await back(B);
});

test('send with no thread picked: the letter goes to brnrd and the chat opens with it at the bottom', async () => {
	await B.page.locator('#say').fill('Sent with no thread picked');
	await B.page.locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
	await chat(B).waitFor();
	const letter = chat(B).locator('[data-letter="letter:test:1"]');
	await letter.waitFor();
	equal(B.loom.sent.at(-1).thread, undefined);
	await atNewest(B);
	ok(await letter.isVisible());
	await shot(B, 'way-send');
	await back(B);
});

test('an open thread leaves the composer addressed to brnrd until explicitly selected', async () => {
	await B.page.evaluate(() => window.__board.go('bravo'));
	await B.page.waitForFunction(() => window.__board.onScreen === 'bravo');
	const box = B.page.getByPlaceholder('write to brnrd…');
	await box.fill('To brnrd with Bravo open');
	await B.page.locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
	await chat(B).getByText('To brnrd with Bravo open', { exact: true }).waitFor();
	equal(B.loom.sent.at(-1).thread, undefined);
	await back(B);
});

test('the thread control sends the letter into that thread and the chat stays shut', async () => {
	await B.page.evaluate(() => window.__board.go('bravo'));
	await B.page.waitForFunction(() => window.__board.onScreen === 'bravo');
	equal(await B.page.locator('#say').getAttribute('placeholder'), 'write to brnrd…');
	await B.page.getByRole('button', { name: 'Write to this thread' }).click();
	await B.page.locator('#compose[data-about="bravo"]').waitFor();
	await B.page.locator('#say').fill('Into bravo');
	await B.page.locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
	await B.page.waitForFunction(() => !document.querySelector('#say').value);
	equal(B.loom.sent.at(-1).thread, 'bravo');
	equal(await chat(B).count(), 0);
	// the face on a thread's box opens the chat over the thread, and Back returns to the thread
	await B.page.locator('[data-sheet="bravo"] #compose .face').click();
	await chat(B).waitFor();
	await back(B);
	await B.page.waitForFunction(() => window.__board.onScreen === 'bravo');
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('inside the chat, holding send opens send and aside (brnrd#2973), and send writes to brnrd', async () => {
	await boxFace(B).click();
	await chat(B).waitFor();
	await chat(B).locator('#say').fill('Held in the chat');
	const button = await chat(B).locator('#compose button.send').boundingBox();
	await B.page.mouse.move(button.x + button.width / 2, button.y + button.height / 2);
	await B.page.mouse.down();
	await B.page.waitForTimeout(700);
	await B.page.mouse.up();
	const menu = B.page.getByRole('menu', { name: 'send as' });
	await menu.waitFor();
	equal((await menu.getByRole('menuitem').allInnerTexts()).join(','), 'send,aside');
	const sent = B.loom.sent.length;
	await menu.getByRole('menuitem', { name: 'send' }).click();
	await chat(B)
		.locator('[data-letter="letter:test:' + (sent + 1) + '"]')
		.waitFor();
	equal(B.loom.sent.at(-1).thread, undefined);
	equal(B.loom.sent.at(-1).aside, undefined);
	await back(B);
});

test('the face is awake while a body works, and plays its frames', async () => {
	const W = await open({ parts: talk('working'), viewport: PHONE });
	try {
		const face = boxFace(W);
		await face.waitFor();
		equal(await face.getAttribute('aria-label'), 'brnrd is working. Open chat');
		equal(await face.getAttribute('data-face'), 'awake');
		const seen = new Set();
		for (let i = 0; i < 12; i++) {
			seen.add(await face.innerText());
			await W.page.waitForTimeout(150);
		}
		deepEqual([...seen].sort(), ['b°O°d', 'b°o°d', 'b·_·d'].sort());
		await shot(W, 'face-awake');
		await face.click();
		await chat(W).waitFor();
		equal(await chat(W).locator('.chat-head .face').getAttribute('data-face'), 'awake');
		await shot(W, 'chat-awake');
	} finally {
		await W.close();
	}
});

test('response times stay hidden in the chat, while each message keeps its received-to-read line', async () => {
	await boxFace(B).click();
	const c = chat(B);
	await c.getByText('Received to read 10s', { exact: false }).waitFor();
	await c.getByText('Read to reply 1m 54s', { exact: false }).waitFor();
	equal(await c.getByText('Response times', { exact: true }).count(), 0);
	await c.locator('.messages').evaluate((p) => (p.scrollTop = p.scrollHeight));
	await atNewest(B);
	await shot(B, 'response-times');
	await back(B);
});
