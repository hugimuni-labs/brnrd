// A tapped letter grows in place (self threads/letter-grow, Arseni's phone report 2026-12-09): the same block shows its
// whole text and pushes the later messages down, with no overlay, no inner scroll and no line drawn from it. A letter
// that answers another names it in one small line above its text, and a tap there goes to that letter. Under a
// message of mine, a Reply link puts the composer into replying to it, and the send carries it as `re`.
import { after, before, test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const ASKED = 'Which parser grammar should the import keep?';
const LONG = Array.from(
	{ length: 9 },
	(_, i) => `Line ${i + 1} of the report, with some words.`
).join('\n');
function talk() {
	const parts = fixture();
	const message = (id, when, body, re, person = false) => ({
		id,
		at: at(when),
		from: person ? 'person:ada' : 's-inbox/x',
		body,
		person,
		re,
		threads: ['inbox']
	});
	parts['conversation/0'] = [
		message('in-1', 200, ASKED, undefined, true),
		message('out-long', 210, LONG, 'in-1'),
		message('in-2', 220, 'Thanks, that settles it.', 'out-long', true),
		message('out-last', 230, 'Noted, the later message.')
	];
	return reindex(parts);
}

const shot = async (B, name) => {
	if (process.env.BRNRD_GROW_SHOTS)
		await B.page.screenshot({ path: join(process.env.BRNRD_GROW_SHOTS, name + '.png') });
};
const chat = (B) => B.page.getByRole('region', { name: 'brnrd', exact: true });
const letter = (B, id) => chat(B).locator(`article[data-letter="${id}"]`);
const posted = (B) =>
	B.page.waitForRequest(
		(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
	);
const top = (locator) => locator.evaluate((el) => el.getBoundingClientRect().top);
const height = (locator) => locator.evaluate((el) => el.getBoundingClientRect().height);

async function grows(B, tap) {
	const long = letter(B, 'out-long');
	const last = letter(B, 'out-last');
	await long.waitFor();
	equal(await long.locator('.say .more').textContent(), 'More');
	await long.locator('.quote-line').waitFor();
	ok((await long.locator('.quote-line').innerText()).startsWith('Which parser grammar'));
	equal(
		await letter(B, 'in-1').locator('.quote-line').count(),
		0,
		'no line when it answers nothing'
	);
	const [h, below] = [await height(long), await top(last)];
	await shot(B, 'before-' + tap);
	await long.locator('.say').click();
	equal(await long.locator('.say').getAttribute('aria-expanded'), 'true');
	equal(await long.locator('.say .more').textContent(), 'Less');
	ok((await height(long)) > h + 40, 'the block grew');
	ok((await top(last)) > below + 40, 'the later message moved down');
	const body = long.locator('.body');
	equal(
		await body.evaluate((el) => el.scrollHeight <= el.clientHeight + 1),
		true,
		'the whole text, no clamp'
	);
	equal(await long.locator('.details').evaluate((el) => getComputedStyle(el).position), 'static');
	equal(await chat(B).locator('.trace-lines path').count(), 0, 'no line drawn from it');
	await shot(B, 'expanded-' + tap);
	return { long, last, h, below };
}

let B;
before(async () => {
	B = await open({ parts: talk(), viewport: { width: 390, height: 844 }, hasTouch: true });
	await B.page.getByRole('navigation', { name: 'Board places' }).waitFor();
	await B.page.locator('#compose .face').click();
	await chat(B).waitFor();
});
after(() => B?.close());

test('at 390 a tap grows the message in place, a second tap folds it', async () => {
	const { long, last, h, below } = await grows(B, '390');
	await long.locator('.say').click();
	equal(await long.locator('.say').getAttribute('aria-expanded'), 'false');
	equal(Math.round(await height(long)), Math.round(h));
	equal(Math.round(await top(last)), Math.round(below));
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('the reply link puts a dot on the message, no row above the box, and the send names it by re', async () => {
	const long = letter(B, 'out-long');
	await long.locator('.say').click();
	await long.getByRole('button', { name: 'Reply', exact: true }).click();
	const chip = long.locator('[data-about-dot]');
	await chip.waitFor();
	equal(await B.page.locator('.reply-context').count(), 0, 'no grey row');
	ok((await B.page.locator('#about-what').textContent()).includes('Line 1 of the report'));
	await shot(B, 'reply-mode-390');
	await B.page.locator('#say').fill('A word on line 4.');
	const post = posted(B);
	await chat(B).locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
	const payload = (await post).postDataJSON();
	equal(payload.re, 'out-long');
	equal(payload.body, 'A word on line 4.');
	await chip.waitFor({ state: 'detached' });
	await long.locator('.say').click();
	equal(await letter(B, 'in-1').getByRole('button', { name: 'Reply', exact: true }).count(), 0);
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('his letter shows the line for what it answers, and a tap on it goes there', async () => {
	const his = letter(B, 'in-2');
	const line = his.locator('.quote-line');
	await line.waitFor();
	ok((await line.innerText()).startsWith('Line 1 of the report'));
	// the highlight lasts a moment: watch for it before the tap
	await B.page.evaluate(() => {
		window.__lit = false;
		new MutationObserver(() => {
			if (document.querySelector('article[data-letter="out-long"].highlight')) window.__lit = true;
		}).observe(document.body, { subtree: true, attributes: true, attributeFilter: ['class'] });
	});
	await line.click();
	await B.page.waitForFunction(() => window.__lit);
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('on a desktop the same growth in place holds', async (t) => {
	const D = await open({ parts: talk(), viewport: { width: 1280, height: 900 } });
	t.after(() => D.close());
	const long = D.page.locator('.desk-chat article[data-letter="out-long"]');
	const last = D.page.locator('.desk-chat article[data-letter="out-last"]');
	await long.waitFor();
	const [h, below] = [await height(long), await top(last)];
	await long.locator('.say').click();
	ok((await height(long)) > h + 40);
	ok((await top(last)) > below + 40);
	equal(await long.locator('.details').evaluate((el) => getComputedStyle(el).position), 'static');
	equal(D.errors.length, 0, D.errors.join('\n'));
});
