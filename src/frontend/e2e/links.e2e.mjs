// His draft-bae96b7f: an address in a message can be clicked. http and https only, opened in a new tab with rel
// noopener, the text as written, a sentence's last punctuation and an unopened bracket left out. Every surface a
// message is read on: the chat (a desktop's column, a phone's sheet), a thread's letters, an ask card on Yours.
import { after, test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const HIS =
	'the two pages: https://brnrd.dev/p/8F2E and (https://github.com/hugimuni-labs/brnrd/pull/3099).';
const MINE =
	'Shipped, see https://brnrd.dev/landing. Nothing else here is a link: javascript:alert(1)';
const ASK = 'which parser grammar? both are at https://brnrd.dev/p/grammars';
const THREAD = 'the playground is up at https://brnrd.dev/play?x=1&y=2, have a look';

function parts() {
	const p = fixture();
	const message = (id, when, body, person) => ({
		id,
		at: at(when),
		from: person ? 'person:ada' : 's-inbox/x',
		body,
		person,
		threads: ['inbox']
	});
	p['conversation/0'] = [message('in-1', 200, HIS, true), message('out-1', 210, MINE, false)];
	// the ask's line, wherever the fixture carries it
	const walk = (o) => {
		if (!o || typeof o !== 'object') return;
		if (o.kind === 'ask' && o.line === 'which parser grammar?') o.line = ASK;
		Object.values(o).forEach(walk);
	};
	walk(p);
	const l = p['thread/bravo'].letters.find((x) => x.id === 's-test-brav1/a2');
	l.body = THREAD;
	return reindex(p);
}

const links = (loc) =>
	loc
		.locator('a.msg-link')
		.evaluateAll((as) => as.map((a) => [a.textContent, a.getAttribute('href'), a.target, a.rel]));
const NEW_TAB = ['_blank', 'noopener noreferrer'];

let B;
after(() => B?.close());

test('on a desktop the chat links each address, keeps the words, and a press opens a tab without opening the message', async () => {
	B = await open({ viewport: { width: 1440, height: 900 }, parts: parts() });
	await B.page.context().route('https://**', (r) => r.fulfill({ body: 'ok' }));
	const his = B.page.locator('#board > .desk-chat [data-letter="in-1"]');
	await his.waitFor();
	deepEqual(await links(his), [
		['https://brnrd.dev/p/8F2E', 'https://brnrd.dev/p/8F2E', ...NEW_TAB],
		[
			'https://github.com/hugimuni-labs/brnrd/pull/3099',
			'https://github.com/hugimuni-labs/brnrd/pull/3099',
			...NEW_TAB
		]
	]);
	equal(await his.locator('.body').textContent(), HIS);
	const mine = B.page.locator('#board > .desk-chat [data-letter="out-1"]');
	deepEqual(await links(mine), [
		['https://brnrd.dev/landing', 'https://brnrd.dev/landing', ...NEW_TAB]
	]);
	equal(await mine.locator('.body').textContent(), MINE);
	const say = his.locator('.say');
	const was = await say.getAttribute('aria-expanded');
	const [tab] = await Promise.all([
		B.page.context().waitForEvent('page'),
		his.locator('a.msg-link').first().click()
	]);
	equal(tab.url(), 'https://brnrd.dev/p/8F2E');
	await tab.close();
	equal(await say.getAttribute('aria-expanded'), was, 'the message did not open under the press');
	if (process.env.HEAD_SHOTS)
		await B.page.screenshot({ path: `${process.env.HEAD_SHOTS}/links-desktop.png` });
});

test('an ask card on Yours links the address in its question', async () => {
	const card = B.page.locator('[data-yours-wish="w-charlie0000000"]');
	await card.waitFor();
	deepEqual(await links(card), [
		['https://brnrd.dev/p/grammars', 'https://brnrd.dev/p/grammars', ...NEW_TAB]
	]);
});

test("a thread's letter links its address, the comma left out", async () => {
	await B.page.evaluate(() => window.__board.go('bravo'));
	const letter = B.page.locator('[data-column="bravo"] [data-letter="s-test-brav1/a2"]');
	await letter.waitFor();
	deepEqual(await links(letter), [
		['https://brnrd.dev/play?x=1&y=2', 'https://brnrd.dev/play?x=1&y=2', ...NEW_TAB]
	]);
	await B.close();
	B = undefined;
});

test("on a phone the chat's messages link their addresses too", async () => {
	B = await open({ viewport: { width: 390, height: 844 }, hasTouch: true, parts: parts() });
	await B.page.locator('#compose .face').click();
	const sheet = B.page.getByRole('region', { name: 'brnrd', exact: true });
	const his = sheet.locator('[data-letter="in-1"]');
	await his.waitFor();
	equal((await links(his)).length, 2);
	equal((await links(sheet.locator('[data-letter="out-1"]'))).length, 1);
	if (process.env.HEAD_SHOTS)
		await B.page.screenshot({ path: `${process.env.HEAD_SHOTS}/links-phone.png` });
});
