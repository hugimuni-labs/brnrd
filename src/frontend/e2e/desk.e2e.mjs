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
	match(await desk.locator('.desk-h').innerText(), /what waits for you/);
	const cards = await desk
		.locator('.call')
		.evaluateAll((cs) => cs.map((c) => [c.dataset.wish, c.querySelector('.k').textContent]));
	deepEqual(cards, [
		['w-charlie0000000', 'asks you'],
		['w-bravo0000000', 'verdict']
	]);
	ok(await desk.locator('.call[data-wish="w-charlie0000000"] [data-act="done"]').isVisible());
	ok(await desk.locator('.call[data-wish="w-bravo0000000"] [data-act="agree"]').isVisible());
	ok(await desk.locator('.call[data-wish="w-bravo0000000"] [data-act="correct"]').isVisible());
	equal(await visible('#board .column[data-column]'), 0, 'no thread column beside the desk');
	match(await B.page.locator('#waits').innerText(), /needs you 1 · ready to judge 1/);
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

test('a delivery on the desk is one line until a tap opens its detail; an ask stands open', async () => {
	const desk = B.page.locator('#desk');
	const v = desk.locator('.call[data-wish="w-bravo0000000"]');
	const box = await v.boundingBox();
	ok(box.height < 40, `one line: ${box.height}px`);
	equal(await v.locator('.more').count(), 0);
	ok(
		await desk.locator('.call[data-wish="w-charlie0000000"] .more').isVisible(),
		'the ask shows its detail'
	);
	await v.locator('.q').click();
	ok(await v.locator('.more').isVisible(), 'a tap opens the detail');
	await v.locator('.q').click();
	equal(await v.locator('.more').count(), 0, 'and folds it back');
});

test('a name shows its thread in the middle; the counts bring the desk back', async () => {
	await B.page.locator('#overview li[data-thread="alpha"] .ov-name').click();
	await B.page.locator('[data-column="alpha"]').waitFor();
	equal(await visible('#desk'), 0);
	equal(await visible('#board .column[data-column]'), 1);
	await B.page.locator('#waits').click();
	await B.page.locator('#desk').waitFor();
	equal(await visible('#board .column[data-column]'), 0);
});

test('a picked thread is its wishes, its letters folded under each until a tap', async () => {
	await B.page.locator('#overview li[data-thread="alpha"] .ov-name').click();
	const col = B.page.locator('[data-column="alpha"]');
	await col.locator('.lg-row').first().waitFor();
	equal(await col.locator('.letter').count(), 0, 'no letter stands until its fold opens');
	const fold = col.locator('.lg-fold').first();
	match(await fold.innerText(), /^▸ its · \d+ letters?$/);
	await fold.click();
	ok((await col.locator('.lg-letters .letter').count()) > 0, 'the fold opens to its letters');
	// a log, not a chat: his letters and the resident's start at one left edge, the side told by the edge's colour
	const edges = await col
		.locator('.lg-letters .letter')
		.evaluateAll((ls) =>
			ls.map((l) => [
				Math.round(l.getBoundingClientRect().left),
				getComputedStyle(l).borderLeftWidth
			])
		);
	equal(
		new Set(edges.map((e) => e[0])).size,
		1,
		`every folded letter starts at the left edge: ${JSON.stringify(edges)}`
	);
	ok(
		edges.every((e) => e[1] === '3px'),
		'every folded letter keeps its left edge'
	);
	await fold.click();
	equal(await col.locator('.letter').count(), 0);
	await B.page.locator('#waits').click();
	await B.page.locator('#desk').waitFor();
});

test('a goal is picked like a name: its standing, then its wishes in the row marks', async () => {
	await B.page.locator('#overview .ov-goal[data-goal="growth"]').click();
	const desk = B.page.locator('#desk');
	await desk.locator('.desk-goal').waitFor();
	match(await desk.locator('.desk-h').innerText(), /growth/);
	match(await desk.locator('.desk-goal').innerText(), /a list/);
	const marks = await desk
		.locator('.desk-wishes li[data-goal-wish] .desk-mark')
		.evaluateAll((ms) => ms.map((m) => m.dataset.mark));
	ok(marks.includes('asked'), 'charlie’s asked wish wears ●');
	ok(await desk.locator('.call[data-wish="w-charlie0000000"]').isVisible(), 'its ask answerable');
	ok(await B.page.locator('#overview .ov-goal.opened').isVisible(), 'the goal is marked as picked');
	await B.page.locator('#waits').click();
});

test('a name with several wishes wears one mark, its most pressing', async () => {
	const top = B.page.locator('#overview li[data-thread="alpha"] .ov-top');
	equal(await top.getAttribute('data-mark'), 'open');
	equal(await visible('#overview li[data-thread="alpha"] [data-row-wish]'), 0);
});

test('agree on the desk sends his verdict and the card closes', async () => {
	await B.page.locator('#desk .call[data-wish="w-bravo0000000"] [data-act="agree"]').click();
	await B.page.locator('#desk .call.shut[data-wish="w-bravo0000000"]').waitFor();
	deepEqual(B.errors, []);
});

test('answering the last call keeps the desk up until he picks something else', async () => {
	await B.page.locator('#desk .call[data-wish="w-charlie0000000"] [data-act="done"]').click();
	await B.page.locator('#desk .call.shut[data-wish="w-charlie0000000"]').waitFor();
	match(await B.page.locator('#waits').innerText(), /needs you 0 · ready to judge 0/);
	equal(await visible('#desk'), 1, 'the desk stays with its shut cards');
	equal(await visible('#board .column[data-column]'), 0, 'the inbox does not take the middle');
	await B.page.locator('#overview li[data-thread="alpha"] .ov-name').click();
	await B.page.locator('[data-column="alpha"]').waitFor();
	await B.page.locator('#waits').click();
	await B.page.locator('.stream').waitFor();
	equal(
		await visible('#desk'),
		0,
		'with nothing waiting and the desk let go, the stream stands in'
	);
	equal(await visible('#board .column[data-column]'), 0, 'no thread column beside the stream');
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
	await B.page.waitForSelector(`#bead.on .bd.me[data-bead="${ref}"]`);
	await B.page.evaluate(() => window.__board.closeBead());
	await stream.locator('[data-band="alpha"] .st-name').click();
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
