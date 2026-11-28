// The overview (self threads/board-focus design.md, distance one) on a phone: the first screen holds the counts, the
// resident's line and at least four thread rows; a row marks an asked wish ● and a delivery due →; a mark opens that
// wish as an item, and closing it lands on the same scroll; the activity line opens its list.
import { after, before, test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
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
	const calls = await B.page.locator('#overview .ov-calls').innerText();
	ok(/needs you 1/.test(calls) && /ready to judge 1/.test(calls), calls);
	// the first screen ends where the composer starts; the work-view buttons, the six tiles, the rail and the tabs
	// are off it on a phone
	const bottom = Math.min(board.y + board.height, (await box('#compose')).y);
	for (const sel of ['#filters', '#rail', '#tabs', 'nav[aria-label="Work views"]'])
		equal(await B.page.locator(sel).isVisible(), false, `${sel} is off the first screen`);
	ok(pane.y < 120, `the overview starts at ${pane.y}, under the header and the resident line`);
	ok((await box('#overview .ov-calls')).y + 1 < bottom);
	ok((await box('#overview .ov-seat')).y + 1 < bottom);
	const rows = B.page.locator('#overview .ov-rows li');
	let shown = 0;
	for (let i = 0; i < (await rows.count()); i++) {
		const r = await rows.nth(i).boundingBox();
		if (r && r.y + r.height <= bottom) shown++;
	}
	ok(shown >= 4, `${shown} thread rows on the first screen`);
	equal(
		await B.page.locator('#overview .ov-goal[data-goal="growth"]').innerText(),
		'◎ growth\n← 1\n↓ 0'
	);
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

test('an asked wish shows ●, a delivery due shows →, and a mark opens that wish', async () => {
	const asked = B.page.locator(`#overview li[data-thread="charlie"] [data-row-wish="${CHARLIE}"]`);
	equal(await asked.innerText(), '●');
	equal(await asked.getAttribute('data-mark'), 'asked');
	const due = B.page.locator(`#overview li[data-thread="bravo"] [data-row-wish="${BRAVO}"]`);
	equal(await due.innerText(), '→');
	equal(
		await B.page.locator('#overview li[data-thread="alpha"] [data-mark]').first().innerText(),
		'✓'
	);
	await asked.click();
	await B.page.waitForSelector(`#bead.on .bd.me[data-bead="${CHARLIE}"]`);
	await B.page.evaluate(() => window.__board.closeBead());
});

test('closing the item lands on the same scroll of the overview', async () => {
	await B.page.setViewportSize({ width: 390, height: 360 });
	const pane = B.page.locator('#overview .messages');
	await pane.evaluate((p) => (p.scrollTop = 60));
	const y = await pane.evaluate((p) => p.scrollTop);
	ok(y > 0, 'the overview scrolls in a short window');
	// a tap, not Playwright's click, which scrolls the mark into view first and so moves the pane itself
	await B.page.locator(`#overview [data-row-wish="${BRAVO}"]`).evaluate((e) => e.click());
	await B.page.waitForSelector(`#bead.on .bd.me[data-bead="${BRAVO}"]`);
	await B.page.evaluate(() => window.__board.closeBead());
	await B.page.waitForTimeout(200);
	equal(await pane.evaluate((p) => p.scrollTop), y);
	await B.page.setViewportSize({ width: 390, height: 844 });
});

test('the activity line is the newest event, and ▴ opens the list', async () => {
	const line = B.page.locator('#activity .act-line');
	ok((await line.innerText()).includes('09:20 delivered · bravo · bravo happened'));
	await B.page.getByRole('button', { name: 'open the activity list' }).click();
	equal(await B.page.locator('#activity ol li').count(), 2);
	await B.page.getByRole('button', { name: 'close the activity list' }).click();
	equal(await B.page.locator('#activity ol').count(), 0);
	equal(B.errors.length, 0, B.errors.join('\n'));
});
