// A wish's rounds at 390 px: each picture or page sent to him for it is a wish.result of kind round whose ref is
// the letter that carried it. The Made row of the accepted delivery, tapped open, shows it with the earlier rounds and
// his replies under it; the Yours card of a delivery to judge shows the rounds so far. A round opens its letter.
import { after, before, test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const round = (ref, min, line, extra = {}) => ({
	kind: 'round',
	ref,
	line,
	at: at(min),
	delivered: false,
	...extra
});
const picture = (id, min, thread) => ({
	id,
	at: at(min),
	from: 's-test-pict0',
	to: 'channel:mine/42',
	body: 'a picture',
	threads: ['inbox', thread]
});
const reply = (id, re, min, body, thread) => ({
	id,
	at: at(min),
	from: 'person:ada',
	to: 'inbox',
	person: true,
	re,
	body,
	threads: ['inbox', thread]
});

const home = () => {
	const parts = fixture();
	// alpha: two rounds, his correction to the first, the second accepted as the delivery
	const alpha = parts['thread/alpha'];
	const w = alpha.wishes[0];
	w.state = 'accepted';
	w.results = [
		round('s-test-pict0/r1', 40, 'blue screen'),
		round('s-test-pict0/r2', 50, 'grey screen'),
		{
			...round('s-test-pict0/r2', 52, 'the grey screen'),
			delivered: true,
			delivery_id: 'wish.result:alpha'
		}
	];
	w.verdict = { as: 'accepted', at: at(55), delivery_id: 'wish.result:alpha' };
	alpha.letters.push(
		picture('s-test-pict0/r1', 40, 'alpha'),
		reply('letter:mine:r1-reply', 's-test-pict0/r1', 45, 'make it grey, not blue', 'alpha'),
		picture('s-test-pict0/r2', 50, 'alpha'),
		{
			...reply('letter:mine:accept', null, 55, 'accepted', 'alpha'),
			re: undefined,
			wish: w.wish,
			verdict: 'accepted',
			delivery_id: 'wish.result:alpha'
		}
	);
	// bravo: a delivery to judge, with one round so far
	const bravo = parts['thread/bravo'].wishes[0];
	bravo.results = [...bravo.results, round('s-test-pict0/b1', 13, 'bravo sketch')];
	parts['thread/bravo'].letters.push(picture('s-test-pict0/b1', 13, 'bravo'));
	return reindex(parts);
};

let B;
before(async () => {
	B = await open({ parts: home(), viewport: { width: 390, height: 844 } });
	await B.page.locator('[data-phone-place="yours"]').waitFor();
});
after(() => B?.close());

const shot = async (name) => {
	if (process.env.BRNRD_BOARD_SHOTS)
		await B.page.screenshot({ path: join(process.env.BRNRD_BOARD_SHOTS, name + '.png') });
};
const texts = (loc) =>
	loc.evaluateAll((els) => els.map((e) => e.textContent.replace(/\s+/g, ' ').trim()));

test('the accepted round on Made shows the earlier rounds and his replies under it', async () => {
	await B.page.locator('[data-phone-place="made"]').click();
	const row = B.page.locator('[aria-label="Made"] [data-made-wish="w-alpha0000000"]');
	const list = row.getByRole('list', { name: 'Rounds' });
	// The rounds sit in the row's rest, under it once tapped open; it stays open across the trips below.
	equal(await list.count(), 0);
	await row.locator('.meta time').click();
	deepEqual(await texts(list.locator('li > button:first-child')), [
		'round 2 · accepted · 10-27 09:50 · grey screen',
		'round 1 · 10-27 09:40 · blue screen'
	]);
	deepEqual(await texts(list.locator('[data-round="1"] .reply')), ['you: make it grey, not blue']);
	await shot('rounds-made');

	await list.locator('[data-round="1"] .reply').click();
	await B.page.locator('[data-letter="letter:mine:r1-reply"].highlight').first().waitFor();
	await B.page.goBack();
	await B.page.locator('[data-phone-place="made"]').click();
	await list.locator('[data-round="1"] > button').first().click();
	await B.page.locator('[data-letter="s-test-pict0/r1"].highlight').first().waitFor();
});

test('a delivery to judge shows its rounds so far on its Yours card', async () => {
	await B.page.goBack();
	await B.page.locator('[data-phone-place="yours"]').click();
	const card = B.page.locator('[aria-label="Yours"] [data-yours-wish="w-bravo0000000"]');
	deepEqual(await texts(card.getByRole('list', { name: 'Rounds' }).locator('li > button')), [
		'round 1 · 10-27 09:13 · bravo sketch'
	]);
	await shot('rounds-yours');
});
