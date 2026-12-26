// A column's head on a phone (his 12076): the arrow alone, the thread mark before the name, the forge as ↗ at the
// right edge, and one line under it that says the strongest thing in plain words.
import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

let B;
before(async () => {
	const parts = fixture();
	// bravo waits for his verdict and every wish on it is delivered or closed
	parts['thread/bravo'].board = { ...parts['thread/bravo'].board, ready: true };
	const charlie = parts['thread/charlie'];
	charlie.board = { state: 'your-call', waits: true, strand: 'working' };
	charlie.strands[0].state = 'working';
	// Production always sends work. Exercise the same path as live rows, including ready/kind.
	parts['thread/bravo'].work = {
		owner: 'person',
		line: 'waits for you: to settle',
		title: 'waits for you: to settle',
		plan: '',
		kind: 'due'
	};
	parts['thread/alpha'].work = {
		owner: 'resident',
		line: 'claude/opus is working',
		title: 'claude/opus is working',
		plan: '',
		kind: 'work'
	};
	charlie.work = {
		owner: 'person',
		line: 'waits for you',
		title: 'waits for you',
		plan: '',
		kind: 'due'
	};
	B = await open({ viewport: { width: 375, height: 812 }, parts: reindex(parts) });
});
after(() => B?.close());

// HEAD_SHOTS=<dir>: the head as the screen shows it, for the person (a still of the viewport, cut to the head)
const shot = async (h, name) => {
	// the boot glitch covers the page until its frames have run
	await B.page.waitForFunction(() => !document.querySelector('.fixed.inset-0.z-100'), null, {
		timeout: 20_000
	});
	const box = await h.boundingBox();
	await B.page.screenshot({
		path: `${process.env.HEAD_SHOTS}/${name}.png`,
		clip: { x: 0, y: Math.max(0, box.y - 8), width: 375, height: box.height + 16 }
	});
};
const head = (id) => B.page.locator(`[data-column="${id}"] .heading`);
const oneRow = (id) =>
	B.page.locator(`[data-column="${id}"] h2`).evaluate((h2) => {
		// one row: every child's middle on the same line (the row centres them)
		const mids = [...h2.children].map((c) => {
			const r = c.getBoundingClientRect();
			return Math.round((r.top + r.bottom) / 8);
		});
		const name = h2.querySelector('.name');
		return {
			rows: new Set(mids).size,
			clipped: name.scrollWidth > name.clientWidth,
			home: Math.round(h2.querySelector('.home').getBoundingClientRect().width)
		};
	});

test('at 375px a thread that waits and is ready says one thing on one line, under a title row that does not wrap', async () => {
	await B.page.evaluate(() => window.__board.go('bravo'));
	await B.page.waitForFunction(() => window.__board.onScreen === 'bravo');
	const h = head('bravo');
	assert.equal(await h.locator('.state .say').innerText(), 'waits for you: to settle');
	assert.equal(await h.locator('.thread-status > .pulse.hold').count(), 1);
	assert.equal(await h.locator('.badge').count(), 0);
	assert.equal(await h.locator('.why').count(), 0);
	assert.equal(await h.locator('h2 .home').innerText(), '‹');
	assert.equal(await h.locator('h2 .home').getAttribute('aria-label'), 'back to the overview');
	assert.equal(await h.locator('h2 svg.mark').count(), 1);
	const forge = h.locator('h2 a.forge');
	assert.equal(await forge.innerText(), '↗');
	assert.equal(await forge.getAttribute('aria-label'), 'open on the forge');
	assert.equal(await forge.getAttribute('href'), 'https://example.test/threads/bravo');
	assert.doesNotMatch(await h.innerText(), /forge|threads/);
	const row = await oneRow('bravo');
	assert.equal(row.rows, 1, 'the title row wraps');
	assert.equal(row.clipped, false);
	assert.ok(row.home >= 44, `the way back is ${row.home}px wide`);
	const lines = await h
		.locator('.state')
		.evaluate((e) =>
			Math.round(e.getBoundingClientRect().height / parseFloat(getComputedStyle(e).lineHeight))
		);
	assert.equal(lines, 1, 'the state line wraps');
	if (process.env.HEAD_SHOTS) await shot(h, 'head-waits-to-settle');
});

test('at 375px a thread at work names its body, with the bar in front and the strand id only in the title', async () => {
	await B.page.evaluate(() => window.__board.go('alpha'));
	await B.page.waitForFunction(() => window.__board.onScreen === 'alpha');
	const h = head('alpha');
	const body = h.getByRole('button', { name: 'Change the body on alpha' });
	assert.equal(await body.innerText(), 'claude/opus');
	assert.equal(await h.locator('.state .say').innerText(), 'is working');
	assert.equal(await h.locator('.thread-status > .pulse:first-child').count(), 1);
	assert.equal(await h.locator('.thread-status > .pulse').count(), 1);
	assert.equal(await h.locator('h2 .pulse').count(), 0);
	assert.equal(await h.locator('.state').getAttribute('title'), 'claude/opus is working');
	assert.doesNotMatch(await h.locator('.thread-status').innerText(), /s-test/);
	assert.equal((await oneRow('alpha')).rows, 1);
	if (process.env.HEAD_SHOTS) await shot(h, 'head-working');
});

test('a working strand keeps its pulse beside the waiting line', async () => {
	await B.page.evaluate(() => window.__board.go('charlie'));
	await B.page.waitForFunction(() => window.__board.onScreen === 'charlie');
	const h = head('charlie');
	assert.equal(await h.locator('.state .say').innerText(), 'waits for you');
	assert.equal(await h.locator('.thread-status > .pulse:not(.hold)').count(), 1);
});

test('the conversation carries no thread mark: on a phone it is the brnrd chat', async () => {
	await B.page.evaluate(() => window.__board.go('inbox'));
	const chat = B.page.locator('.conversation-sheet .chat-head');
	await chat.waitFor();
	assert.equal(await chat.locator('svg.mark').count(), 0);
	assert.equal(await chat.locator('h2').innerText(), 'brnrd');
	assert.equal(await head('inbox').count(), 0);
	await chat.getByRole('button', { name: 'Back', exact: true }).click();
	await chat.waitFor({ state: 'detached' });
	assert.deepEqual(B.errors, []);
});
