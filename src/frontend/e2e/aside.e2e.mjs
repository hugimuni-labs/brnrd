// Held send, aside (self threads/aside): holding send about half a second opens send and aside; a tap still sends;
// aside posts the letter flagged, clears the box, and the thread the loom opens for it comes as a Work row.
import { after, before, test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const ASIDE = 'look-at-why-the';
let B, parts;
before(async () => {
	parts = fixture();
	B = await open({ parts, viewport: { width: 390, height: 844 }, hasTouch: true });
	await B.page.getByRole('navigation', { name: 'Board places' }).waitFor();
	await B.page.locator('.fixed.inset-0.z-100').waitFor({ state: 'detached' });
});
after(() => B?.close());

const shot = async (name) => {
	if (process.env.BRNRD_BOARD_SHOTS)
		await B.page.screenshot({ path: join(process.env.BRNRD_BOARD_SHOTS, name + '.png') });
};
const say = () => B.page.locator('#compose #say');
const send = () => B.page.locator('#compose button.send');
const menu = () => B.page.getByRole('menu', { name: 'send as' });
const posted = () =>
	B.page.waitForRequest(
		(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
	);
// A long press as a finger makes it: the pointer goes down, stays, and comes up on the button.
const hold = async (ms) => {
	const box = await send().boundingBox();
	await B.page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
	await B.page.mouse.down();
	await B.page.waitForTimeout(ms);
	await B.page.mouse.up();
};

test('a short press sends as before and opens no menu', async () => {
	await say().fill('a plain letter');
	const post = posted();
	await hold(80);
	const payload = (await post).postDataJSON();
	equal(payload.body, 'a plain letter');
	equal(payload.aside, undefined);
	equal(await menu().count(), 0);
	// a send with no thread picked opens the brnrd chat (chat.e2e.mjs); Back returns to Yours
	const chat = B.page.getByRole('region', { name: 'brnrd', exact: true });
	await chat.getByRole('button', { name: 'Back', exact: true }).click();
	await chat.waitFor({ state: 'detached' });
});

test('holding send opens send and aside; aside clears the box and the new thread comes as a Work row', async () => {
	const body = 'Look at why the e2e run flakes';
	await say().fill(body);
	await hold(700);
	await menu().waitFor();
	equal(B.loom.sent.length, 1, 'the press that opened the menu sent nothing');
	const items = await menu().getByRole('menuitem').allInnerTexts();
	equal(items.join(','), 'send,aside');
	await shot('aside-menu');

	const post = posted();
	await menu().getByRole('menuitem', { name: 'aside' }).tap();
	const payload = (await post).postDataJSON();
	equal(payload.body, body);
	equal(payload.aside, true);
	equal(payload.thread, undefined);
	equal(payload.wish, undefined);
	await menu().waitFor({ state: 'detached' });
	await B.page.waitForFunction(() => document.querySelector('#compose #say')?.value === '');
	ok(await B.page.getByText('aside sent', { exact: true }).isVisible());

	// The loom names the thread as it takes the letter; the next index carries it.
	const part = structuredClone(parts['thread/charlie']);
	Object.assign(part, {
		id: ASIDE,
		title: body,
		opened_at: at(30),
		last_at: at(30),
		opened_for: [],
		wishes: [],
		chain: {},
		letters: [
			{
				id: 'letter:test:2',
				at: at(30),
				from: 'person:ada',
				to: 'thread:' + ASIDE,
				body,
				threads: [ASIDE]
			}
		]
	});
	parts = { ...parts, ['thread/' + ASIDE]: part };
	parts.index = {
		...parts.index,
		threads: [
			...parts.index.threads,
			{ id: ASIDE, title: body, status: 'open', last_at: at(30), board: { state: 'seated' } }
		]
	};
	parts = reindex(parts);
	B.loom.set(parts);
	await B.page
		.getByRole('navigation', { name: 'Board places' })
		.getByRole('button', { name: 'Work' })
		.click();
	const row = B.page
		.locator('#overview [aria-label="Work"]')
		.getByRole('button', { name: /look-at-why-the/ });
	await row.waitFor();
	await row.scrollIntoViewIfNeeded();
	await shot('aside-work-row');
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('a right click or an arrow key on send opens the menu, Escape shuts it, and its send sends', async () => {
	await say().pressSequentially('from the keyboard');
	equal(await B.page.getByText('aside sent', { exact: true }).count(), 0);
	await send().click({ button: 'right' });
	await menu().waitFor();
	equal(await B.page.evaluate(() => document.activeElement?.textContent), 'send');
	await B.page.keyboard.press('Escape');
	await menu().waitFor({ state: 'detached' });
	equal(await B.page.evaluate(() => document.activeElement?.className.includes('send')), true);
	await B.page.keyboard.press('ArrowUp');
	await menu().waitFor();
	await B.page.keyboard.press('ArrowDown');
	equal(await B.page.evaluate(() => document.activeElement?.textContent), 'aside');
	await B.page.keyboard.press('ArrowDown');
	const post = posted();
	await B.page.keyboard.press('Enter');
	const payload = (await post).postDataJSON();
	equal(payload.body, 'from the keyboard');
	equal(payload.aside, undefined);
	equal(B.errors.length, 0, B.errors.join('\n'));
});
