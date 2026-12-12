// At 390 px Made shows judged deliveries by day, newest day first, with a search and one row of chips. A row is its
// title and one meta line; a tap opens its verdict, cost and trail (letter, wish, this), each of which opens what it
// names, and Correct, which arms the write box on that delivery (self threads/made-shelf, step 2).
import { after, before, test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';
import { T0, fixture, reindex } from './fixture.mjs';

const DAY = 86_400_000;
const iso = (ms) => new Date(ms).toISOString().replace(/\.\d+Z$/, 'Z');
// From the current UTC date, never in the future: today at 00:00Z, yesterday and five days back at midday.
const midnight = Date.parse(new Date().toISOString().slice(0, 10) + 'T00:00:00Z');
const today = iso(midnight);
const yesterday = iso(midnight - DAY / 2);
const older = iso(midnight - 4.5 * DAY);
const day = (at) =>
	new Date(at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' });

// Three judged deliveries on three days: a code change agreed today, a picture dropped yesterday, a file agreed earlier.
const MADE = [
	['alpha', 'pr', 'hugimuni-labs/brnrd#7', 'parser merged', today, 'accepted'],
	['echo', 'file', 'threads/echo/sketch.png', 'echo sketch', yesterday, 'dropped'],
	['foxtrot', 'doc', 'threads/foxtrot/README.md', 'foxtrot notes', older, 'accepted']
];

// What the loom stored on a delivered result (cost.py stored()): deploy-gap's two bodies on 2026-12-08.
const COST = {
	usage: { input: 396, output: 131_766, cache_read: 39_239_899, cache_write: 397_372 },
	weighted: 5_079_930,
	raw: 39_769_433,
	seconds: 7_590,
	bodies: 2,
	molts: 1,
	engines: ['claude'],
	unread: [],
	shared: [],
	teller: 'inbox'
};

const home = () => {
	const parts = fixture();
	for (const [id, kind, ref, line, at, as] of MADE) {
		const part = parts[`thread/${id}`];
		const w = part.wishes[0];
		const delivery_id = `wish.result:${id}`;
		w.state = as;
		w.results = [{ ref, kind, line, at, delivered: true, delivery_id }];
		if (id === 'alpha') w.results[0].cost = COST;
		w.verdict = { as, at, delivery_id };
		part.letters.push({
			id: `letter:mine:verdict-${id}`,
			at,
			from: 'person:ada',
			to: `thread:${id}`,
			person: true,
			body: `${as} &${w.wish}`,
			wish: w.wish,
			verdict: as,
			delivery_id,
			threads: [id]
		});
	}
	return reindex(parts);
};

let B;
before(async () => {
	B = await open({ parts: home(), viewport: { width: 390, height: 844 } });
	await B.page.locator('[data-phone-place="made"]').click();
});
after(() => B?.close());

const made = () => B.page.locator('[aria-label="Made"]');
const rows = () =>
	made()
		.locator('article')
		.evaluateAll((as) => as.map((a) => a.dataset.madeWish));
const shot = async (name) => {
	if (process.env.BRNRD_BOARD_SHOTS)
		await B.page.screenshot({ path: join(process.env.BRNRD_BOARD_SHOTS, name + '.png') });
};

test('Made lists judged deliveries by day, newest first, with a search and chips from what they vary by', async () => {
	await made().locator('article').first().waitFor();
	deepEqual(await made().locator('h3').allInnerTexts(), [
		'today',
		'yesterday',
		day(older),
		// golf, the fixture's own judged delivery
		day(T0)
	]);
	deepEqual(await rows(), ['w-alpha0000000', 'w-echo0000000', 'w-foxtrot0000000', 'w-golf0000000']);
	const chips = made().getByRole('group', { name: 'Filter Made' });
	deepEqual(
		(await chips.getByRole('button').allInnerTexts()).map((t) => t.trim()),
		['all', 'files', 'pictures', 'code', 'agreed', 'dropped']
	);
	equal(
		await made().getByRole('button', { name: 'Correct' }).count(),
		0,
		'a row shows its title and meta line; the rest waits for a tap'
	);
	equal(
		(await made().locator('[data-made-wish="w-alpha0000000"] .meta').innerText())
			.replace(/\s+/g, ' ')
			.trim(),
		'code · alpha · ' + today.slice(11, 16)
	);
	await shot('made');

	await chips.getByRole('button', { name: 'pictures' }).click();
	deepEqual(await rows(), ['w-echo0000000']);
	await shot('made-chip');
	await chips.getByRole('button', { name: 'agreed' }).click();
	deepEqual(await rows(), ['w-alpha0000000', 'w-foxtrot0000000', 'w-golf0000000']);
	await chips.getByRole('button', { name: 'all' }).click();

	const search = made().getByRole('searchbox', { name: 'Search Made' });
	await search.fill('foxtrot');
	deepEqual(await rows(), ['w-foxtrot0000000']);
	await search.fill('nothing like this');
	equal(await made().locator('article').count(), 0);
	ok(await made().getByText('Nothing made matches.').isVisible());
	await search.fill('');
	equal(await made().locator('article').count(), 4);
});

test('a delivery the loom counted says what it cost, and what it left out; one it did not count says nothing', async () => {
	const cost = made().locator('[data-made-wish="w-alpha0000000"] [data-cost]');
	equal(await cost.count(), 0);
	await made().locator('[data-made-wish="w-alpha0000000"] .meta time').click();
	equal(
		(await cost.innerText()).replace(/\s+/g, ' ').trim(),
		"cost 5.1M weighted (39.8M raw, 99% cache reads) · 2h06m · 2 bodies input 396 · output 131k · cache read 39.2M · cache write 397k · claude not counted: inbox's reading and review",
		'the opened row says the whole cost, its kinds included'
	);
	equal(await made().locator('[data-made-wish="w-echo0000000"] [data-cost]').count(), 0);
	ok(
		await made().locator('[data-made-wish="w-alpha0000000"]').getByText('agreed').isVisible(),
		'the verdict word shows on the opened row'
	);
	await shot('made-cost');
});

test('each step of a row trail opens what it names, and Correct arms the write box', async () => {
	// alpha was opened by the tap above, and stays open while each trail is followed and Made is opened again
	const row = () => made().locator('[data-made-wish="w-alpha0000000"]');
	equal(
		(await row().getByRole('group', { name: 'Trace this work' }).innerText()).replace(/\s+/g, ' '),
		'letter 10-27 09:00 · wish “alpha happens” · code'
	);

	// one line: every step on the same row, the wish step shrinking with an ellipsis
	const tops = await row()
		.locator('.trail > *')
		.evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
	ok(Math.max(...tops) - Math.min(...tops) <= 6, 'the trail stays on one line: ' + tops);
	const correct = row().getByRole('button', { name: 'Correct' });
	equal(await correct.evaluate((e) => getComputedStyle(e).borderTopWidth), '1px');

	await row().locator('[data-trail="this"]').click();
	await B.page.locator('[data-sheet="alpha"] [data-item="wish.result:alpha"].highlight').waitFor();
	await B.page.locator('[data-sheet="alpha"] .home').click();
	await B.page.locator('[data-phone-place="made"]').click();

	await row().locator('[data-trail="wish"]').click();
	await B.page.locator('[data-sheet="alpha"] [data-wish="w-alpha0000000"].highlight').waitFor();
	await B.page.locator('[data-sheet="alpha"] .home').click();
	await B.page.locator('[data-phone-place="made"]').click();

	await row().locator('[data-trail="letter"]').click();
	await B.page.locator('[data-letter="letter:mine:100"].highlight').waitFor();
	await B.page.goBack();
	await B.page.locator('[data-phone-place="made"]').click();

	await row().getByRole('button', { name: 'Correct' }).click();
	// board-lens: Correct puts the box's dot on the delivery and pastes nothing (no id in the box)
	await B.page.waitForFunction(() => window.__board.armed === 'w-alpha0000000');
	await B.page.locator('#compose.about .about-x').waitFor();
	equal(await B.page.locator('#say').inputValue(), '');
	await shot('made-correct');
});
