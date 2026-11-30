// The overview (self threads/board-focus design.md, distance one) on a phone: the first screen holds the counts, the
// resident's line and at least four thread rows; a row marks an asked wish with the ask and a delivery due with the delivery; a mark opens that
// wish as an item, and closing it lands on the same scroll; a row name leaves for its column and ‹ or back returns;
// the folded line opens the filters; between 800 and 1070 px only the overview is pinned; the activity line opens.
import { after, before, test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const CHARLIE = 'w-charlie0000000',
	BRAVO = 'w-bravo0000000';

const home = () => {
	const parts = fixture();
	// the rows board.py wish_rows writes: what waits on the person, newest on the right
	const rows = {
		alpha: [
			['w-alpha0000000', 'agreed'],
			['w-alphaassumed', 'open']
		],
		bravo: [[BRAVO, 'due']],
		charlie: [[CHARLIE, 'asked']],
		delta: [['w-delta0000000', 'open']],
		echo: [['w-echo0000000', 'open']],
		foxtrot: [['w-foxtrot0000000', 'agreed']]
	};
	for (const t of parts.index.threads) if (rows[t.id]) t.row = rows[t.id];
	parts.index.goals = [{ id: 'growth', stands: '', next: '', now: '', stake: '', asks: [{}] }];
	parts.index.activity = [
		{
			at: '2026-10-27T09:20:00Z',
			kind: 'delivered',
			wish: BRAVO,
			thread: 'bravo',
			line: 'bravo happened'
		},
		{ at: '2026-10-27T09:10:00Z', kind: 'merged', thread: 'alpha', line: 'brnrd#7' }
	];
	return reindex(parts);
};

let B;
before(async () => {
	B = await open({ parts: home(), viewport: { width: 390, height: 844 } });
	await B.page.waitForSelector('#overview .ov-rows li[data-thread="echo"]');
});
after(() => B?.close());

const box = (sel) => B.page.locator(sel).first().boundingBox();

test('the first screen holds the counts, the resident line and four thread rows', async () => {
	const board = await box('#board');
	const pane = await box('#overview');
	equal(Math.round(pane.x), 0, 'the overview is the first screen, not the inbox');
	const sw = B.page.locator('#overview [data-focus-switch]');
	equal(await sw.locator('[data-place="asks"]').getAttribute('data-count'), '1');
	equal(await sw.locator('[data-place="judge"]').getAttribute('data-count'), '1');
	ok(/asks/.test(await sw.innerText()) && /to judge/.test(await sw.innerText()));
	// the first screen ends where the composer starts; the work-view buttons, the six tiles, the rail and the tabs
	// are off it on a phone
	const bottom = Math.min(board.y + board.height, (await box('#compose')).y);
	for (const sel of ['#filters', '#rail', '#tabs', 'nav[aria-label="Work views"]'])
		equal(await B.page.locator(sel).isVisible(), false, `${sel} is off the first screen`);
	ok(pane.y < 120, `the overview starts at ${pane.y}, under the header and the resident line`);
	ok((await box('#overview [data-focus-switch]')).y + 1 < bottom);
	ok((await box('#overview .ov-seat')).y + 1 < bottom);
	const rows = B.page.locator('#overview .ov-rows li');
	let shown = 0;
	for (let i = 0; i < (await rows.count()); i++) {
		const r = await rows.nth(i).boundingBox();
		if (r && r.y + r.height <= bottom) shown++;
	}
	ok(shown >= 4, `${shown} thread rows on the first screen`);
	const goal = B.page.locator('#overview .ov-goal[data-goal="growth"]');
	equal((await goal.innerText()).replace(/\s+/g, ' ').trim(), 'growth 1 0');
	deepEqual(await goal.locator('svg.mark').evaluateAll((ms) => ms.map((m) => m.dataset.kind)), [
		'goal',
		'ask',
		'move'
	]);
	equal(
		await B.page.locator('#overview li[data-thread="golf"]').count(),
		0,
		'a settled thread has no row'
	);
	equal(
		await B.page.locator('#overview li[data-thread="inbox"]').count(),
		1,
		'the inbox has its row'
	);
});

test('an asked wish shows the ask, a delivery due shows the delivery, and a mark opens that wish', async () => {
	const asked = B.page.locator(`#overview li[data-thread="charlie"] [data-row-wish="${CHARLIE}"]`);
	equal(await asked.locator('svg.mark').getAttribute('data-kind'), 'ask');
	equal(await asked.getAttribute('data-mark'), 'asked');
	const due = B.page.locator(`#overview li[data-thread="bravo"] [data-row-wish="${BRAVO}"]`);
	equal(await due.locator('svg.mark').getAttribute('data-kind'), 'delivery');
	equal(
		await B.page
			.locator('#overview li[data-thread="alpha"] .ov-marks [data-mark] svg.mark')
			.first()
			.getAttribute('aria-label'),
		'verdict · agreed'
	);
	await asked.click();
	await B.page.waitForSelector(`[data-column="charlie"] [data-item="${CHARLIE}:ask"].highlight`);
	await B.page
		.locator(`[data-column="${await B.page.evaluate(() => window.__board.opened)}"] .home`)
		.click();
});

test('returning from the highlighted wish lands on the same scroll of the overview', async () => {
	await B.page.setViewportSize({ width: 390, height: 360 });
	const pane = B.page.locator('#overview .messages');
	await pane.evaluate((p) => (p.scrollTop = 60));
	const y = await pane.evaluate((p) => p.scrollTop);
	ok(y > 0, 'the overview scrolls in a short window');
	// a tap, not Playwright's click, which scrolls the mark into view first and so moves the pane itself
	await B.page.locator(`#overview [data-row-wish="${BRAVO}"]`).evaluate((e) => e.click());
	await B.page.waitForSelector(`[data-column="bravo"] [data-item="${BRAVO}:delivery"].highlight`);
	await B.page
		.locator(`[data-column="${await B.page.evaluate(() => window.__board.opened)}"] .home`)
		.click();
	await B.page.waitForTimeout(200);
	equal(await pane.evaluate((p) => p.scrollTop), y);
	await B.page.setViewportSize({ width: 390, height: 844 });
});

const x = () => B.page.evaluate(() => document.querySelector('#board').scrollLeft);
const until = (fn, arg) => B.page.waitForFunction(fn, arg, { timeout: 5000 });

test('a row far down leaves for its column; one tap on ‹ returns at the same scroll, and so does back', async () => {
	await B.page.setViewportSize({ width: 390, height: 360 });
	const pane = B.page.locator('#overview .messages');
	await pane.evaluate((p) => (p.scrollTop = 60));
	const y = await pane.evaluate((p) => p.scrollTop);
	ok(y > 0, 'the overview scrolls in a short window');
	const last = B.page.locator('#overview .ov-rows li').last();
	const id = await last.getAttribute('data-thread');
	const far = await B.page.evaluate(
		(id) => document.querySelector(`[data-column="${CSS.escape(id)}"]`).offsetLeft,
		id
	);
	ok(far >= 390 * 4, `${id} is at least four screens along (${far})`);
	for (const back of ['tap', 'browser']) {
		// a tap, not Playwright's click, which would scroll the name into view and so move the pane
		await last.locator('.ov-name').evaluate((e) => e.click());
		await until((far) => document.querySelector('#board').scrollLeft >= far - 2, far);
		const arrow = B.page.locator(`[data-column="${id}"] h2 .home`);
		ok(await arrow.isVisible(), 'the column heading has its way back');
		// from this far out the way back jumps: two frames after the history moves, the overview is the screen
		const landed = B.page.evaluate(
			() =>
				new Promise((done) =>
					addEventListener(
						'popstate',
						() =>
							requestAnimationFrame(() =>
								requestAnimationFrame(() => done(document.querySelector('#board').scrollLeft))
							),
						{ once: true }
					)
				)
		);
		if (back === 'tap') await arrow.evaluate((e) => e.click());
		else await B.page.goBack();
		equal(await landed, 0, `${back}: the overview within a frame, not a glide across ${far}px`);
		await until(() => document.querySelector('#board').scrollLeft === 0);
		equal(await x(), 0, `${back}: the overview is the screen again`);
		equal(await pane.evaluate((p) => p.scrollTop), y, `${back}: at the same scroll`);
	}
	await B.page.setViewportSize({ width: 390, height: 844 });
});

test('the folded line counts the threads the filters leave out, and opens the same filters', async () => {
	const line = B.page.locator('#overview .ov-fold-line');
	ok(await line.isVisible(), 'the line is under the rows on a phone');
	equal(await line.getAttribute('aria-expanded'), 'false');
	ok((await line.innerText()).startsWith('Quiet 1 · Settled 2 not shown'), await line.innerText());
	equal(await B.page.locator('#overview .ov-filters').count(), 0, 'closed until tapped');
	await line.click();
	equal(await B.page.locator('#overview .ov-filters button').count(), 6);
	const quiet = B.page.locator('#overview .ov-filters [data-state="quiet"]');
	equal(await quiet.getAttribute('aria-pressed'), 'false');
	await quiet.click();
	await B.page.waitForSelector('#overview li[data-thread="foxtrot"]');
	await B.page.locator('#overview .ov-filters [data-state="settled"]').click();
	const stack = B.page.locator('#overview li[data-thread="~settled"] .ov-name');
	equal(await stack.innerText(), 'Settled 2');
	await stack.click();
	await until(() => {
		const s = document.querySelector('[data-column="~settled"]');
		return s && Math.abs(s.getBoundingClientRect().x) < 2;
	});
	await B.page.locator('[data-column="~settled"] h2 .home').click();
	await until(() => document.querySelector('#board').scrollLeft < 2);
	ok((await line.innerText()).startsWith('every thread shown'), await line.innerText());
	// put the defaults back for the tests after this one
	await B.page.locator('#overview .ov-filters [data-state="quiet"]').click();
	await B.page.locator('#overview .ov-filters [data-state="settled"]').click();
	await line.click();
	equal(await B.page.locator('#overview li[data-thread="~settled"]').count(), 0);
});

test('at 900 wide the overview and the one thread it opened stand side by side, the thread whole', async () => {
	await B.page.setViewportSize({ width: 900, height: 800 });
	// one design: the folded filter line, not the tiles, and no tiles, rail or tab strip above
	equal(await B.page.locator('#overview .ov-fold').isVisible(), true, 'the filter line stays');
	for (const id of ['#filters', '#rail', '#tabs'])
		equal(await B.page.locator(id).isVisible(), false, `${id} is off a desktop`);
	await B.page.locator('#overview li[data-thread="alpha"] .ov-name').click();
	await B.page.locator('[data-column="alpha"]').waitFor();
	equal(await B.page.locator('[data-column="alpha"] h2 .home').isVisible(), false);
	ok(
		await B.page
			.locator('#overview li[data-thread="alpha"]')
			.evaluate((li) => li.classList.contains('opened')),
		'its row is marked as the one opened'
	);
	const seen = await B.page.evaluate(() => {
		const ov = document.querySelector('#overview').getBoundingClientRect();
		const col = document.querySelector('[data-column="alpha"]');
		const r = col.getBoundingClientRect();
		const mid = r.y + r.height / 2;
		const at = (px) => col.contains(document.elementFromPoint(px, mid));
		const shown = [...document.querySelectorAll('#board .column')].filter((c) => c.offsetParent);
		return {
			ov: ov.right,
			left: r.x,
			right: r.right,
			both: at(r.x + 4) && at(r.right - 4),
			shown: shown.length
		};
	});
	ok(seen.left >= seen.ov - 1, `alpha starts after the overview: ${JSON.stringify(seen)}`);
	ok(seen.right <= 900, `the column ends at ${seen.right}`);
	ok(seen.both, `alpha is whole: ${JSON.stringify(seen)}`);
	equal(seen.shown, 1, 'one thread column beside the overview');
	await B.page.setViewportSize({ width: 390, height: 844 });
	await B.page.evaluate(() => (document.querySelector('#board').scrollLeft = 0));
});

test('the activity line is the newest event, and ▴ opens the list', async () => {
	const line = B.page.locator('#activity .act-line');
	ok((await line.innerText()).includes('09:20 delivery · bravo · bravo happened'));
	await B.page.getByRole('button', { name: 'open the activity list' }).click();
	equal(await B.page.locator('#activity ol li').count(), 2);
	await B.page.getByRole('button', { name: 'close the activity list' }).click();
	equal(await B.page.locator('#activity ol').count(), 0);
	equal(B.errors.length, 0, B.errors.join('\n'));
});
