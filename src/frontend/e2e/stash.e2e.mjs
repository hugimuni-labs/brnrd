// The composer on a phone (his letters of 2026-11-30, brnrd#2915's drafts in use): a send whose answer is lost keeps
// the text and tries again under one send id, a draft that cannot be saved is never a send error, the stash button,
// a stashed message taken back by a tap, a swipe up that stashes, and a send that opens the conversation it went to.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const PHONE = { width: 390, height: 844 };
const LETTERS = '**/v1/loom/letters';
const line = (page) => page.locator('#compose [role="status"]');
const raw = /load failed|failed to fetch|networkerror/i;

test('the server takes the letter but its answer is lost: the text stays, one send id, then the ledger clears it', async () => {
	const B = await open({ viewport: PHONE });
	try {
		const { page, loom } = B;
		// the letter reaches the server; the answer never reaches the page (Safari: "Load failed")
		await page.route(LETTERS, async (route) => {
			await route.fetch();
			await route.abort('failed');
		});
		await page.locator('#say').fill('Did you get this one?');
		await page.getByRole('button', { name: 'send', exact: true }).click();
		await page.waitForFunction(() => document.querySelector('#compose [role="status"]'));
		assert.equal(await line(page).textContent(), 'not sent yet, trying again');
		assert.equal(await page.locator('#say').inputValue(), 'Did you get this one?');
		await waitFor(() => loom.sent.length >= 2);
		const ids = new Set(loom.sent.map((l) => l.from_draft));
		assert.equal(ids.size, 1, 'every attempt names the same letter');
		assert.ok([...ids][0]);
		assert.deepEqual(new Set(loom.sent.map((l) => l.body)), new Set(['Did you get this one?']));
		// the ledger shows it landed: the box empties and the line goes quiet
		const parts = fixture();
		parts.index.closed_drafts = [...ids];
		loom.set(reindex(parts));
		await page.waitForFunction(() => !document.querySelector('#say').value);
		await page.waitForFunction(() => !document.querySelector('#compose [role="status"]'));
		assert.doesNotMatch(await page.locator('#compose').textContent(), raw);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('a lost answer is tried again until the server answers, and then the box clears', async () => {
	const B = await open({ viewport: PHONE });
	try {
		const { page, loom } = B;
		let fail = 2;
		await page.route(LETTERS, async (route) => {
			if (fail-- > 0) return route.abort('failed');
			await route.continue();
		});
		await page.locator('#say').fill('Second try lands');
		await page.getByRole('button', { name: 'send', exact: true }).click();
		await page.waitForFunction(() => !document.querySelector('#say').value, null, {
			timeout: 15_000
		});
		assert.equal(loom.sent.length, 1);
		assert.equal(loom.sent[0].body, 'Second try lands');
		assert.equal(await line(page).count(), 0);
	} finally {
		await B.close();
	}
});

test('a refusal says so in plain words and keeps the text; nothing is tried again', async () => {
	const B = await open({ viewport: PHONE });
	try {
		const { page } = B;
		let calls = 0;
		await page.route(LETTERS, (route) => {
			calls++;
			return route.fulfill({
				status: 400,
				contentType: 'application/json',
				body: JSON.stringify({ error: 'unknown thread' })
			});
		});
		await page.locator('#say').fill('To a thread that went away');
		await page.getByRole('button', { name: 'send', exact: true }).click();
		await page.waitForFunction(() => document.querySelector('#compose [role="status"]'));
		assert.equal(await line(page).textContent(), 'not sent: unknown thread');
		assert.equal(await page.locator('#say').inputValue(), 'To a thread that went away');
		await page.waitForTimeout(2500);
		assert.equal(calls, 1);
	} finally {
		await B.close();
	}
});

test('a draft that cannot be saved is never a send error, and the letter still goes', async () => {
	const B = await open({ viewport: PHONE });
	try {
		const { page, loom } = B;
		await page.route('**/v1/loom/drafts', (route) => route.abort('failed'));
		await page.locator('#say').fill('A thought for later');
		await page.getByRole('button', { name: 'Stash this message' }).click();
		await page.waitForFunction(() => document.querySelector('#compose .note'));
		assert.equal(await page.locator('#compose .err').count(), 0);
		assert.doesNotMatch(await page.locator('#compose').textContent(), raw);
		assert.match(await page.locator('#compose .note').textContent(), /kept on this device/);
		await page.locator('#say').fill('Sent now');
		await page.getByRole('button', { name: 'send', exact: true }).click();
		await waitFor(() => loom.sent.length === 1);
		assert.equal(loom.sent[0].body, 'Sent now');
		await page.waitForFunction(() => !document.querySelector('#say').value);
		assert.equal(await page.locator('#compose .err').count(), 0);
	} finally {
		await B.close();
	}
});

test('a letter landing while he types waits for his pause; what he typed stays as typed', async () => {
	const B = await open({ viewport: PHONE });
	try {
		const { page, loom } = B;
		const parts = fixture();
		const inbox = parts['thread/inbox'];
		inbox.letters = [
			...inbox.letters,
			{ ...inbox.letters.at(-1), id: 'letter:mine:landed', at: '2026-10-27T12:00:00Z', body: 'landed' }
		];
		await page.locator('#say').click();
		const typing = page.keyboard.type('a sentence typed at a phone pace, key by key', { delay: 60 });
		await page.waitForTimeout(400);
		loom.set(reindex(parts));
		await page.waitForTimeout(1500);
		assert.equal(await page.locator('[data-letter="letter:mine:landed"]').count(), 0);
		await typing;
		await page.locator('[data-letter="letter:mine:landed"]').first().waitFor({ state: 'attached' });
		assert.equal(
			await page.locator('#say').inputValue(),
			'a sentence typed at a phone pace, key by key'
		);
	} finally {
		await B.close();
	}
});

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 390px a tap on a stashed message brings it back, and with text in the box the two swap`, async () => {
		const B = await open({ browserType, viewport: PHONE });
		try {
			const { page } = B;
			const editor = page.locator('#say');
			const row = (text) => page.locator('.draft-pick').filter({ hasText: text });
			await editor.fill('First thought');
			assert.equal(
				await page.getByRole('button', { name: 'Stash this message' }).textContent(),
				'stash'
			);
			await page.getByRole('button', { name: 'Stash this message' }).click();
			assert.equal(await editor.inputValue(), '');
			// leave the composer; the shelf folds to its count
			await page.mouse.click(200, 300);
			await page.getByRole('button', { name: '1 draft' }).click();
			// the box is empty: the stashed message becomes the one in the box
			await row('First thought').click();
			assert.equal(await editor.inputValue(), 'First thought');
			await page.getByRole('button', { name: 'Stash this message' }).click();
			await editor.fill('Second thought');
			// text in the box: a tap swaps the two
			await row('First thought').click();
			assert.equal(await editor.inputValue(), 'First thought');
			await row('Second thought').waitFor();
			assert.equal(await row('First thought').getAttribute('aria-pressed'), 'true');
			await row('Second thought').click();
			assert.equal(await editor.inputValue(), 'Second thought');
			await row('First thought').waitFor();
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

// a finger on the box: down at y0, up at y1 after ms (TouchEvent, as Safari sends it)
const swipe = (page, y0, y1, ms = 150, dx = 0) =>
	page.evaluate(
		async ([y0, y1, ms, dx]) => {
			const ta = document.querySelector('#say');
			const r = ta.getBoundingClientRect();
			const x = r.left + r.width / 2;
			const at = (y, x2 = x) => new Touch({ identifier: 1, target: ta, clientX: x2, clientY: y });
			ta.dispatchEvent(new TouchEvent('touchstart', { touches: [at(y0)], changedTouches: [at(y0)], bubbles: true }));
			await new Promise((r) => setTimeout(r, ms));
			ta.dispatchEvent(new TouchEvent('touchend', { touches: [], changedTouches: [at(y1, x + dx)], bubbles: true }));
		},
		[y0, y1, ms, dx]
	);

test('a clear swipe up on the box stashes it; a slow drag, a sideways one or a long message mid-read does not', async () => {
	const B = await open({ viewport: PHONE });
	try {
		const { page } = B;
		const editor = page.locator('#say');
		const box = await editor.boundingBox();
		const low = box.y + box.height - 4;
		await editor.fill('Swiped away');
		await swipe(page, low, low - 120, 700 + 100);
		await swipe(page, low, low - 80, 150, 90);
		assert.equal(await editor.inputValue(), 'Swiped away');
		await swipe(page, low, low - 100);
		await page.waitForFunction(() => !document.querySelector('#say').value);
		await page.locator('.draft-pick').filter({ hasText: 'Swiped away' }).waitFor();
		// a long message whose end is below: the swipe reads it
		await editor.fill(Array.from({ length: 30 }, (_, i) => 'line ' + i).join('\n'));
		await editor.evaluate((el) => (el.scrollTop = 0));
		await swipe(page, low, low - 100);
		assert.match(await editor.inputValue(), /^line 0/);
		// read to its end, the same swipe stashes it
		await editor.evaluate((el) => (el.scrollTop = el.scrollHeight));
		await swipe(page, low, low - 100);
		await page.waitForFunction(() => !document.querySelector('#say').value);
	} finally {
		await B.close();
	}
});

async function waitFor(ok, ms = 10_000) {
	const end = Date.now() + ms;
	while (!ok()) {
		if (Date.now() > end) throw new Error('timed out');
		await new Promise((r) => setTimeout(r, 50));
	}
}
