// The board on the synthetic home: its own layout, a thread column's heading (board.html's proof-stall), a fact moving
// within the §D7 second, and the composer's letter in the brnrd chat.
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

test('a thread column says its strongest thing under its name', async () => {
	await B.show('delta');
	const delta = B.page.locator('[data-column="delta"]');
	assert.ok(await delta.evaluate((c) => c.classList.contains('stall')), 'delta is stuck');
	// one line under the name: the stuck thread's own words, which already begin with "no body"
	assert.match(
		await delta.locator('.heading .state .say').innerText(),
		/^no body, \d+ open wish(es)? \(.+\): wake or settle$/
	);
	assert.equal(await delta.locator('.heading .why').count(), 0);
	await B.show('echo');
	assert.equal(
		await B.page.locator('[data-column="echo"] .why').innerText(),
		'waiting: the forge to come back'
	);
	await B.show('bravo');
	assert.equal(
		await B.page.locator('[data-column="bravo"] .state .say').innerText(),
		'waits for you: delivered: your verdict'
	);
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
	await page.locator('#overview [data-phone-place="yours"]').waitFor();
	await page.goto(new URL('topics', B.base).href);
	await page.locator('[data-topic="board"]').waitFor();
	assert.deepEqual(B.errors, []);
	await page.getByRole('link', { name: '‹ board', exact: true }).click();
	await page.waitForURL(B.base);
	await page.locator('#overview [data-phone-place="yours"]').waitFor();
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

test('a settled thread opens from its Work row', async () => {
	await B.page.locator('#overview [data-phone-place="work"]').click();
	const row = B.page.locator('#overview .work-row[data-thread="golf"]');
	assert.equal(await row.count(), 0, 'settled threads wait behind their control');
	await B.page.locator('#overview [data-settled-toggle]').click();
	assert.match(await row.innerText(), /settled/);
	await row.click();
	await B.page.locator('#board > .slot.opened [data-column="golf"]').waitFor();
	await B.page.locator('#overview [data-phone-place="yours"]').click();
});

test('the seated column shows its body at work and its plan', async () => {
	const viewport = B.page.viewportSize();
	await B.page.setViewportSize({ width: 1877, height: viewport.height });
	try {
		await B.show('alpha');
		const heading = B.page.locator('[data-column="alpha"] .heading .thread-status');
		const body = heading.getByRole('button', { name: 'Change the body on alpha' });
		const state = heading.locator('.state');
		assert.match(
			[await body.innerText(), await state.innerText()].join(' '),
			/claude\/opus\s+is working/
		);
		assert.match(await state.innerText(), /plan 1\/2/);
		const trigger = await body.boundingBox();
		const status = await heading.locator('.say').boundingBox();
		assert.ok(trigger.x + trigger.width <= status.x, 'the status follows the body trigger');
		assert.ok(Math.abs(trigger.y + trigger.height / 2 - (status.y + status.height / 2)) < 3);
	} finally {
		await B.page.setViewportSize(viewport);
	}
});

// A thread is one timeline, oldest at the top: this says whether a letter with the text now stands in it. Polled.
const unfolded = (col, text) =>
	B.page.waitForFunction(
		([c, t]) => {
			const el = document.querySelector(`[data-column="${c}"]`);
			return [...(el?.querySelectorAll('[data-letter]') ?? [])].some((l) =>
				l.textContent.includes(t)
			);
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

test('a long letter is its first line until a press opens it whole', async () => {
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
	const fold = card.locator('details');
	assert.equal(await fold.evaluate((d) => d.open), false);
	assert.match(await card.locator('summary').innerText(), /^line 0 of a long report…$/);
	await card.locator('summary').click();
	assert.equal(await fold.evaluate((d) => d.open), true);
	assert.match(await fold.locator('p').innerText(), /line 11 of a long report/);
	await card.locator('summary').click();
	assert.equal(await fold.evaluate((d) => d.open), false);
	await B.show('inbox');
});

test('the composer sends a letter to the inbox and shows it pending', async () => {
	await B.show('inbox');
	const before = B.loom.sent.length;
	await B.page.fill('#say', 'hello from the board');
	await B.page
		.locator('.desk-chat')
		.getByRole('button', { name: /^send(?: to .+)?$/ })
		.click();
	await B.page.waitForFunction(() => document.querySelector('#say').value === '');
	await B.page
		.locator('.desk-chat [data-letter]:not([data-outbox])', { hasText: 'hello from the board' })
		.waitFor({ timeout: 2000 });
	assert.equal(B.loom.sent.length, before + 1);
	assert.equal(B.loom.sent.at(-1).body, 'hello from the board');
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

test('Yours shows each dated ask age on its card', async () => {
	await B.page.locator('#overview [data-phone-place="yours"]').click();
	const age = B.page.locator('#overview [data-yours-wish="w-charlie0000000"] time');
	await age.waitFor();
	assert.equal(await age.getAttribute('datetime'), at(15));
	assert.match(await age.innerText(), /ago|now/);
});
