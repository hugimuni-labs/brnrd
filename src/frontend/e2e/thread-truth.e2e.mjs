// #3183: recorded steps, an unattended end, and a person's next move.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

test('thread rows name the next move and do not call wish counts a plan', async () => {
	const parts = fixture();
	parts.index.threads = parts.index.threads.filter((t) =>
		['inbox', 'alpha', 'delta', 'charlie'].includes(t.id)
	);
	parts['thread/inbox'].board.calls = parts['thread/inbox'].board.calls.filter(
		(call) => call.kind === 'ask'
	);
	parts['thread/alpha'].steps.push({
		text: 'test the parser',
		wishes: ['w-alpha0000000'],
		receipt: null
	});
	parts['thread/alpha'].work = {
		owner: 'resident',
		line: 'claude/opus is working',
		plan: 'steps 1/3'
	};
	const delta = parts['thread/delta'];
	delta.plan = { done: 0, total: 1 };
	delta.strands[0].state = 'holding';
	delta.board = { state: 'seated', strand: 'holding' };
	delta.work = { owner: 'nobody', line: 'NOBODY holds the next move', plan: 'no steps recorded' };
	parts['thread/charlie'].work = {
		owner: 'person',
		line: 'waits on ada: which parser grammar?',
		plan: 'no steps recorded'
	};
	const B = await open({ parts: reindex(parts) });
	try {
		await B.page.locator('[data-phone-place="work"]').click();
		await B.page.getByRole('button', { name: /quiet$/ }).click();
		const row = (id) => B.page.locator(`.work-row[data-thread="${id}"]`);
		assert.match(await row('alpha').innerText(), /steps 1\/3/);
		assert.match(await row('delta').innerText(), /NOBODY holds the next move/);
		assert.match(await row('delta').innerText(), /no steps recorded/);
		assert.doesNotMatch(await row('delta').innerText(), /\d+\/\d+|paused|on it/);
		assert.doesNotMatch(await row('charlie').innerText(), /which parser grammar/);
		await B.page.getByRole('link', { name: /Your answer/ }).waitFor();
		for (const id of ['alpha', 'delta', 'charlie']) {
			await B.page.evaluate((id) => window.__board.go(id), id);
			const head = B.page.locator(`[data-column="${id}"] .heading`);
			await head.waitFor();
			assert.match(
				await head.innerText(),
				id === 'alpha'
					? /steps 1\/3/
					: id === 'delta'
						? /NOBODY.*no steps recorded/s
						: /waits on ada/
			);
			if (id === 'delta') assert.doesNotMatch(await head.innerText(), /plan 0\/1|paused/);
		}
		await B.page.evaluate(() => window.__board.home());
		if (process.env.THREAD_TRUTH_SHOT) {
			await B.page.locator('[data-phone-place="work"]').click();
			const boxes = await Promise.all(
				['alpha', 'charlie', 'delta'].map((id) => row(id).boundingBox())
			);
			const x = Math.min(...boxes.map((r) => r.x));
			const y = Math.min(...boxes.map((r) => r.y));
			await B.page.screenshot({
				path: process.env.THREAD_TRUTH_SHOT,
				clip: {
					x,
					y,
					width: Math.max(...boxes.map((r) => r.x + r.width)) - x,
					height: Math.max(...boxes.map((r) => r.y + r.height)) - y
				}
			});
		}
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
