// The board on the synthetic home: its own layout, the column order (board.html's proof-order and proof-stall), the
// inbox's call stack (proof-calls), a fact moving within the §D7 second, and the composer's letter.
import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

let B;
before(async () => (B = await open()));
after(() => B?.close());

test('the board has its own layout: no app fetches, no grain, no page errors', async () => {
	assert.deepEqual(
		B.requests.filter(
			(p) => p.startsWith('/v1/') && !p.startsWith('/v1/loom/') && p !== '/v1/site'
		),
		[]
	);
	const grain = await B.page.evaluate(() => getComputedStyle(document.body, '::before').display);
	assert.equal(grain, 'none');
	assert.equal(
		await B.page.evaluate(() => !!window.__board?.model),
		true,
		'window.__board holds the model'
	);
	assert.deepEqual(B.errors, []);
});

test('the default shows inbox and active columns in order', async () => {
	const cols = await B.page.$$eval('#board > .slot > .column', (cs) =>
		cs.map((c) => ({ id: c.dataset.column, b: c.dataset.b, stall: c.classList.contains('stall') }))
	);
	assert.deepEqual(
		cols.map((c) => c.id),
		['inbox', 'alpha', 'bravo', 'charlie', 'echo', 'delta']
	);
	assert.deepEqual(
		cols.filter((c) => c.stall).map((c) => c.id),
		['delta']
	);
	const delta = B.page.locator('[data-column="delta"] .heading');
	// one line under the name: the stuck thread's own words, which already begin with "no body"
	assert.match(
		await delta.locator('.state .say').innerText(),
		/^no body, \d+ open wish(es)? \(.+\): wake or settle$/
	);
	assert.equal(await delta.locator('.why').count(), 0);
	assert.equal(
		await B.page.locator('[data-column="echo"] .why').innerText(),
		'waiting: the forge to come back'
	);
	assert.equal(
		await B.page.locator('[data-column="bravo"] .state .say').innerText(),
		'waits for you: delivered: your verdict'
	);
});

test('the counted filters select a union, persist on reload and return to the default', async () => {
	const parts = fixture();
	const quietPart = parts['thread/foxtrot'];
	const quietWish = quietPart.wishes[0];
	quietWish.state = 'delivered';
	quietWish.verdict = null;
	quietWish.stamps = quietWish.stamps.filter((s) => s.stamp !== 'accepted');
	quietPart.board.calls = [
		{
			kind: 'verdict',
			wish: quietWish.wish,
			line: quietWish.line,
			at: quietWish.results[0].at,
			stale: true
		}
	];
	B.loom.set(reindex(parts));
	const page = B.page;
	// the overview's folded line opens the same filters the tiles held (the tiles are off the board)
	await page.locator('#overview .ov-fold-line').click();
	const filters = page.getByRole('group', { name: 'show threads' });
	const labels = (buttons) => buttons.map((button) => button.textContent.trim());
	assert.deepEqual(await filters.getByRole('button').evaluateAll(labels), [
		'Working 1',
		'Waits for you 1',
		'Waiting 1',
		'Stuck 2',
		'Quiet 1',
		'Settled 2'
	]);
	const pressed = () => filters.getByRole('button', { pressed: true }).evaluateAll(labels);
	const defaults = ['Working 1', 'Waits for you 1', 'Waiting 1', 'Stuck 2'];
	assert.deepEqual(await pressed(), defaults);
	const quiet = filters.getByRole('button', { name: 'Quiet 1' });
	const working = filters.getByRole('button', { name: 'Working 1' });
	const columns = () =>
		page.locator('#board > .slot > .column').evaluateAll((cs) => cs.map((c) => c.dataset.column));
	const active = ['inbox', 'alpha', 'bravo', 'charlie', 'echo', 'delta'];
	const withoutWorking = active.filter((id) => id !== 'alpha');
	await working.click();
	assert.deepEqual(await pressed(), defaults.slice(1));
	assert.deepEqual(await columns(), withoutWorking);
	await quiet.click();
	assert.deepEqual(await pressed(), [...defaults.slice(1), 'Quiet 1']);
	assert.deepEqual(await columns(), [...withoutWorking, 'foxtrot']);
	const quietCard = page.locator('[data-column="foxtrot"] .outline-wish');
	await B.show('foxtrot');
	await quietCard.locator('.outline-head').waitFor();
	await page.reload();
	// the opened column is kept with the place: foxtrot comes back open beside the overview
	await quietCard.waitFor();
	await page.locator('#overview .ov-fold-line').click();
	assert.deepEqual(await pressed(), [...defaults.slice(1), 'Quiet 1']);
	assert.deepEqual(await columns(), [...withoutWorking, 'foxtrot']);
	for (const name of defaults.slice(1)) await filters.getByRole('button', { name }).click();
	assert.deepEqual(await pressed(), ['Quiet 1']);
	assert.deepEqual(await columns(), ['inbox', 'foxtrot']);
	await quiet.click();
	assert.deepEqual(await pressed(), defaults);
	assert.deepEqual(await columns(), active);
	await page.locator('#overview .ov-fold-line').click();
	await B.show('inbox');
	B.loom.set(fixture());
});

test('topics has its own path; a quote opens and back returns to the board', async () => {
	const page = B.page;
	assert.equal(await page.locator('#board [data-column="topics"]').count(), 0);
	await page.getByRole('link', { name: 'topics', exact: true }).click();
	await page.waitForURL('**/topics');
	const row = page.locator('[data-topic="board"]');
	await row.waitFor();
	assert.equal(await page.locator('#board').count(), 0);
	await row.click();
	assert.match(await row.locator('.from-body').innerText(), /Chose four states/);
	await page.getByRole('link', { name: '‹ board', exact: true }).click();
	await page.waitForURL(B.base);
	await page.locator('[data-column="alpha"]').waitFor({ state: 'attached' });
	await page.goto(new URL('topics', B.base).href);
	await page.locator('[data-topic="board"]').waitFor();
	assert.deepEqual(B.errors, []);
	await page.getByRole('link', { name: '‹ board', exact: true }).click();
	await page.waitForURL(B.base);
	await page.locator('[data-column="alpha"]').waitFor({ state: 'attached' });
});

test('a new letter patches beads; the part is not fetched whole again', async () => {
	const hits = [];
	const on = (r) => {
		const u = new URL(r.url());
		if (u.pathname.endsWith('/beads')) hits.push(u.pathname + u.search);
	};
	B.page.on('request', on);
	try {
		await B.page.evaluate(() => window.__board.wantBeads());
		await B.page.waitForFunction(
			() => !!window.__board.beads && Object.keys(window.__board.beads).length > 1
		);
		assert.equal(hits.filter((h) => h === '/v1/loom/beads').length, 1, hits.join());
		const parts = fixture();
		const prev = parts.index.parts.beads;
		parts.beads = { ...parts.beads, 'letter:new': [null, 'person', 'person:ada', at(99), 'later'] };
		const hashed = reindex(parts);
		hashed.index.beads_delta = {
			since: prev,
			hash: hashed.index.parts.beads,
			set: { 'letter:new': parts.beads['letter:new'] },
			drop: []
		};
		const ready = reindex(hashed);
		B.loom.set(ready);
		await B.page.waitForFunction(
			(h) => window.__board.store.held.get('beads') === h,
			ready.index.parts.beads
		);
		assert.equal(hits.filter((h) => h === '/v1/loom/beads').length, 1, hits.join());
		assert.equal(await B.page.evaluate(() => window.__board.beads['letter:new']?.[4]), 'later');
	} finally {
		B.page.off('request', on);
		await B.page.evaluate(() => window.__board.select(null));
	}
});

test('a settled thread opens beside the stack and folds back', async () => {
	// the overview's folded filter line; with Settled on, the overview also has a row named for the stack
	await B.page.locator('#overview .ov-fold-line').click();
	const settled = B.page.locator('#overview .ov-filters [data-state="settled"]');
	await settled.click();
	await B.page.locator('#overview .ov-rows li[data-thread="~settled"] .ov-name').click();
	await B.page.locator('[data-column="~settled"] .srow', { hasText: 'golf' }).click();
	await B.page.waitForSelector('[data-column="golf"]', { state: 'attached' });
	await B.show('golf');
	await B.page.locator('[data-column="golf"] .unsettle').click();
	await B.page.waitForSelector('[data-column="golf"]', { state: 'detached' });
	await settled.click();
	await B.page.waitForSelector('[data-column="~settled"]', { state: 'detached' });
	await B.page.locator('#overview .ov-fold-line').click();
	await B.show('inbox');
});

test('the inbox stacks the calls as one counted line that opens on a tap', async () => {
	const calls = B.page.locator('[data-column="inbox"] .calls');
	assert.equal(await calls.locator('.call').count(), 0);
	assert.equal(await calls.locator('.cfold').innerText(), '▸ 1 ask · 1 to judge · 1 answered');
	await calls.locator('.cfold').click();
	assert.equal(await calls.locator('.call').count(), 3);
	assert.equal(await calls.locator('.call.ask [data-act="done"]').count(), 1);
	assert.equal(await calls.locator('.call.shut').count(), 1);
	assert.equal(await calls.locator('.call:not(.ask):not(.shut) [data-act="agree"]').count(), 1);
	await calls.locator('.cfold').click();
});

test('the seated column shows its body at work: tape, now-line, plan', async () => {
	await B.show('alpha');
	const alpha = B.page.locator('[data-column="alpha"]');
	assert.match(
		await alpha.locator('.nowbar').innerText(),
		/^now · step 2 · building alpha · running \S+ · Bash · npm run build$/
	);
	assert.match(await alpha.locator('.heading .state').innerText(), /plan 1\/2/);
});

// A thread is its wishes with the letters folded under each: this opens every fold in a column and says whether a
// letter with the text now stands there. Polled, so a fold that appears with the new letter is opened too.
const unfolded = (col, text) =>
	B.page.waitForFunction(
		([c, t]) => {
			const el = document.querySelector(`[data-column="${c}"]`);
			el?.querySelectorAll('.lg-fold:not(.open)').forEach((b) => b.click());
			return [...(el?.querySelectorAll('.letter') ?? [])].some((l) => l.textContent.includes(t));
		},
		[col, text],
		{ timeout: 1000, polling: 50 }
	);

test('a new letter in a part reaches its column within a second (design §D7)', async () => {
	const parts = fixture();
	const l = {
		id: 's-test-echo4/new',
		at: at(90),
		from: 's-test-echo4',
		to: 'thread:echo',
		body: 'the forge is back',
		threads: ['echo']
	};
	parts['thread/echo'].letters.push(l);
	parts['thread/echo'].count++;
	await B.show('echo');
	const t0 = Date.now();
	B.loom.set(reindex(parts));
	await unfolded('echo', 'the forge is back');
	console.log(`fact visible in ${Date.now() - t0} ms`);
});

test('a letter is a two-line head until a press opens it whole', async () => {
	const parts = fixture();
	parts['thread/echo'].letters.push({
		id: 's-test-echo4/long',
		at: at(91),
		from: 's-test-echo4',
		to: 'thread:echo',
		body: Array.from({ length: 12 }, (_, i) => `line ${i} of a long report`).join('\n'),
		threads: ['echo']
	});
	parts['thread/echo'].count++;
	await B.show('echo');
	B.loom.set(reindex(parts));
	await unfolded('echo', 'line 0 of a long report');
	const card = B.page.locator('[data-column="echo"] [data-letter="s-test-echo4/long"]');
	const lines = () =>
		card
			.locator('.body')
			.evaluate((e) => Math.round(e.clientHeight / parseFloat(getComputedStyle(e).lineHeight)));
	assert.equal(await lines(), 2);
	await card.locator('.body').click();
	await B.page.locator('[data-column="echo"] [data-letter="s-test-echo4/long"].sel').waitFor();
	assert.equal(await lines(), 12);
	await card.locator('.body').click();
	assert.equal(await lines(), 2);
	await B.show('inbox');
});

test('the composer sends a letter to the inbox and shows it pending', async () => {
	await B.show('inbox');
	await B.page.fill('#say', 'hello from the board');
	await B.page.getByRole('button', { name: 'send', exact: true }).click();
	await B.page.waitForFunction(() => document.querySelector('#say').value === '');
	assert.equal(B.loom.sent.at(-1).body, 'hello from the board');
	await B.page
		.locator('[data-column="inbox"] .letter', { hasText: 'hello from the board' })
		.waitFor({ timeout: 2000 });
	assert.deepEqual(B.errors, []);
});

test('signed out, `/` keeps the landing it drew while undecided and never mounts the old home', async () => {
	const ctx = await B.browser.newContext(),
		page = await ctx.newPage();
	await page.route('**/v1/loom/**', (r) => r.fulfill({ status: 401, body: '{}' }));
	await page.route('**/v1/dashboard/**', (r) => r.fulfill({ status: 401, body: '{}' }));
	const probed = page.waitForResponse((r) => r.url().includes('/v1/loom/index'));
	await page.goto(B.base);
	await probed;
	await page.waitForTimeout(300);
	assert.equal(await page.locator('[data-landing] h1').count(), 1);
	assert.equal(await page.locator('[data-home]').count(), 0);
	assert.equal(await page.locator('.brd').count(), 0);
	await ctx.close();
});

test('a signed-in cloud page without a board opens Account', async () => {
	const ctx = await B.browser.newContext(),
		page = await ctx.newPage();
	await page.route('**/v1/loom/index', (r) => r.fulfill({ status: 404, body: '{}' }));
	await page.route('**/v1/loom/consent', (r) => r.fulfill({ json: { state: 'none' } }));
	await page.route(
		(url) => url.pathname === '/v1/dashboard/repos',
		(r) =>
			r.fulfill({
				json: {
					account: { github_login: 'ada' },
					connected_repos: []
				}
			})
	);
	await page.goto(B.base);
	await page.getByRole('heading', { name: 'Set up brnrd' }).waitFor();
	assert.equal(new URL(page.url()).pathname, '/account');
	await ctx.close();
});
