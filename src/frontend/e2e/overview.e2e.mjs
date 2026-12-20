// At 390 px the overview opens on Yours, groups its calls, and opens the linked items.
// Work returns to the same scroll when a sheet closes. The desktop shows the same places, and keeps its activity line.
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
	await B.page.waitForFunction(() => document.getElementById('board').scrollLeft === 0);
	const board = await box('#board');
	const pane = await box('#overview');
	equal(Math.round(pane.x), 0, 'the overview is the first screen, not the inbox');
	const sw = B.page.getByRole('navigation', { name: 'Board places' });
	const yours = sw.locator('[data-phone-place="yours"]');
	equal(await yours.getAttribute('aria-pressed'), 'true');
	equal(await B.page.locator('[data-focus-switch]').count(), 0);
	equal(await yours.locator('strong').innerText(), '3');
	const feed = B.page.locator('#overview .messages[aria-label="Yours"]');
	const order = () =>
		feed.locator('article').evaluateAll((rows) => rows.map((row) => row.dataset.yoursWish));
	const grammarId = 'w-grammar0000000';
	const deltaId = 'w-delta0000000';
	// Questions come first within a topic, above the work awaiting a verdict.
	deepEqual(await order(), [grammarId, BRAVO, deltaId]);
	deepEqual(await feed.locator('h4').allTextContents(), [
		'Things only you have',
		'Work to judge',
		'Things only you have'
	]);
	ok(await feed.getByText('No goal', { exact: true }).isVisible());
	ok(await feed.getByText('judge', { exact: true }).isVisible());
	const sameTopic = home();
	sameTopic['thread/delta'].wishes[0].goal = 'growth';
	const delta = sameTopic['thread/inbox'].board.calls.find((c) => c.wish === deltaId);
	delta.touched_at = '2026-10-01T00:00:00Z'; // Before it arrived, so this does not change its age.
	B.loom.set(reindex(sameTopic));
	await feed.getByText('No goal', { exact: true }).waitFor({ state: 'detached' });
	deepEqual(await order(), [deltaId, grammarId, BRAVO]);
	const sort = feed.getByRole('button', { name: 'newest first' });
	await sort.click();
	deepEqual(await order(), [grammarId, deltaId, BRAVO]);
	await feed.getByRole('button', { name: 'oldest first' }).waitFor();
	B.loom.set(home());
	await feed.getByText('No goal', { exact: true }).waitFor();
	await sw.locator('[data-phone-place="work"]').click();
	await yours.click();
	ok(await sort.isVisible(), 'returning to Yours starts with newest first');

	await shot('yours', 1040);
	await feed.locator('[data-phone-goal="growth"]').click();
	await B.page.getByRole('button', { name: 'Close inspector' }).click();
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
	const trail = grammar.getByRole('button', { name: 'ask', exact: true });
	await B.page.setViewportSize({ width: 390, height: 420 });
	await feed.evaluate((p) => (p.scrollTop = 48));
	await trail.scrollIntoViewIfNeeded();
	const scroll = await feed.evaluate((p) => p.scrollTop);
	ok(scroll > 0, 'the highlighted ask opens from a scrolled Yours feed');
	await trail.click();
	const item = B.page.locator(
		'[data-sheet="charlie"] [data-item="w-grammar0000000:ask"].highlight'
	);
	await item.locator('svg[data-kind="ask"][data-state="open"]').waitFor();
	equal(await item.locator('.actions').count(), 1, 'the phone sheet covers Yours');
	equal(await item.locator('[data-handoff-parent]').count(), 1, 'the ask retains its handoff link');
	equal(await item.locator('xpath=..').locator('[data-wish="w-grammar0000000"]').count(), 1);
	const sheet = B.page.locator('[data-sheet="charlie"]');
	await sheet.locator('svg[data-kind="letter"]').first().waitFor();
	await shot('item');
	await sheet.locator('.home').click();
	await sheet.waitFor({ state: 'detached' });
	await B.page.waitForFunction(
		(top) => document.querySelector('#overview .messages[aria-label="Yours"]')?.scrollTop === top,
		scroll
	);
	await B.page.setViewportSize({ width: 390, height: 844 });
	await sw.locator('[data-phone-place="work"]').click();
	await shot('work');
	const bottom = Math.min(board.y + board.height, (await box('#compose')).y);
	for (const sel of ['#filters', '#rail', '#tabs', 'nav[aria-label="Work views"]'])
		equal(await B.page.locator(sel).isVisible(), false, `${sel} is off the first screen`);
	ok(pane.y < 120, `the overview starts at ${pane.y}, under the header`);
	ok((await box('#overview .phone-places')).y + 1 < bottom);
	ok((await box('#overview [data-work-rows]')).y + 1 < bottom);
	const rows = B.page.locator('#overview [data-work-rows] [data-thread]');
	let shown = 0;
	for (let i = 0; i < (await rows.count()); i++) {
		const r = await rows.nth(i).boundingBox();
		if (r && r.y + r.height <= bottom) shown++;
	}
	ok(shown >= 4, `${shown} thread lines on the first screen`);
});

const x = () => B.page.evaluate(() => document.querySelector('#board').scrollLeft);
const until = (fn, arg) => B.page.waitForFunction(fn, arg, { timeout: 5000 });

test('a Work row opens the sheet and ‹ or browser back returns to the same Work scroll', async () => {
	await B.page.setViewportSize({ width: 390, height: 360 });
	await B.page.locator('#overview [data-phone-place="work"]').click();
	const pane = B.page.locator('#overview [data-work-rows]');
	await pane.evaluate((p) => (p.scrollTop = p.scrollHeight));
	const last = B.page.locator('#overview [data-work-rows] [data-thread="echo"]');
	await last.scrollIntoViewIfNeeded();
	const y = await pane.evaluate((p) => p.scrollTop);
	ok(y > 0, 'the overview scrolls in a short window');
	const id = await last.getAttribute('data-thread');
	for (const back of ['tap', 'browser']) {
		await last.click();
		await until((id) => window.__board.sheet === id, id);
		equal(await x(), 0, `${back}: the row stays, the thread is a sheet over it`);
		const sheet = await B.page.locator(`[data-sheet="${id}"]`).boundingBox();
		ok(sheet && sheet.y <= 1, `${back}: the thread uses the viewport`);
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

test('at 900 wide a quiet and a settled thread open from their Work rows', async () => {
	await B.page.setViewportSize({ width: 900, height: 800 });
	await B.page.locator('#overview [data-phone-place="work"]').click();
	const rows = B.page.locator('#overview [data-work-rows]');
	await rows.getByRole('button', { name: /quiet$/ }).click();
	await rows.locator('[data-thread="foxtrot"]').click();
	await B.page.locator('#board > .slot.opened [data-column="foxtrot"]').waitFor();
	await rows.getByRole('button', { name: /settled$/ }).click();
	await rows.locator('[data-thread="golf"]').click();
	await B.page.locator('#board > .slot.opened [data-column="golf"]').waitFor();
	equal(await B.page.locator('[data-column="foxtrot"]').count(), 0, 'one thread at a time');
	await B.page.keyboard.press('Escape');
	await B.page.locator('#board > .desk-chat').waitFor();
});

test('at 900 wide the places and the one thread picked stand side by side, the thread whole', async () => {
	await B.page.setViewportSize({ width: 900, height: 800 });
	for (const id of ['#filters', '#rail', '#tabs'])
		equal(await B.page.locator(id).isVisible(), false, `${id} is off a desktop`);
	await B.page.locator('#overview [data-phone-place="work"]').click();
	await B.page.locator('#overview [data-work-rows] [data-thread="alpha"]').click();
	await B.page.locator('[data-column="alpha"]').waitFor();
	equal(await B.page.locator('[data-column="alpha"] h2 .home').isVisible(), false);
	ok(
		await B.page
			.locator('#overview [data-work-rows] [data-thread="alpha"]')
			.evaluate((row) => row.classList.contains('selected')),
		'its row is marked as the one picked'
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
	ok(seen.left >= seen.ov - 1, `alpha starts after the places: ${JSON.stringify(seen)}`);
	ok(seen.right <= 900, `the column ends at ${seen.right}`);
	ok(seen.both, `alpha is whole: ${JSON.stringify(seen)}`);
	equal(seen.shown, 1, 'one thread column beside the places');
	ok(await B.page.locator('.desk-chat').isVisible(), 'the chat stays beside the inspector');
	await B.page.keyboard.press('Escape');
	await B.page.locator('.desk-chat').waitFor();
	await B.page.locator('#overview [data-phone-place="yours"]').click();
	await B.page.setViewportSize({ width: 390, height: 844 });
	await B.page.evaluate(() => (document.querySelector('#board').scrollLeft = 0));
});

test('the desktop activity line is the newest event, and ▴ opens the list', async () => {
	await B.page.setViewportSize({ width: 900, height: 800 });
	const line = B.page.locator('#activity .act-line');
	ok((await line.innerText()).includes('09:20 delivery · bravo · bravo happened'));
	await B.page.getByRole('button', { name: 'open the activity list' }).click();
	equal(await B.page.locator('#activity ol li').count(), 2);
	await B.page.getByRole('button', { name: 'close the activity list' }).click();
	equal(await B.page.locator('#activity ol').count(), 0);
	equal(B.errors.length, 0, B.errors.join('\n'));
});
