import { test } from 'node:test';
import { ok } from 'node:assert/strict';
import { join } from 'node:path';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

for (const width of [390, 1440]) {
	test(`Work rows keep their progress and letter trail clear of the next title at ${width} px`, async () => {
		const parts = fixture();
		parts['thread/alpha'].work = {
			owner: 'person',
			line: 'waits on you: ' + 'a'.repeat(75),
			title: 'waits on you: ' + 'a'.repeat(200),
			plan: 'no steps recorded'
		};
		parts['thread/alpha'].wishes.find((w) => w.wish === 'w-alphaassumed').needs = {
			met: 1,
			checked: 1,
			proposed: 1,
			total: 2,
			rows: [
				{ n: 1, words: 'Show the thread name', state: 'met' },
				{ n: 2, words: 'Show the letter trail', state: 'proposed' }
			]
		};
		const B = await open({ parts: reindex(parts), viewport: { width, height: 844 } });
		try {
			const { page } = B;
			const overview = page.locator('#overview');
			await overview.locator('[data-phone-place="work"]').click();
			const work = overview.locator('[data-work-rows]');
			await work.getByRole('button', { name: /quiet$/ }).click();
			await work.getByRole('button', { name: /settled$/ }).click();
			await work.evaluate((list) => (list.scrollTop = 0));
			const alpha = work.locator('[data-thread="alpha"]');
			const next = alpha.locator('+ [data-thread]');
			const head = alpha.locator('.row-head');
			const state = await head.locator(':scope > span').boundingBox();
			const stamp = await head.locator('time').boundingBox();
			const headBox = await head.boundingBox();
			ok(state && stamp && headBox);
			ok(state.height <= stamp.height + 1, 'an 88-character state stays on one line');
			ok(state.x + state.width <= stamp.x, 'the state leaves room for the timestamp');
			ok(stamp.x + stamp.width <= headBox.x + headBox.width + 1, 'timestamp stays in the row');
			ok((await head.locator(':scope > span').getAttribute('title')).length > 88);
			const progress = await alpha.locator('.work-rows').boundingBox();
			const trail = await alpha.locator('.beads').boundingBox();
			const nextName = await next.locator('.row-head b').boundingBox();
			if (process.env.BRNRD_BOARD_SHOTS) {
				await page.screenshot({ path: join(process.env.BRNRD_BOARD_SHOTS, `work-${width}.png`) });
			}
			ok(progress && trail && nextName, 'the progress, trail and following title are visible');
			ok(
				trail.y + trail.height <= nextName.y,
				`alpha trail ends at ${trail.y + trail.height}, next title starts at ${nextName.y}`
			);
			ok(progress.y + progress.height <= trail.y, 'progress sits above its own trail');
			const row = await alpha.boundingBox();
			ok(trail.y + trail.height <= row.y + row.height, 'the trail fits within its own row');
		} finally {
			await B.close();
		}
	});
}
