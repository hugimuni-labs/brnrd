// At 390 px the overview opens on Yours, groups its calls, and opens the linked items.
// Work retains the thread tree, its filters, and its scroll when a sheet closes.
import { after, before, test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { open } from './harness.mjs';
import { join } from 'node:path';
import { at, fixture, reindex } from './fixture.mjs';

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
	parts.index.goals = [
		{
			id: 'growth',
			stands: 'First outreach prepared',
			next: '',
			now: '',
			stake: '',
			moved: new Date(Date.now() - 3 * 86400_000 - 60_000).toISOString()
		}
	];
	const parent = parts['thread/charlie'].wishes[0];
	parent.goal = 'growth';
	parts['thread/bravo'].wishes[0].goal = 'growth';
	const calls = parts['thread/inbox'].board.calls;
	const ask = calls.find((c) => c.kind === 'ask');
	ask.parent = parent.wish;
	ask.wish = 'w-grammar0000000';
	ask.rank = 1;
	// Bravo arrived before the ask. A person letter touched it after the ask arrived.
	calls.find((c) => c.wish === BRAVO).touched_at = at(16);
	parts['thread/charlie'].wishes.push({
		wish: ask.wish,
		parent: parent.wish,
		thread: 'charlie',
		line: ask.line,
		state: 'heard',
		stamps: []
	});
	const delta = parts['thread/delta'].wishes[0];
	calls.push({
		kind: 'ask',
		wish: delta.wish,
		line: 'Which account should run the pilot?',
		at: at(17),
		rank: 2
	});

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
	await B.page.locator('[data-phone-place="yours"]').waitFor();
});
after(() => B?.close());

const shot = async (name, height) => {
	if (process.env.BRNRD_BOARD_SHOTS) {
		await B.page.locator('.fixed.inset-0.z-100').waitFor({ state: 'detached' });
		const size = B.page.viewportSize();
		if (height) await B.page.setViewportSize({ ...size, height });
		await B.page.screenshot({ path: join(process.env.BRNRD_BOARD_SHOTS, name + '.png') });
		if (height) await B.page.setViewportSize(size);
	}
};

const box = (sel) => B.page.locator(sel).first().boundingBox();

test('the first screen holds the switch and the threads that still have work', async () => {
	const board = await box('#board');
	const pane = await box('#overview');
	equal(Math.round(pane.x), 0, 'the overview is the first screen, not the inbox');
	const sw = B.page.getByRole('navigation', { name: 'Board places' });
	const yours = sw.locator('[data-phone-place="yours"]');
	equal(await yours.getAttribute('aria-pressed'), 'true');
	equal(await B.page.locator('[data-focus-switch]').count(), 0);
	equal(await yours.locator('strong').innerText(), '3');
	const feed = B.page.locator('[aria-label="Yours"]');
	deepEqual(
		await feed.locator('article').evaluateAll((rows) => rows.map((row) => row.dataset.yoursWish)),
		['w-grammar0000000', BRAVO, 'w-delta0000000']
	);
	ok(await feed.getByText('No goal', { exact: true }).isVisible());
	ok(await feed.getByText('judge', { exact: true }).isVisible());
	const untouched = home();
	delete untouched['thread/inbox'].board.calls.find((c) => c.wish === BRAVO).touched_at;
	B.loom.set(reindex(untouched));
	await B.page.waitForFunction(
		(wish) => document.querySelector('[data-yours-wish]')?.getAttribute('data-yours-wish') === wish,
		BRAVO
	);
	B.loom.set(home());
	await B.page.waitForFunction(
		() =>
			document.querySelector('[data-yours-wish]')?.getAttribute('data-yours-wish') ===
			'w-grammar0000000'
	);
	// A letter of his from before the ask arrived is not a touch of the ask: bravo, which arrived first, leads.
	const earlier = home();
	const calls = earlier['thread/inbox'].board.calls;
	delete calls.find((c) => c.wish === BRAVO).touched_at;
	calls.find((c) => c.wish === 'w-grammar0000000').touched_at = '2026-10-01T00:00:00Z';
	B.loom.set(reindex(earlier));
	await B.page.waitForFunction(
		(wish) => document.querySelector('[data-yours-wish]')?.getAttribute('data-yours-wish') === wish,
		BRAVO
	);
	B.loom.set(home());
	await B.page.waitForFunction(
		() =>
			document.querySelector('[data-yours-wish]')?.getAttribute('data-yours-wish') ===
			'w-grammar0000000'
	);
	const sort = feed.getByRole('button', { name: 'oldest first' });
	await sort.click();
	deepEqual(
		await feed.locator('article').evaluateAll((rows) => rows.map((row) => row.dataset.yoursWish)),
		[BRAVO, 'w-grammar0000000', 'w-delta0000000']
	);
	await sw.locator('[data-phone-place="work"]').click();
	await yours.click();
	ok(await sort.isVisible(), 'returning to Yours starts with oldest first');

	await shot('yours', 1040);
	await feed.locator('[data-phone-goal="growth"]').click();
	equal(await feed.locator('article').count(), 2);
	equal(await yours.locator('strong').innerText(), '2');
	await shot('goal-picked');
	await feed.getByRole('button', { name: 'Clear goal · growth' }).click();
	equal(await feed.locator('article').count(), 3);
	await sw.locator('[data-phone-place="made"]').click();
	ok(await B.page.locator('[aria-label="Made"] article').first().isVisible());
	await shot('made');
	await yours.click();
	const grammar = feed.locator('[data-yours-wish="w-grammar0000000"]');
	await grammar.getByRole('button', { name: 'Not now' }).click();
	equal(await grammar.count(), 0);
	await feed.getByRole('button', { name: 'Show deferred asks' }).click();
	await grammar.getByRole('button', { name: 'ask', exact: true }).click();
	const item = B.page.locator(
		'[data-sheet="charlie"] [data-item="w-grammar0000000:ask"].highlight'
	);
	await item.locator('svg[data-kind="ask"][data-state="open"]').waitFor();
	const sheet = B.page.locator('[data-sheet="charlie"]');
	await sheet.locator('.outline-children .lg-fold:not(.open)').first().click();
	await sheet.locator('svg[data-kind="letter"]').first().waitFor();
	await shot('item');
	await sheet.locator('.home').click();
	await B.page.waitForFunction(() => !window.__board.sheet);
	await sw.locator('[data-phone-place="work"]').click();
	await shot('work');
	const bottom = Math.min(board.y + board.height, (await box('#compose')).y);
	for (const sel of ['#filters', '#rail', '#tabs', 'nav[aria-label="Work views"]'])
		equal(await B.page.locator(sel).isVisible(), false, `${sel} is off the first screen`);
	ok(pane.y < 120, `the overview starts at ${pane.y}, under the header`);
	ok((await box('#overview .phone-places')).y + 1 < bottom);
	ok((await box('#overview [data-work-tree]')).y + 1 < bottom);
	const rows = B.page.locator('#overview [data-work-tree] [data-thread]');
	let shown = 0;
	for (let i = 0; i < (await rows.count()); i++) {
		const r = await rows.nth(i).boundingBox();
		if (r && r.y + r.height <= bottom) shown++;
	}
	ok(shown >= 4, `${shown} thread lines on the first screen`);
	deepEqual(await rows.evaluateAll((els) => els.map((el) => el.dataset.thread)), [
		'charlie',
		'alpha',
		'delta',
		'echo'
	]);
	equal(await B.page.locator('#overview [data-thread="bravo"]').count(), 0);
	equal(await B.page.locator('#overview [data-thread="golf"]').count(), 0);
	equal(await B.page.locator('#overview [data-thread="foxtrot"]').count(), 0);
});

test('a thread with an ask carries the mark, and its tag opens the thread', async () => {
	const charlie = B.page.locator('#overview [data-thread="charlie"]');
	equal(await charlie.locator('[data-ask] svg').getAttribute('data-kind'), 'ask');
	equal(await B.page.locator('#overview [data-thread="bravo"]').count(), 0);
	await charlie.locator('.chip').click();
	await B.page.waitForSelector('[data-column="charlie"]');
	await B.page.locator('[data-column="charlie"] .home').click();
});

test('returning from the highlighted wish lands on the same scroll of the overview', async () => {
	await B.page.setViewportSize({ width: 390, height: 360 });
	const pane = B.page.locator('#overview .messages');
	await pane.evaluate((p) => (p.scrollTop = 60));
	const y = await pane.evaluate((p) => p.scrollTop);
	ok(y > 0, 'the overview scrolls in a short window');
	// a tap, not Playwright's click, which scrolls the mark into view first and so moves the pane itself
	await B.page.locator('#overview [data-thread="delta"] .chip').evaluate((e) => e.click());
	await B.page.waitForSelector('[data-column="delta"]');
	await B.page
		.locator(`[data-column="${await B.page.evaluate(() => window.__board.opened)}"] .home`)
		.click();
	await B.page.waitForTimeout(200);
	equal(await pane.evaluate((p) => p.scrollTop), y);
	await B.page.setViewportSize({ width: 390, height: 844 });
});

const x = () => B.page.evaluate(() => document.querySelector('#board').scrollLeft);
const until = (fn, arg) => B.page.waitForFunction(fn, arg, { timeout: 5000 });

test('a thread tag rolls the thread up over the tree; the switch stays, and ‹ or back closes it', async () => {
	await B.page.setViewportSize({ width: 390, height: 360 });
	const pane = B.page.locator('#overview .messages');
	await pane.evaluate((p) => (p.scrollTop = 60));
	const y = await pane.evaluate((p) => p.scrollTop);
	ok(y > 0, 'the overview scrolls in a short window');
	const last = B.page.locator('#overview [data-work-tree] [data-thread]').last();
	const id = await last.getAttribute('data-thread');
	for (const back of ['tap', 'browser']) {
		// a tap, not Playwright's click, which would scroll the name into view and so move the pane
		await last.locator('.chip').evaluate((e) => e.click());
		await until((id) => window.__board.sheet === id, id);
		equal(await x(), 0, `${back}: the row stays, the thread is a sheet over it`);
		const sw = await B.page.locator('#overview .phone-places').boundingBox();
		const sheet = await B.page.locator(`[data-sheet="${id}"]`).boundingBox();
		ok(sw && sheet && sw.y + sw.height <= sheet.y + 2, `${back}: the switch stays above the sheet`);
		const arrow = B.page.locator(`[data-column="${id}"] h2 .home`);
		ok(await arrow.isVisible(), 'the column heading has its way back');
		const landed = B.page.evaluate(
			() =>
				new Promise((done) =>
					addEventListener(
						'popstate',
						() =>
							requestAnimationFrame(() => requestAnimationFrame(() => done(window.__board.sheet))),
						{ once: true }
					)
				)
		);
		if (back === 'tap') await arrow.click();
		else await B.page.goBack();
		equal(await landed, null, `${back}: the sheet is gone`);
		equal(await x(), 0, `${back}: the overview is the screen again`);
		equal(await pane.evaluate((p) => p.scrollTop), y, `${back}: at the same scroll`);
	}
	await B.page.setViewportSize({ width: 390, height: 844 });
});

test('quiet and settled columns still open from the filter set', async () => {
	await B.page.locator('#overview .ov-fold-line').click();
	const press = (name) => B.page.locator('#overview .ov-filters button', { hasText: name }).click();
	await press('Quiet');
	await B.page.waitForSelector('[data-column="foxtrot"]');
	await press('Settled');
	await B.page.locator('#overview .ov-fold [data-thread="~settled"] .chip').click();
	await until(() => {
		const s = document.querySelector('[data-column="~settled"]');
		return s && Math.abs(s.getBoundingClientRect().x) < 2;
	});
	await B.page.locator('[data-column="~settled"] h2 .home').click();
	await until(() => document.querySelector('#board').scrollLeft < 2);
	await press('Quiet');
	await press('Settled');
	await B.page.waitForSelector('[data-column="foxtrot"]', { state: 'detached' });
	equal(await B.page.locator('[data-column="~settled"]').count(), 0);
});

test('at 900 wide the overview and the one thread it opened stand side by side, the thread whole', async () => {
	await B.page.setViewportSize({ width: 900, height: 800 });
	for (const id of ['#filters', '#rail', '#tabs'])
		equal(await B.page.locator(id).isVisible(), false, `${id} is off a desktop`);
	await B.page.locator('#overview [data-thread="alpha"] .chip').click();
	await B.page.locator('[data-column="alpha"]').waitFor();
	equal(await B.page.locator('[data-column="alpha"] h2 .home').isVisible(), false);
	ok(
		await B.page
			.locator('#overview [data-thread="alpha"]')
			.evaluate((li) => li.classList.contains('opened')),
		'its line is marked as the one opened'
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
