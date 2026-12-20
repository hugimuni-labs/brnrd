import { deepEqual, equal, ok } from 'node:assert/strict';
import { test } from 'node:test';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

for (const count of [0, 3, 10]) {
	test('Work renders ' + count + ' open requests from a board snapshot', async () => {
		const parts = fixture();
		const wishes = Array.from({ length: count }, (_, i) => ({
			wish: 'w-strip-' + i,
			thread: 'alpha',
			line: 'A deliberately long request with more than thirty-four characters ' + i,
			state: 'granting',
			yours: true,
			stamps: [],
			...(i === 0
				? { park: 'person' }
				: i === 1
					? { park: 'stuck', park_phrase: 'Waiting on CI' }
					: {}),
			...(i === 2
				? {
						needs: {
							total: 1,
							met: 0,
							open: 1,
							proposed: 0,
							rows: [{ n: 1, words: 'Check the first requirement', state: 'open' }]
						}
					}
				: {})
		}));
		// All rows share a holding thread. Only the explicitly carried row has a working strand elsewhere.
		parts['thread/alpha'].strands[0].state = 'holding';
		parts['thread/alpha'].wishes.push(...wishes, {
			wish: 'w-strip-delivered',
			thread: 'alpha',
			line: 'Already delivered for review',
			yours: true,
			state: 'delivered',
			park: 'stuck',
			stamps: [],
			results: [{ delivered: true }]
		});
		parts['thread/delta'].strands = [{ id: 's-strip', state: 'working' }];
		parts['thread/delta'].opened_for = [{ wish: 'w-strip-2' }];
		const b = await open({
			parts: reindex(parts),
			viewport: { width: 390, height: 844 },
			navigationTimeout: 90_000
		});
		try {
			const page = b.page;
			await page.locator('[data-phone-place="work"]').click();
			const strip = page.locator('.wish-strip');
			equal(await strip.getByText('Already delivered for review').count(), 0);
			equal(await strip.count(), count ? 1 : 0);
			equal(await page.getByText('You asked for', { exact: true }).count(), count ? 1 : 0);
			if (!count) return;
			const visible = strip.locator('.wish-row:visible');
			equal(await visible.count(), Math.min(count, 5));
			deepEqual((await visible.locator('.state').allTextContents()).slice(0, 3), [
				'doing',
				'waiting',
				'yours'
			]);
			const parked = visible.nth(1);
			await parked.locator('summary').click();
			ok(await parked.getByText('Waiting on CI · alpha').isVisible());
			await parked.locator('summary').click();
			const first = visible.first();
			const summary = first.locator('summary');
			ok((await summary.textContent()).includes('0/1'));
			ok(
				await summary.locator('.words').evaluate((el) => {
					const range = document.createRange();
					range.setStart(el.firstChild, 0);
					range.setEnd(el.firstChild, 34);
					return range.getBoundingClientRect().width <= el.clientWidth;
				})
			);
			await summary.focus();
			await page.keyboard.press('Enter');
			ok(await first.getByText('Check the first requirement').isVisible());
			ok(await first.getByText('Working on this now · delta').isVisible());
			await page.keyboard.press('Space');
			equal(await first.getByText('Check the first requirement').isVisible(), false);
			if (count <= 5) {
				equal(await strip.locator('.wish-more').count(), 0);
			} else {
				const more = strip.getByText('+5 more', { exact: true });
				await more.click();
				equal(await visible.count(), count);
				equal(await strip.locator('.wish-row[open]').count(), 0);
				await more.click();
				equal(await visible.count(), 5);
			}
			deepEqual(b.errors, []);
		} finally {
			await b.close();
		}
	});
}
