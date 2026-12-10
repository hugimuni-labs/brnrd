// proof-draft (v44hse5kpf, 4a46d017): a newer page never reloads by itself, hidden tab or not, empty box or not; a
// tiny update mark takes it on a click, with the draft and its armed wish back. In vite dev
// SvelteKit's `updated` never fires, so the spec sets `__board.newer` as `updated.current` would: this covers the
// policy, not the version poll.
import { after, before, test } from 'node:test';
import assert, { equal, ok } from 'node:assert/strict';
import { open } from './harness.mjs';

const WISH = 'w-test-armed01';
let B;
before(async () => (B = await open()));
after(() => B?.close());

const ready = () =>
	B.page.waitForSelector('.brd:not([data-partial]) #overview', {
		state: 'attached',
		timeout: 60_000
	});
const newer = () => B.page.evaluate(() => (window.__board.newer = true));
const mark = () => B.page.evaluate(() => (window.__same = 1));
const state = () =>
	B.page.evaluate(() => ({
		same: window.__same === 1,
		text: document.querySelector('#say').value,
		armed: window.__board.armed,
		live: document.querySelector('#live').textContent
	}));
const reloaded = (act) => Promise.all([B.page.waitForEvent('load', { timeout: 20_000 }), act()]);

const draft = `Not quite on &charlie, I think: half a thought ${Date.now() % 1000}`;

test('a newer page never reloads by itself: not while he writes, not on blur, not hidden', async () => {
	await mark();
	await B.page.locator('#say').click();
	await B.page.keyboard.type(draft);
	await B.page.evaluate((w) => (window.__board.armed = w), WISH);
	await newer();
	// blur on plain text: a bare header click lands on its centre, where #update sits once the header is short (#2585)
	await B.page.locator('#at').click();
	await B.page.evaluate(() => {
		Object.defineProperty(document, 'hidden', { value: true, configurable: true });
		document.dispatchEvent(new Event('visibilitychange'));
	});
	await B.page.waitForTimeout(1500);
	const s = await state();
	assert.ok(s.same, 'the page reloaded by itself');
	assert.equal(s.text, draft);
	assert.equal(await B.page.locator('#update').textContent(), 'update');
});

test('the update mark takes the page; the draft and its wish come back', async () => {
	await reloaded(() => B.page.locator('#update').click());
	await ready();
	const s = await state();
	assert.ok(!s.same, 'no reload on the click');
	assert.equal(s.text, draft);
	assert.equal(s.armed, WISH);
	equal(await B.page.locator('#update').count(), 0);
	assert.deepEqual(B.errors, []);
});

test('a reply in progress comes back after a reload', async () => {
	await B.show('charlie');
	await B.page.locator('[data-column="charlie"] [data-act="answer"]').click();
	await B.page.locator('#say').fill('Use the parser grammar from the previous release.');
	await B.page.reload();
	await ready();
	assert.equal(
		await B.page.locator('#say').inputValue(),
		'Use the parser grammar from the previous release.'
	);
	assert.equal(await B.page.evaluate(() => window.__board.answering), 'w-charlie0000000');
	await B.page.getByRole('button', { name: 'Drop what this is about' }).click();
});

test('a failed fetch with a newer page out makes the mark loud, and still no reload', async () => {
	await mark();
	await B.page.evaluate(() => {
		window.__board.newer = true;
		window.__board.error = 'Error: HTTP 500';
	});
	await B.page.waitForTimeout(500);
	ok((await state()).same);
	ok(await B.page.locator('#update.loud').count());
	await B.page.evaluate(() => (window.__board.error = ''));
});

test('keep seven drafts, reload, reopen one and send it as a closed envelope', async () => {
	const board = await open();
	try {
		const { page, loom } = board;
		const editor = page.locator('#say');
		const pick = page.locator('.draft-pick');
		for (let i = 1; i <= 7; i++) {
			await editor.fill('Thought ' + i);
			await page.getByRole('button', { name: 'Stash this message' }).click();
		}
		const assertShelf = async () => {
			const count = page.getByText('7 kept', { exact: true });
			await count.waitFor();
			assert.equal(await count.textContent(), '7 kept');
			const expectedDrafts = Array.from({ length: 7 }, (_, index) => 'Thought ' + (index + 1));
			assert.deepEqual(await pick.locator(':scope > span').allTextContents(), expectedDrafts);
			const frame = await page.locator('.draft-list').boundingBox();
			const newest = await pick.filter({ hasText: 'Thought 7' }).locator('..').boundingBox();
			assert.ok(frame.height <= 3 * newest.height);
			assert.ok(newest.y >= frame.y);
			assert.ok(Math.abs(newest.y + newest.height - frame.y - frame.height) <= 1);
		};
		await assertShelf();
		await page.reload();
		await editor.click();
		await assertShelf();
		await pick.filter({ hasText: 'Thought 7' }).click();
		assert.equal(await editor.inputValue(), 'Thought 7');
		await page.getByRole('button', { name: /^send(?: to .+)?$/ }).click();
		await page.locator('.desk-chat [data-letter="letter:test:1"]').waitFor();
		assert.equal(loom.sent[0].body, 'Thought 7');
		const saved = loom.drafts.find((entry) => entry.body === 'Thought 7');
		assert.equal(loom.sent[0].from_draft, saved.id);
		assert.equal(loom.drafts.length, 7);
		await page.getByText('6 kept', { exact: true }).waitFor();
		assert.deepEqual(board.errors, []);
	} finally {
		await board.close();
	}
});

test('typing stays local until five seconds of quiet', async () => {
	const board = await open();
	try {
		const { page, loom } = board;
		// An installed clock still runs with real time. Paused, only runFor moves it: on a slow runner the
		// real milliseconds after runFor(4999) used to reach the fifth second and save the draft early.
		await page.clock.install();
		await page.clock.pauseAt(Date.now() + 1000);
		await page.locator('#say').fill('a few words');
		await page.clock.runFor(4000);
		await page.locator('#say').fill('a few more words');
		await page.clock.runFor(4999);
		assert.equal(loom.drafts.length, 0);
		const save = page.waitForResponse((r) => r.url().endsWith('/v1/loom/drafts'));
		await page.clock.runFor(1);
		assert.equal((await save).status(), 200);
		assert.deepEqual(
			loom.drafts.map((d) => [d.rev, d.body]),
			[[1, 'a few more words']]
		);
	} finally {
		await board.close();
	}
});

test('typing during a draft send keeps the next letter separate', async () => {
	const board = await open();
	try {
		const { page, loom } = board;
		const editor = page.locator('#say');
		const send = page.getByRole('button', { name: /^send(?: to .+)?$/ });
		await editor.fill('First letter');
		await page.getByRole('button', { name: 'Stash this message' }).click();
		await page.locator('.draft-pick').filter({ hasText: 'First letter' }).click();
		const letters = '**/v1/loom/letters';
		let release;
		const hold = new Promise((resolve) => (release = resolve));
		await page.route(letters, async (route) => {
			await hold;
			await route.continue();
		});
		const first = page.waitForRequest((request) => request.url().endsWith('/v1/loom/letters'));
		await send.click();
		await first;
		await editor.fill('Second letter');
		release();
		await page.locator('.desk-chat [data-letter="letter:test:1"]').waitFor();
		assert.equal(await editor.inputValue(), 'Second letter');
		await send.click();
		await page.locator('.desk-chat [data-letter="letter:test:2"]').waitFor();
		assert.deepEqual(
			loom.sent.map((letter) => letter.body),
			['First letter', 'Second letter']
		);
		assert.ok(loom.sent[0].from_draft);
		// every letter goes under a send id of its own; the second is not the first draft's
		assert.ok(loom.sent[1].from_draft);
		assert.notEqual(loom.sent[1].from_draft, loom.sent[0].from_draft);
	} finally {
		await board.close();
	}
});
