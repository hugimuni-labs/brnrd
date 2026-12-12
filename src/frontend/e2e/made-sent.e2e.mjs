// self threads/made-shelf: a page or a doc my letter carried to a person is a Made row with no verdict. At 390 px it
// wears its kind (pages get a chip), its title opens the thing itself in a new tab, and a tap shows its trail: the
// letter that carried it.
import { after, before, test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

// Not a live page: 43 characters of the token's alphabet, so the rule reads it as one.
const TOKEN = 'e2e-buyers-page-token-0123456789abcdefghijk';
const PAGE = `https://brnrd.dev/p/${TOKEN}`;
const DOC = 'https://github.com/o/self/blob/main/threads/plan/report.md';
const SENT = 'letter:mine:sent-page';
const at = new Date(Date.now() - 3_600_000).toISOString().replace(/\.\d+Z$/, 'Z');

const home = () => {
	const parts = fixture();
	parts['thread/inbox'].letters.push({
		id: SENT,
		at,
		from: 's-alpha',
		to: 'channel:mine/42',
		threads: ['inbox'],
		body: `My own read on where the buyers are is ready:\n${PAGE}\n\nAnd the plan behind it: ${DOC}`
	});
	return reindex(parts);
};

let B;
before(async () => {
	B = await open({ parts: home(), viewport: { width: 390, height: 844 } });
	await B.page.locator('[data-phone-place="made"]').click();
});
after(() => B?.close());

const made = () => B.page.locator('[aria-label="Made"]');
const shot = async (name) => {
	if (process.env.BRNRD_BOARD_SHOTS)
		await B.page.screenshot({ path: join(process.env.BRNRD_BOARD_SHOTS, name + '.png') });
};

test('a page and a doc my letter carried are rows of their own, newest first, with a chip for pages', async () => {
	const sent = made().locator('article[data-made-sent]');
	await sent.first().waitFor();
	deepEqual(await sent.evaluateAll((as) => as.map((a) => [a.dataset.madeSent, a.dataset.key])), [
		['page', `made:page:${TOKEN}`],
		['file', 'made:file:o/self/threads/plan/report.md']
	]);
	const page = sent.first();
	equal(await page.locator('.title').innerText(), 'My own read on where the buyers are is ready');
	equal(
		(await page.locator('.meta').innerText()).replace(/\s+/g, ' ').trim(),
		'page · conversation · ' + at.slice(11, 16)
	);
	equal(
		await page.getByRole('button', { name: 'Correct' }).count(),
		0,
		'nothing to judge on a thing sent'
	);
	const chips = made().getByRole('group', { name: 'Filter Made' });
	ok((await chips.getByRole('button').allInnerTexts()).map((t) => t.trim()).includes('pages'));
	await chips.getByRole('button', { name: 'pages' }).click();
	equal(await made().locator('article').count(), 1);
	await shot('made-sent');
	await chips.getByRole('button', { name: 'all' }).click();
});

test('its title opens the thing in a new tab, and a tap on the row shows the letter that carried it', async () => {
	const page = () => made().locator(`article[data-key="made:page:${TOKEN}"]`);
	equal(await page().locator('a.title').getAttribute('href'), PAGE);
	const [tab] = await Promise.all([
		B.page.context().waitForEvent('page'),
		page().locator('a.title').click()
	]);
	equal(tab.url().startsWith(PAGE), true, 'the title opens the page: ' + tab.url());
	await tab.close();

	equal(await page().locator('[data-trail="letter"]').count(), 0);
	await page().locator('.meta time').click();
	await page().locator('[data-trail="letter"]').click();
	await B.page.locator(`[data-letter="${SENT}"].highlight`).waitFor();
});
