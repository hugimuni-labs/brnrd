// The desktop's middle (self threads/board-focus design.md, the desktop): with nothing picked it is what waits for him,
// answerable where it stands; a goal on the left is picked like a name and shows its wishes; a name shows its thread;
// the counts in the top bar bring the desk back. A phone never shows the desk.
import { after, before, test } from 'node:test';
import { deepEqual, equal, match, ok } from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const home = () => {
	const parts = fixture();
	const rows = {
		alpha: [
			['w-alpha0000000', 'agreed'],
			['w-alphaassumed', 'open']
		],
		bravo: [['w-bravo0000000', 'due']],
		charlie: [['w-charlie0000000', 'asked']]
	};
	for (const t of parts.index.threads) if (rows[t.id]) t.row = rows[t.id];
	parts.index.goals = [
		{ id: 'growth', stands: 'no pipeline yet', next: 'a route', now: 'a list', stake: 'users' }
	];
	for (const w of parts['thread/charlie'].wishes) w.goal = 'growth';
	// the ask serves alpha's assumed wish: the desk says so under the question
	for (const c of parts['thread/inbox'].board.calls)
		if (c.wish === 'w-charlie0000000') c.parent = 'w-alphaassumed';
	return reindex(parts);
};

let B;
before(async () => {
	B = await open({ parts: home(), viewport: { width: 1200, height: 871 }, opened: null });
});
after(() => B?.close());

const visible = (sel) =>
	B.page.$$eval(sel, (es) => es.filter((e) => e.getBoundingClientRect().width > 0).length);

test('with nothing picked the middle is what waits: the ask and the delivery, each answerable in place', async () => {
	const desk = B.page.locator('#desk');
	await desk.waitFor();
	match(await desk.locator('.desk-h').innerText(), /waits for you/);
	const cards = await desk
		.locator('.call')
		.evaluateAll((cs) => cs.map((c) => [c.dataset.wish, c.dataset.kind]));
	deepEqual(cards, [
		['w-charlie0000000', 'ask'],
		['w-bravo0000000', 'verdict']
	]);
	ok(await desk.locator('.call[data-wish="w-charlie0000000"] [data-act="done"]').isVisible());
	ok(await desk.locator('.call[data-wish="w-bravo0000000"] [data-act="agree"]').isVisible());
	ok(await desk.locator('.call[data-wish="w-bravo0000000"] [data-act="correct"]').isVisible());
	equal(
		await visible('#board > .slot.opened .column[data-column]'),
		0,
		'no thread column beside the desk'
	);
	equal(
		await visible('#board > .slot.conv .column[data-column="inbox"]'),
		1,
		'the conversation column stands'
	);
	match(await B.page.locator('#waits').innerText(), /asks 1 · to judge 1/);
	equal(await B.page.locator('#rail').count(), 0, 'the strand rail is gone');
});

test('an ask on the desk says the wish it serves; a verdict carries no such line', async () => {
	const desk = B.page.locator('#desk');
	equal(
		await desk.locator('.call[data-wish="w-charlie0000000"] .desk-serves').innerText(),
		'for: alpha keeps its tests green'
	);
	equal(await desk.locator('.call[data-wish="w-bravo0000000"] .desk-serves').count(), 0);
});

test('a delivery on the desk opens its delivery row in the thread', async () => {
	const v = B.page.locator('#desk .call[data-wish="w-bravo0000000"]');
	// The body, not a button. CallCard has no .q; onOpen is openCall.
	await v.locator('.sentence').click();
	await B.page
		.locator('[data-column="bravo"] [data-item="w-bravo0000000:delivery"].highlight')
		.waitFor();
	await B.page.locator('#waits').click();
});

test('a name shows its thread in the middle; the counts bring the desk back', async () => {
	await B.page.locator('#overview [data-thread="alpha"] .chip').click();
	await B.page.locator('[data-column="alpha"]').waitFor();
	equal(await visible('#desk'), 0);
	equal(await visible('#board > .slot.opened .column[data-column]'), 1);
	equal(
		await visible('#board > .slot.conv .column[data-column="inbox"]'),
		1,
		'the conversation column stands'
	);
	await B.page.locator('#waits').click();
	await B.page.locator('#desk').waitFor();
	equal(await visible('#board > .slot.opened .column[data-column]'), 0);
	equal(
		await visible('#board > .slot.conv .column[data-column="inbox"]'),
		1,
		'the conversation column stands'
	);
});

test('a picked thread is its wishes, its letters folded under each until a tap', async () => {
	await B.page.locator('#overview [data-thread="alpha"] .chip').click();
	const col = B.page.locator('[data-column="alpha"]');
	const head = col.locator('.outline-head').filter({ hasText: 'alpha happens' });
	await head.waitFor();
	equal(await col.locator('.letter').count(), 0);
	await head.click();
	const fold = col.locator('.lg-fold').first();
	match(await fold.innerText(), /\d+ letters? ▸$/);
	await fold.click();
	ok((await col.locator('.lg-letters .letter').count()) > 0);
	await fold.click();
	equal(await col.locator('.letter').count(), 0);
	await B.page.locator('#waits').click();
	await B.page.locator('#desk').waitFor();
});

test('a goal is picked like a name: its standing, then its wishes in the row marks', async () => {
	await B.page.locator('#overview [data-goal="growth"]').click();
	const desk = B.page.locator('#desk');
	await desk.locator('.desk-goal').waitFor();
	match(await desk.locator('.desk-h').innerText(), /growth/);
	match(await desk.locator('.desk-goal').innerText(), /a list/);
	const marks = await desk
		.locator('.desk-wishes li[data-goal-wish] .desk-mark')
		.evaluateAll((ms) => ms.map((m) => m.dataset.mark));
	ok(marks.includes('asked'), 'charlie’s asked wish wears ●');
	ok(await desk.locator('.call[data-wish="w-charlie0000000"]').isVisible(), 'its ask answerable');
	ok(
		await B.page.locator('#overview [data-goal="growth"].opened').isVisible(),
		'the goal is marked as picked'
	);
	await B.page.locator('#waits').click();
});

test('a thread is one line, however many wishes it carries', async () => {
	equal(await B.page.locator('#overview [data-thread="alpha"]').count(), 1);
	equal(await B.page.locator('#overview [data-thread="alpha"] .chip').innerText(), 'alpha');
});

test('agree on the desk sends his verdict and the card closes', async () => {
	await B.page.locator('#desk .call[data-wish="w-bravo0000000"] [data-act="agree"]').click();
	await B.page.locator('#desk .call.shut[data-wish="w-bravo0000000"]').waitFor();
	deepEqual(B.errors, []);
});

test('answering the last call keeps the desk up until he picks something else', async () => {
	await B.page.locator('#desk .call[data-wish="w-charlie0000000"] [data-act="done"]').click();
	await B.page.locator('#desk .call.shut[data-wish="w-charlie0000000"]').waitFor();
	match(await B.page.locator('#waits').innerText(), /asks 0 · to judge 0/);
	equal(await visible('#desk'), 1, 'the desk stays with its shut cards');
	equal(
		await visible('#board > .slot.opened .column[data-column]'),
		0,
		'the inbox does not take the middle'
	);
	equal(
		await visible('#board > .slot.conv .column[data-column="inbox"]'),
		1,
		'the conversation column stands'
	);
	await B.page.locator('#overview [data-thread="alpha"] .chip').click();
	await B.page.locator('[data-column="alpha"]').waitFor();
	await B.page.locator('#waits').click();
	await B.page.locator('.stream').waitFor();
	equal(
		await visible('#desk'),
		0,
		'with nothing waiting and the desk let go, the stream stands in'
	);
	equal(
		await visible('#board > .slot.opened .column[data-column]'),
		0,
		'no thread column beside the stream'
	);
	equal(
		await visible('#board > .slot.conv .column[data-column="inbox"]'),
		1,
		'the conversation column stands'
	);
	deepEqual(B.errors, []);
});

test('the stream is the last day of the board, each thread a band; a name opens it, a mark opens its item', async () => {
	const stream = B.page.locator('.stream');
	const bands = await stream
		.locator('[data-band]')
		.evaluateAll((ls) => ls.map((l) => l.dataset.band));
	ok(bands.includes('inbox') && bands.includes('alpha'), bands.join());
	equal(new Set(bands).size, bands.length, 'one band per thread');
	ok((await stream.locator('.st-axis span').count()) >= 3, 'the time line is labelled');
	// every mark sits on its band's line, inside it
	const out = await stream.locator('.st-mark').evaluateAll(
		(ms) =>
			ms.filter((m) => {
				const l = m.closest('.st-line').getBoundingClientRect(),
					r = m.getBoundingClientRect();
				const c = (r.left + r.right) / 2;
				return c < l.left - 1 || c > l.right + 1;
			}).length
	);
	equal(out, 0);
	const wish = stream.locator('[data-band="alpha"] .st-mark.born').first();
	const ref = await wish.getAttribute('data-ref');
	await wish.click();
	await B.page.waitForSelector(`[data-column="alpha"] [data-wish="${ref}"].highlight`);
	await B.page.locator('[data-column="alpha"]').waitFor();
	equal(await visible('.stream'), 0, 'a picked name replaces the stream');
	deepEqual(B.errors, []);
});

test('a phone never shows the desk', async () => {
	await B.page.setViewportSize({ width: 390, height: 844 });
	equal(await visible('#desk'), 0);
	equal(await visible('#waits'), 0);
	await B.page.setViewportSize({ width: 1200, height: 871 });
});
