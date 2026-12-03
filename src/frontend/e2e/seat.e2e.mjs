// His 12400: the conversation bar says who is in the seat, after the name, small and grey: face, brnrd, then the
// engine with its model and the state (b°o°d brnrd · Claude Fable · working). The model is the one a person knows,
// never a raw id; unknown, the engine alone; nobody in the seat, only the resting state. Same at 390 on one line.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const seated = (presence) => {
	const parts = fixture();
	parts.index.presence = presence;
	return reindex(parts);
};
const CASES = [
	[
		'model known',
		{ state: 'working', body: 'claude/fable', shell: 'claude' },
		'brnrd · Claude Fable · working'
	],
	[
		'model unknown',
		{ state: 'working', body: 'claude', shell: 'claude' },
		'brnrd · Claude · working'
	],
	[
		'nobody in the seat',
		{ state: 'empty', last_body: 'claude/fable', shell: 'claude' },
		'brnrd · resting'
	]
];
const bar = (text) => text.replace(/\s+/g, ' ').trim();
const shots = process.env.BRNRD_SEAT_SHOTS;

for (const [name, presence, line] of CASES) {
	test(`at 1280 the chat's bar names the seat: ${name}`, async () => {
		const B = await open({ parts: seated(presence), viewport: { width: 1280, height: 860 } });
		try {
			const head = B.page.locator('.desk-chat .chat-head');
			await head.locator('[data-seat]').waitFor();
			const text = bar(
				await head.evaluate((el) =>
					[el.querySelector('h2'), el.querySelector('[data-seat]')]
						.map((n) => n?.textContent ?? '')
						.join(' ')
				)
			);
			assert.equal(text, line);
			assert.doesNotMatch(text, /claude\/|claude-/, 'never a raw id');
			const size = await head
				.locator('[data-seat]')
				.evaluate((el) => parseFloat(getComputedStyle(el).fontSize));
			assert.ok(size <= 12, `small: ${size}`);
			if (shots)
				await head.screenshot({ path: join(shots, `seat-1280-${name.replace(/ /g, '-')}.png`) });
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

test('at 390 the conversation bar names the seat on one line', async () => {
	const B = await open({
		parts: seated(CASES[0][1]),
		viewport: { width: 390, height: 844 },
		hasTouch: true
	});
	try {
		await B.page.locator('#compose .face').tap();
		const head = B.page.locator('.conversation-sheet .chat-head');
		const seat = head.locator('[data-seat]');
		await seat.waitFor();
		assert.ok(await seat.locator('.seat-state').isVisible(), 'the state fits at 390');
		assert.equal(bar(await seat.innerText()), '· Claude Fable · working');
		const [h2, s] = [await head.locator('h2').boundingBox(), await seat.boundingBox()];
		assert.ok(h2 && s && Math.abs(h2.y + h2.height / 2 - (s.y + s.height / 2)) < 6, 'one line');
		assert.ok(s.x >= h2.x + h2.width - 1, 'after the name');
		if (shots) await head.screenshot({ path: join(shots, 'seat-390.png') });
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('a narrow bar drops the state first, then the model; the engine stays', async () => {
	const B = await open({
		parts: seated(CASES[0][1]),
		viewport: { width: 390, height: 844 },
		hasTouch: true
	});
	try {
		await B.page.locator('#compose .face').tap();
		const head = B.page.locator('.conversation-sheet .chat-head');
		const seat = head.locator('[data-seat]');
		await seat.waitFor();
		await head.evaluate((el) => (el.style.width = '320px'));
		assert.equal(await seat.locator('.seat-state').isVisible(), false, 'the state goes first');
		assert.ok(await seat.locator('.seat-model').isVisible(), 'the model stays a little longer');
		await head.evaluate((el) => (el.style.width = '260px'));
		assert.equal(await seat.locator('.seat-model').isVisible(), false, 'then the model');
		assert.ok(await seat.locator('.seat-engine').isVisible(), 'the engine stays');
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
