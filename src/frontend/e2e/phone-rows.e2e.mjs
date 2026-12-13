import { webkit } from 'playwright';
import { test } from 'node:test';
import { ok, equal } from 'node:assert/strict';
import { join } from 'node:path';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const viewport = { width: 375, height: 812 };
const shot = async (page, name) => {
	if (process.env.BRNRD_BOARD_SHOTS)
		await page.screenshot({ path: join(process.env.BRNRD_BOARD_SHOTS, name + '.png') });
};
async function contained(list, selector) {
	const rows = await list.locator(selector).evaluateAll((els) =>
		els.map((el) => {
			const r = el.getBoundingClientRect();
			const bottom = Math.max(
				r.top,
				...[...el.children].map((c) => c.getBoundingClientRect().bottom)
			);
			return {
				top: r.top,
				bottom: r.bottom,
				contentBottom: bottom,
				text: el.textContent.slice(0, 60)
			};
		})
	);
	ok(rows.length, selector + ' has rows');
	for (let i = 0; i < rows.length; i++) {
		const r = rows[i];
		ok(r.bottom + 1 >= r.contentBottom, JSON.stringify(r));
		if (i) ok(rows[i - 1].bottom <= r.top + 1, 'rows do not overlap');
	}
}

test('phone goals and every Yours and Made section keep their content height', async () => {
	const parts = fixture();
	for (const part of Object.values(parts)) {
		for (const call of part?.board?.calls ?? [])
			call.line = 'Long work to review with enough detail to fill the screen. '.repeat(30);
	}
	parts['thread/golf'].wishes[0].results[0].kind = 'pr';
	parts.index.goals = ['earning', 'growth', 'ownership'].map((id) => ({
		id,
		stands:
			'A long standing description that must occupy two full lines on a phone, with more words to fill the second line.',
		next: '',
		now: '',
		stake: ''
	}));
	const B = await open({ parts: reindex(parts), viewport, browserType: webkit });
	try {
		const list = B.page.locator('#overview .messages');
		equal(await list.locator('.phone-goal').count(), 3);
		ok(await list.evaluate((e) => e.scrollHeight > e.clientHeight), 'content fills the scroller');
		await shot(B.page, 'yours');
		for (const goal of await list.locator('.phone-goal').all()) {
			const text = await goal.locator('.goal-stands').evaluate((e) => ({
				height: e.clientHeight,
				line: parseFloat(getComputedStyle(e).lineHeight)
			}));
			ok(
				text.height >= text.line * 2 - 1,
				`two-line goal text has ${text.height}px, needs ${text.line * 2}px`
			);
		}
		await contained(list, '.phone-goal');
		await contained(list, ':scope > *');
		ok(
			(await list.locator('.call-group').allTextContents()).some((s) =>
				s.includes('Things only you have')
			),
			'Yours includes asks'
		);
		ok(await list.locator('.news-line').count(), 'Yours includes news');
		await list.evaluate((e) => (e.scrollTop = e.scrollHeight));
		await shot(B.page, 'yours-bottom');
		await B.page.locator('[data-phone-place="made"]').click();
		await list.locator('.chips').waitFor();
		await contained(list, ':scope > *');
		await list.locator('.made-row').first().click();
		await contained(list, ':scope > *');
		await shot(B.page, 'made');
	} finally {
		await B.close();
	}
});

test('phone goal attempts line sits inside its row, under the goal text, above the next row', async () => {
	const parts = fixture();
	const attempt = (wish, overdue) => ({
		wish,
		line: 'Free watched first runs with the three warm leads',
		expect: 'one call booked within seven days of the send',
		by: '2026-12-18T00:00:00Z',
		cost: 'two evenings',
		because: 'they said yes',
		overdue,
		moved: 0
	});
	const verdict = (wish, hit) => ({
		wish,
		line: 'Cold mail',
		expect: 'one person names a task',
		by: '2026-12-12T00:00:00Z',
		verdict: 'stop',
		hit,
		came: 'two replies, both no',
		at: '2026-12-13T12:00:00Z'
	});
	const stands =
		'A long standing description that must occupy two full lines on a phone, with more words to fill the second line.';
	parts.index.goals = [
		{
			id: 'growth',
			stands,
			next: '',
			now: '',
			stake: '',
			trying: [attempt('w-a', true), attempt('w-b', false)],
			judged: [verdict('w-c', false), verdict('w-d', true)],
			score: { judged: 3, hit: 1 }
		},
		{
			id: 'earning',
			stands,
			next: '',
			now: '',
			stake: '',
			trying: [],
			judged: [],
			score: { judged: 0, hit: 0 }
		},
		// from a loom before attempts: no line at all
		{ id: 'ownership', stands, next: '', now: '', stake: '' }
	];
	const B = await open({ parts: reindex(parts), viewport, browserType: webkit });
	try {
		const list = B.page.locator('#overview .messages');
		const goals = list.locator('.phone-goal');
		equal(await goals.count(), 3);
		await shot(B.page, 'goal-attempts');
		const boxes = await goals.evaluateAll((els) =>
			els.map((el) => {
				const box = (e) => {
					if (!e) return null;
					const r = e.getBoundingClientRect();
					return { top: r.top, bottom: r.bottom, left: r.left, right: r.right, h: r.height };
				};
				return {
					row: box(el),
					stands: box(el.querySelector('.goal-stands')),
					attempts: box(el.querySelector('.goal-attempts'))
				};
			})
		);
		const [growth, earning, ownership] = boxes;
		ok(growth.attempts && earning.attempts, 'both goals with attempts draw the line');
		equal(ownership.attempts, null, 'a goal from a loom before attempts draws none');
		equal(
			await goals.nth(0).locator('.goal-attempts').textContent(),
			'1 overdue · 1 trying · came true 1 of 3'
		);
		equal(await goals.nth(1).locator('.goal-attempts').textContent(), 'no open attempt');
		for (const g of [growth, earning]) {
			const { row, stands: s, attempts: a } = g;
			ok(a.h > 0, `attempts line has height: ${JSON.stringify(a)}`);
			ok(a.top + 1 >= s.bottom, `attempts line under the goal text: ${JSON.stringify(g)}`);
			ok(
				a.top + 1 >= row.top && a.bottom <= row.bottom + 1,
				`attempts line inside its row: ${JSON.stringify(g)}`
			);
			ok(a.left + 1 >= row.left && a.right <= row.right + 1, 'attempts line within the width');
		}
		for (let i = 1; i < boxes.length; i++)
			ok(
				boxes[i - 1].row.bottom <= boxes[i].row.top + 1,
				`goal row ${i} starts below row ${i - 1}`
			);
		await contained(list, '.phone-goal');
	} finally {
		await B.close();
	}
});

test('phone draft save failure leaves a usable write box and a separate status line', async () => {
	const B = await open({ viewport, browserType: webkit });
	try {
		await B.page.route('**/v1/loom/drafts', (route) =>
			route.fulfill({
				status: 503,
				body: '{"error":"test draft save unavailable"}',
				contentType: 'application/json'
			})
		);
		await B.page.evaluate(() => window.__board.go('inbox'));
		await B.page.locator('.conversation-sheet').waitFor();
		const form = B.page.locator('#compose:visible');
		await form.locator('textarea').fill('hello');
		await form.locator('.note').waitFor();
		await form.locator('textarea').fill('');
		await shot(B.page, 'draft-note');
		const box = await form.locator('textarea').boundingBox();
		const send = await form.locator('.send').boundingBox();
		const note = await form.locator('.note').boundingBox();
		ok(box.width >= 160, `write box width ${box.width} >= 160`);
		ok(box.x + box.width <= send.x || box.y + box.height <= send.y, 'send clears the write box');
		ok(
			note.y >= Math.max(box.y + box.height, send.y + send.height),
			'status occupies its own line'
		);
	} finally {
		await B.close();
	}
});
