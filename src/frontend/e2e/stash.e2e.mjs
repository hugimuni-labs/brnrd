// The composer on a phone (his letters of 2026-11-30, brnrd#2915's drafts in use): a send whose answer is lost keeps
// the text and tries again under one send id, a draft that cannot be saved is never a send error, the stash button,
// a stashed message taken back by a tap, a swipe up that stashes, and a send that opens the conversation it went to.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const PHONE = { width: 390, height: 844 };
// the conversation column stands from 800 px; a phone opens the brnrd chat as its own screen instead (chat.e2e.mjs)
const MID = { width: 1000, height: 844 };
const chat = (page) => page.getByRole('region', { name: 'brnrd', exact: true });
const chatAtNewest = (page) =>
	page.waitForFunction(() => {
		const p = document.querySelector('.conversation-sheet .messages');
		return p && p.scrollHeight - p.clientHeight - p.scrollTop < 40;
	});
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
		await page.getByRole('button', { name: /^send(?: to .+)?$/ }).click();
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
		await page.getByRole('button', { name: /^send(?: to .+)?$/ }).click();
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
		await page.getByRole('button', { name: /^send(?: to .+)?$/ }).click();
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
		await page.getByRole('button', { name: /^send(?: to .+)?$/ }).click();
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
			{
				...inbox.letters.at(-1),
				id: 'letter:mine:landed',
				at: '2026-10-27T12:00:00Z',
				body: 'landed'
			}
		];
		await page.locator('#say').click();
		const typing = page.keyboard.type('a sentence typed at a phone pace, key by key', {
			delay: 60
		});
		await page.waitForTimeout(400);
		loom.set(reindex(parts));
		await page.waitForTimeout(1500);
		// a phone draws no conversation column: the board's model is where the letter lands
		const landed = () => window.__board.model.byId.has('letter:mine:landed');
		assert.equal(await page.evaluate(landed), false);
		await typing;
		await page.waitForFunction(landed);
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
			// the message in the box is never on the shelf
			assert.equal(await row('First thought').count(), 0);
			await row('Second thought').click();
			assert.equal(await editor.inputValue(), 'Second thought');
			await row('First thought').waitFor();
			assert.equal(await row('Second thought').count(), 0);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

// His phone, 2026-11-30 12:17Z: with a message typed, a drop on a stashed one deleted the typed one. The box's own
// text is saved after a pause; it must never join the shelf, where it pushed the stashed row up under his finger.
for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 390px with a message typed, drop on a stashed one drops that one and nothing else`, async () => {
		const B = await open({ browserType, viewport: PHONE });
		try {
			const { page } = B;
			const editor = page.locator('#say');
			const row = (text) => page.locator('.draft-pick').filter({ hasText: text });
			await editor.fill('Stashed one');
			await page.getByRole('button', { name: 'Stash this message' }).click();
			await row('Stashed one').waitFor();
			await editor.fill('Typed now');
			// where his finger goes: the drop beside the stashed message, as it stood when he aimed
			const drop = await page.getByRole('button', { name: 'Drop draft Stashed one' }).boundingBox();
			// the pause that saves what is in the box, and past it
			await page.waitForTimeout(7000);
			assert.equal(await row('Typed now').count(), 0, 'the typed message is not on the shelf');
			assert.deepEqual(
				await page.getByRole('button', { name: 'Drop draft Stashed one' }).boundingBox(),
				drop,
				'the stashed row has not moved under his finger'
			);
			await page.mouse.click(drop.x + drop.width / 2, drop.y + drop.height / 2);
			await page.waitForFunction(() => !document.querySelector('.draft-pick'));
			await page.waitForTimeout(300);
			assert.equal(await editor.inputValue(), 'Typed now');
			const stashed = B.loom.drafts.find((d) => d.body === 'Stashed one').id;
			assert.deepEqual(
				B.loom.drafts.filter((d) => d.drop).map((d) => d.id),
				[stashed]
			);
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
			ta.dispatchEvent(
				new TouchEvent('touchstart', { touches: [at(y0)], changedTouches: [at(y0)], bubbles: true })
			);
			await new Promise((r) => setTimeout(r, ms));
			ta.dispatchEvent(
				new TouchEvent('touchend', { touches: [], changedTouches: [at(y1, x + dx)], bubbles: true })
			);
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

// a conversation long enough to scroll: 300 letters of his before the fixture's own
function long() {
	const parts = fixture();
	const inbox = parts['thread/inbox'];
	const filler = Array.from({ length: 300 }, (_, i) => ({
		threads: ['inbox'],
		id: `letter:mine:old${i}`,
		at: at(-1000 + i),
		from: 'person:ada',
		to: 'inbox',
		person: true,
		body: `an older letter, number ${i}`
	}));
	inbox.letters = [...filler, ...inbox.letters];
	return reindex(parts);
}
const pane = (page, col) =>
	page.evaluate((col) => {
		const p = document.querySelector(`[data-column="${col}"] .messages`);
		return { top: p.scrollTop, end: p.scrollHeight - p.clientHeight - p.scrollTop < 40 };
	}, col);
const inView = (page, sel) =>
	page.evaluate((sel) => {
		const e = [...document.querySelectorAll(sel)].at(-1);
		if (!e) return false;
		const r = e.getBoundingClientRect();
		return r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth;
	}, sel);

test('at 1000px the conversation opens at its newest, even with a scroll saved weeks back', async () => {
	const B = await open({ viewport: MID, parts: long() });
	try {
		const { page } = B;
		await page.addInitScript(() => {
			if (sessionStorage.getItem('seeded')) return;
			sessionStorage.setItem('seeded', '1');
			localStorage.setItem(
				'board.place',
				JSON.stringify({ sel: null, selCol: null, open: [], x: 0, opened: null, y: { inbox: 200 } })
			);
		});
		await page.reload();
		await page.waitForSelector('.brd:not([data-partial]) [data-column="inbox"]', {
			state: 'attached'
		});
		await page.evaluate(() => window.__board.go('inbox'));
		await page.waitForFunction(() => {
			const p = document.querySelector('[data-column="inbox"] .messages');
			return p.scrollHeight - p.clientHeight - p.scrollTop < 40;
		});
		assert.ok(await inView(page, '[data-column="inbox"] [data-letter="s-test-hote7/a8"]'));
	} finally {
		await B.close();
	}
});

test('at 1000px two small jumps reach the top and the newest letter', async () => {
	const B = await open({ viewport: MID, parts: long() });
	try {
		const { page } = B;
		await page.evaluate(() => window.__board.go('inbox'));
		const col = page.locator('[data-column="inbox"]');
		await col.getByRole('button', { name: 'to the top' }).click();
		await page.waitForFunction(
			() => document.querySelector('[data-column="inbox"] .messages').scrollTop < 40
		);
		// the oldest letter held: the page holds the newest 200 of 316
		assert.ok(await inView(page, '[data-letter="letter:mine:old116"]'));
		await page.waitForTimeout(500);
		assert.ok((await pane(page, 'inbox')).top < 40, 'the jump loads nothing older under him');
		await col.getByRole('button', { name: 'to the top' }).waitFor({ state: 'detached' });
		await col.getByRole('button', { name: 'to the newest letter' }).click();
		await page.waitForFunction(() => {
			const p = document.querySelector('[data-column="inbox"] .messages');
			return p.scrollHeight - p.clientHeight - p.scrollTop < 40;
		});
		await col.getByRole('button', { name: 'to the newest letter' }).waitFor({ state: 'detached' });
	} finally {
		await B.close();
	}
});

test('at 390px a send from the overview opens the conversation with the letter at the bottom; back returns as it was', async () => {
	const B = await open({ viewport: PHONE, parts: long() });
	try {
		const { page } = B;
		const ov = page.locator('#overview .messages[aria-label="Yours"]');
		await ov.evaluate((p) => (p.scrollTop = 60));
		const before = await ov.evaluate((p) => p.scrollTop);
		await page.locator('#say').fill('Seen landing');
		await page.getByRole('button', { name: /^send(?: to .+)?$/ }).click();
		await chat(page).locator('[data-letter="letter:test:1"]').waitFor();
		await chatAtNewest(page);
		assert.ok(await inView(page, '.conversation-sheet [data-letter="letter:test:1"]'));
		await chat(page).getByRole('button', { name: 'Back', exact: true }).click();
		await chat(page).waitFor({ state: 'detached' });
		assert.equal(await page.evaluate(() => document.getElementById('board').scrollLeft), 0);
		assert.equal(await ov.evaluate((p) => p.scrollTop), before);
	} finally {
		await B.close();
	}
});

test('at 390px send in the conversation opened from a thread stays in the conversation; back returns to the thread', async () => {
	const parts = long();
	const thread = parts['thread/bravo'];
	// Give the sheet meaningful overflow even after the composer clears the draft.
	thread.letters.push(
		...parts['thread/inbox'].letters.slice(0, 20).map((letter) => ({
			...letter,
			id: letter.id + ':bravo',
			threads: ['bravo'],
			to: 'thread:bravo'
		}))
	);
	const B = await open({ viewport: PHONE, parts: reindex(parts) });
	try {
		const { page } = B;
		await page.evaluate(() => window.__board.go('bravo'));
		await page.waitForFunction(() => window.__board.onScreen === 'bravo');
		const bravo = page.locator('[data-column="bravo"] .messages');
		await bravo.evaluate((p) => (p.scrollTop = 30));
		const before = await bravo.evaluate((p) => p.scrollTop);
		assert.equal(before, 30);
		await page.locator('[data-sheet="bravo"] #compose .face').click();
		const conversation = chat(page);
		await conversation.locator('#say').fill('Written in brnrd');
		await conversation.getByRole('button', { name: 'send', exact: true }).click();
		await chat(page).locator('[data-letter="letter:test:1"]').waitFor();
		await chatAtNewest(page);
		assert.equal(B.loom.sent[0].thread, undefined);
		await chat(page).getByRole('button', { name: 'Back', exact: true }).click();
		await chat(page).waitFor({ state: 'detached' });
		await page.waitForFunction(() => window.__board.onScreen === 'bravo');
		assert.ok(
			Math.abs(
				await page.locator('[data-column="bravo"]').evaluate((c) => c.getBoundingClientRect().left)
			) < 2
		);
		assert.equal(await bravo.evaluate((p) => p.scrollTop), before);
	} finally {
		await B.close();
	}
});

test('the jumps leave the conversation where it stands: thread to thread on a phone, and still there on a desktop', async () => {
	const B = await open({ viewport: PHONE, parts: long() });
	try {
		const { page } = B;
		// thread to thread on a phone: each lands on the one asked for, and the conversation opens as the brnrd chat
		await page.locator('.fixed.inset-0.z-100').waitFor({ state: 'detached' });
		await page.evaluate(() => window.__board.go('inbox'));
		await chat(page).waitFor();
		await chat(page).getByRole('button', { name: 'Back', exact: true }).click();
		await chat(page).waitFor({ state: 'detached' });
		for (const id of ['bravo', 'alpha', 'bravo']) {
			await page.evaluate((id) => window.__board.go(id), id);
			await page.waitForFunction(
				(id) =>
					Math.abs(document.querySelector(`[data-column="${id}"]`).getBoundingClientRect().left) <
						2 && window.__board.opened === id,
				id
			);
			// and it stays there once the scroll has come to rest
			await page.waitForTimeout(400);
			assert.equal(await page.evaluate(() => window.__board.opened), id);
		}
		await page.setViewportSize({ width: 1440, height: 900 });
		await page.evaluate(() => window.__board.go('inbox'));
		await page.locator('[data-column="inbox"]').getByRole('button', { name: 'to the top' }).click();
		await page.waitForFunction(
			() => document.querySelector('[data-column="inbox"] .messages').scrollTop < 40
		);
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

// His 12089 and the rule after the delete bug (2026-11-30): with another message waiting, the one being typed has a row
// of its own, a one-line preview read from the box. It appears on the first key, moves no stashed row, and its drop is
// the only control that removes typed text.
for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 390px the message being typed has its own row, and it moves no stashed row`, async () => {
		const B = await open({ browserType, viewport: PHONE });
		try {
			const { page } = B;
			const editor = page.locator('#say');
			const now = page.getByRole('button', { name: 'The message you are writing', exact: true });
			const stashedDrop = page.getByRole('button', { name: 'Drop draft Alone', exact: true });
			// alone in the box, a message has no row
			await editor.pressSequentially('Alone');
			assert.equal(await now.count(), 0);
			await page.getByRole('button', { name: 'Stash this message' }).click();
			await stashedDrop.waitFor();
			const before = await stashedDrop.boundingBox();
			await editor.pressSequentially('T');
			await now.waitFor();
			assert.equal(await now.locator('span').textContent(), 'T');
			await editor.pressSequentially('yped');
			assert.deepEqual(
				await stashedDrop.boundingBox(),
				before,
				'one line: the stashed row stayed put'
			);
			// the composer: the box, and from its second line on a phone the button row beneath it (Composer's `multi`)
			const form = editor.locator('xpath=ancestor::form');
			const oneLine = (await form.boundingBox()).height;
			await editor.press('Enter');
			await editor.pressSequentially('now');
			assert.equal(await now.locator('span').textContent(), 'Typed now');
			// a second line grows the composer (P2): the row rises by exactly that much, its x, width and height unchanged
			const grew = (await form.boundingBox()).height - oneLine;
			assert.ok(grew > 0, 'a second line grows the composer');
			const risen = { ...before, y: before.y - grew };
			assert.deepEqual(
				await stashedDrop.boundingBox(),
				risen,
				'two lines: the row rose by the growth'
			);
			await page.waitForTimeout(7000);
			assert.deepEqual(await stashedDrop.boundingBox(), risen, 'and stays there past the save');
			assert.equal(await now.count(), 1);
			await page.getByRole('button', { name: 'Drop the message you are writing' }).click();
			await page.waitForFunction(() => !document.querySelector('#say').value);
			assert.equal(await now.count(), 0);
			assert.equal(await stashedDrop.count(), 1, 'the stashed message is still there');
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}
