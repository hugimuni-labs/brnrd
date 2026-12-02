// The conversation at his scale (his phone, 2026-11-30: 5271 letters held, typing seconds behind). It mounts a window of
// what it holds, the newest roots with their replies, so the page stays small however much is held. A change that draws
// every held letter again goes red here: on the window's commit, 5,017 letters held mounted 125 of them in 1,340
// elements and one full relayout took 13-30 ms at 6x CPU throttle; before it, 5,017 letters, 42,155 elements and
// 428-463 ms. Key-to-paint did not reproduce off a phone, so the guard is on what scales: elements and relayout.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

// The conversation column stands from 800 px; a phone opens the brnrd chat instead, which pages its history from the
// conversation parts (you-and-me.e2e.mjs). The column's window is guarded where the column is drawn.
const MID = { width: 1000, height: 844 };
const HELD = 5000;
const CONV = '[data-column="inbox"] .messages';

function big() {
	const parts = fixture();
	const ib = parts['thread/inbox'];
	for (let i = 0; i < HELD; i++) {
		const person = i % 3 === 0;
		ib.letters.push({
			id: `letter:pad:${i}`,
			at: at(100 + i),
			threads: ['inbox'],
			from: person ? 'person:ada' : 's-pad-0001',
			to: 'inbox',
			person,
			...(i % 5 === 1 ? { re: `letter:pad:${i - 1}` } : {}),
			body: `letter ${i}: ` + 'some words about the work in hand. '.repeat(1 + (i % 4))
		});
	}
	ib.count = ib.letters.length;
	return reindex(parts);
}

// Hold every letter, as a phone that scrolled and synced for weeks does.
async function holdAll(B) {
	await B.show('inbox');
	for (let i = 0; i < 60; i++)
		if (!(await B.page.evaluate(() => window.__board.older('inbox')))) break;
	await B.page.waitForFunction((n) => window.__board.letters.length > n, HELD);
}

const mounted = (page) => page.locator(`${CONV} [data-letter]`).count();

test('5,000 letters held: the conversation mounts a window, and a relayout stays cheap', async () => {
	const B = await open({ parts: big(), viewport: MID });
	try {
		const { page } = B;
		await holdAll(B);
		const n = await mounted(page);
		assert.ok(n > 50 && n < 400, `mounted ${n} letters`);
		const els = await page.evaluate(
			(s) => document.querySelector(s).querySelectorAll('*').length,
			CONV
		);
		assert.ok(els < 4000, `conversation holds ${els} elements`);
		const newest = `letter:pad:${HELD - 1}`;
		assert.equal(await page.locator(`[data-letter="${newest}"]`).count(), 1);
		const cdp = await page.context().newCDPSession(page);
		await cdp.send('Emulation.setCPUThrottlingRate', { rate: 6 });
		const ms = [];
		for (let i = 1; i <= 3; i++)
			ms.push(
				await page.evaluate((i) => {
					const t = performance.now();
					document.documentElement.style.fontSize = 16 + (i % 2) * 0.5 + 'px';
					void document.body.offsetHeight;
					return performance.now() - t;
				}, i)
			);
		await cdp.send('Emulation.setCPUThrottlingRate', { rate: 1 });
		ms.sort((a, b) => a - b);
		assert.ok(ms[1] < 150, `one relayout took ${ms.map(Math.round)} ms at 6x`);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('scrolled to the top, older held letters mount above and the reader keeps the letter they were on', async () => {
	const B = await open({ parts: big(), viewport: MID });
	try {
		const { page } = B;
		await holdAll(B);
		const before = await mounted(page);
		const first = await page.locator(`${CONV} [data-letter]`).first().getAttribute('data-letter');
		await page.$eval(CONV, (p) => (p.scrollTop = 0));
		await page.waitForFunction(
			([s, n]) => document.querySelectorAll(`${s} [data-letter]`).length > n,
			[CONV, before]
		);
		// the letter that was at the top is still in view, not pushed down by what mounted above it
		const top = await page.$eval(CONV, (p) => p.getBoundingClientRect().top);
		const y = await page
			.locator(`[data-letter="${first}"]`)
			.evaluate((e) => e.getBoundingClientRect().top);
		assert.ok(Math.abs(y - top) < 400, `the letter read moved to ${y - top} px`);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('landing on a letter weeks back mounts it and shows it; back at the newest the window shrinks again', async () => {
	const B = await open({ parts: big(), viewport: MID });
	try {
		const { page } = B;
		await holdAll(B);
		const old = 'letter:pad:11';
		assert.equal(await page.locator(`[data-letter="${old}"]`).count(), 0);
		assert.equal(await page.evaluate((id) => window.__board.openThing(id), old), true);
		const row = page.locator(`[data-letter="${old}"]`);
		await row.waitFor();
		const pane = await page.$eval(CONV, (p) => {
			const r = p.getBoundingClientRect();
			return [r.top, r.bottom];
		});
		const box = await row.evaluate((e) => e.getBoundingClientRect().top);
		assert.ok(box >= pane[0] - 1 && box <= pane[1], `landed letter at ${box}, pane ${pane}`);
		// a reply's root mounts with it: the letter it answers is there too
		assert.equal(await page.locator('[data-letter="letter:pad:10"]').count(), 1);
		await page.$eval(CONV, (p) => (p.scrollTop = p.scrollHeight));
		await page.waitForFunction(
			(s) => document.querySelectorAll(`${s} [data-letter]`).length < 400,
			CONV
		);
		assert.equal(await row.count(), 0);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('the top jump goes to the oldest letter held', async () => {
	const B = await open({ parts: big(), viewport: MID });
	try {
		const { page } = B;
		await holdAll(B);
		await page.$eval(CONV, (p) => (p.scrollTop = p.scrollHeight - p.clientHeight - 2000));
		const top = page.getByRole('button', { name: 'to the top' });
		await top.click();
		const oldest = await page.evaluate(() => window.__board.letters[0].id);
		await page.locator(`[data-letter="${oldest}"]`).waitFor();
		assert.ok((await page.$eval(CONV, (p) => p.scrollTop)) < 40);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

// A letter arriving into the conversation while it is windowed (the inbox's review of #2920).
const deliver = async (B, parts, l) => {
	parts['thread/inbox'].letters.push({ threads: ['inbox'], to: 'inbox', ...l });
	parts['thread/inbox'].count++;
	B.loom.set(reindex(parts));
	await B.page.waitForFunction((id) => window.__board.letters.some((x) => x.id === id), l.id, {
		timeout: 30_000
	});
};

for (const browserType of [webkit, chromium]) {
	test(`${browserType.name()}: a reply today to a letter weeks back is mounted, under the letter it answers`, async () => {
		const parts = big();
		const B = await open({ parts, browserType, viewport: MID });
		try {
			const { page } = B;
			await holdAll(B);
			assert.equal(await page.locator('[data-letter="letter:pad:20"]').count(), 0);
			await deliver(B, parts, {
				id: 'letter:pad:reply-today',
				at: at(100 + HELD + 1),
				from: 's-pad-0001',
				person: false,
				re: 'letter:pad:20',
				body: 'an answer to a letter weeks back'
			});
			const reply = page.locator('[data-letter="letter:pad:reply-today"]');
			await reply.waitFor();
			assert.equal(await page.locator('[data-letter="letter:pad:20"]').count(), 1);
			assert.ok((await mounted(page)) < 400);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: a reader scrolled up stays on his letter while a new one arrives`, async () => {
		const parts = big();
		const B = await open({ parts, browserType, viewport: MID });
		try {
			const { page } = B;
			await holdAll(B);
			await page.$eval(CONV, (p) => (p.scrollTop = p.scrollHeight - p.clientHeight - 3000));
			await page.waitForFunction(() => window.__board.away.has('inbox'));
			const countBeforeWiden = await mounted(page);
			await page.$eval(CONV, (p) => (p.scrollTop = 0));
			await page.waitForFunction(
				([selector, count]) =>
					document.querySelectorAll(`${selector} [data-letter]`).length > count,
				[CONV, countBeforeWiden]
			);
			const first = await page.locator(`${CONV} [data-letter]`).first().getAttribute('data-letter');
			const on = await page.$eval(CONV, (p) => {
				const top = p.getBoundingClientRect().top;
				const el = [...p.querySelectorAll('[data-letter]')].find(
					(e) => e.getBoundingClientRect().top > top + 50
				);
				return el.dataset.letter;
			});
			const y = () =>
				page.locator(`[data-letter="${on}"]`).evaluate((e) => e.getBoundingClientRect().top);
			const before = await y();
			for (let i = 1; i <= 3; i++)
				await deliver(B, parts, {
					id: `letter:pad:new-${i}`,
					at: at(100 + HELD + i),
					from: 's-pad-0001',
					person: false,
					body: `a new letter ${i}`
				});
			await page.waitForTimeout(300);
			assert.equal(
				await page.locator(`${CONV} [data-letter]`).first().getAttribute('data-letter'),
				first,
				'the widened window keeps its first letter'
			);
			assert.equal(await y(), before, 'the letter he was reading did not move');
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}
