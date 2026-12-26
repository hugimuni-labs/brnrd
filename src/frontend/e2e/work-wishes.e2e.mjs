import { deepEqual, equal } from 'node:assert/strict';
import { join } from 'node:path';
import { test } from 'node:test';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

function workFixture() {
	const parts = fixture();
	const alpha = parts['thread/alpha'];
	const inbox = parts['thread/inbox'];
	const echo = parts['thread/echo'];
	parts.unthreaded = [];
	parts['thread/charlie'].board = { state: 'quiet' };
	parts.index.threads.find((t) => t.id === 'charlie').board = { state: 'quiet' };
	echo.blocked_on = 'wish:' + alpha.wishes[0].wish;
	alpha.wishes.find((w) => w.wish === 'w-alphaassumed').needs = {
		total: 2,
		met: 1,
		proposed: 1,
		rows: [
			{ n: 1, words: 'Keep the letter trail visible', state: 'met' },
			{ n: 2, words: 'Review the grouped Work view', state: 'proposed' }
		]
	};
	const ask = inbox.board.calls.find(({ kind }) => kind === 'ask');
	ask.parent = alpha.wishes[0].wish;
	for (const [i, line] of [
		'The Work tab groups threads by state',
		'Everyone in the household gets premium',
		'Hosted copy of the memory',
		'A clearer summary when the loom wakes',
		'A weekly record of the things shipped'
	].entries()) {
		inbox.wishes.push({
			wish: 'w-main-' + i,
			thread: 'inbox',
			line,
			state: 'read',
			yours: true,
			stamps: [],
			...(i === 0 ? { park: 'person' } : i === 1 ? { park: 'stuck' } : {})
		});
	}
	for (const id of ['alpha', 'bravo', 'charlie', 'delta', 'echo'])
		parts['thread/' + id].wishes[0].yours = true;
	return reindex(parts);
}

for (const width of [390, 1440]) {
	test(`Work groups threads around their own wishes at ${width}px`, async (t) => {
		const b = await open({ parts: workFixture(), viewport: { width, height: 900 } });
		t.after(() => b.close());
		const { page } = b;
		await page.locator('[data-phone-place="work"]').click();
		const work = page.getByRole('region', { name: 'overview' }).getByLabel('Work', { exact: true });

		const inbox = work
			.locator('.work-block')
			.filter({ has: page.locator('[data-thread="inbox"]') });
		const running = work.getByRole('region', { name: 'Working now' });
		const yours = work.getByRole('region', { name: 'Waiting on you' });
		const waiting = work.getByRole('region', { name: 'Waiting, not on you' });

		await running.waitFor({ timeout: 5000 });
		deepEqual(await work.locator('section > h2').allTextContents(), [
			'Working now',
			'Waiting on you',
			'Waiting, not on you',
			'Not started'
		]);
		equal(await work.locator('[data-wish]:visible').count(), 8);
		equal(
			await work
				.getByRole('region', { name: 'Not started' })
				.locator('[data-thread="delta"]')
				.count(),
			1
		);
		for (const group of [running, yours, waiting])
			equal(await group.locator('.work-row').count(), 1);
		equal(await inbox.locator('[data-wish^="w-main-"]:visible').count(), 3);
		await inbox.getByText('+2 more', { exact: true }).click();
		equal(await inbox.locator('[data-wish^="w-main-"]:visible').count(), 5);
		await inbox.getByText('+2 more', { exact: true }).click();
		equal(await yours.locator('[data-wish-state="made"]').count(), 1);
		equal(await running.getByText('which parser grammar?').count(), 0);
		equal(await running.getByRole('link', { name: /Your answer/ }).count(), 1);
		await waiting.locator('summary').click();
		equal(await waiting.getByText('alpha happens', { exact: true }).isVisible(), false);
		await waiting.locator('summary').click();
		equal(await waiting.getByText('alpha happens', { exact: true }).isVisible(), true);
		const requirement = running.locator('[data-wish="w-alphaassumed"] > summary');
		await requirement.click();
		equal(await running.getByText('Keep the letter trail visible').isVisible(), true);
		equal(await running.getByText('Review the grouped Work view').isVisible(), true);
		equal(await running.getByText('waits on you', { exact: true }).count(), 1);
		const shots = process.env.BRNRD_BOARD_SHOTS;
		if (shots) {
			await page.setViewportSize({ width, height: 1000 });
			await page.screenshot({ path: join(shots, `work-by-state-${width}.png`) });
		}

		await inbox.getByText('+2 more', { exact: true }).click();
		equal(await work.locator('[data-quiet-toggle]').innerText(), '+ 2 quiet · 1 open wish');
		await work.locator('[data-quiet-toggle]').click();
		const ids = await work
			.locator('[data-wish]:visible')
			.evaluateAll((rows) => rows.map((row) => row.getAttribute('data-wish')));
		equal(ids.length, new Set(ids).size);
		deepEqual([...ids].sort(), [
			'w-alpha0000000',
			'w-alphaassumed',
			'w-bravo0000000',
			'w-charlie0000000',
			'w-delta0000000',
			'w-echo0000000',
			'w-main-0',
			'w-main-1',
			'w-main-2',
			'w-main-3',
			'w-main-4'
		]);

		await running.getByRole('link', { name: /Your answer/ }).click();
		const target = page.locator('#overview [data-yours-wish="w-charlie0000000"]');
		await target.waitFor();
		equal(await target.evaluate((el) => document.activeElement === el), true);
		equal(await page.locator('#overview [data-yours-wish="w-charlie0000000"]').count(), 1);
		deepEqual(b.errors, []);
	});
}
