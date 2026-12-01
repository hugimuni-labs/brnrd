// Slice 7 of the first screen: a verdict's result as one strip (rule 8), the result opened in the thread's sheet with
// accept and correct pinned (G6), and a verdict's two buttons (rule 7). Real touches at 390 px in both browsers.
// The fixture file is untouched: this test builds its own copy of bravo with two deliveries of different kinds, so the
// strip has to follow the call's delivery_id and not the last result.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const BRAVO = 'w-bravo0000000';
const LONG = Array.from(
	{ length: 40 },
	(_, i) => `Step ${i + 1}: what changed in words, so the result scrolls under the two buttons.`
).join(' ');

function bravoPr() {
	const parts = fixture();
	parts['thread/bravo'].wishes[0].results = [
		{
			ref: 'threads/bravo/v1.md',
			kind: 'doc',
			line: 'bravo v1',
			at: at(24),
			delivered: true,
			delivery_id: 'd-1'
		},
		{
			ref: 'https://github.com/hugimuni-labs/brnrd/pull/7',
			kind: 'pr',
			line: LONG,
			at: at(30),
			delivered: true,
			delivery_id: 'd-2'
		}
	];
	const call = parts['thread/inbox'].board.calls.find((c) => c.wish === BRAVO);
	call.delivery_id = 'd-2';
	call.ref = 'https://github.com/hugimuni-labs/brnrd/pull/7';
	return reindex(parts);
}

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 390px a strip opens its thread's sheet with the result, accept and correct stay pinned, correct writes to that thread`, async () => {
		const B = await open({
			parts: bravoPr(),
			browserType,
			viewport: { width: 390, height: 844 },
			hasTouch: true,
			opened: null
		});
		try {
			await B.page.locator('#overview [data-place="judge"]').tap({ timeout: 5000 });
			const card = B.page.locator(`#overview [data-focus-list] [data-wish="${BRAVO}"]`);
			await card.waitFor();
			// exactly two buttons, accept then correct; the strip is one button above them, not a third answer
			assert.deepEqual(await card.locator('.btns button').allTextContents(), ['accept', 'correct']);
			const strip = card.locator('[data-strip]');
			assert.equal(await strip.getAttribute('data-strip'), 'change');
			assert.match(await strip.textContent(), /a code change/);
			await strip.tap({ timeout: 5000 });
			const panel = B.page.locator('[data-sheet="bravo"]');
			await panel.locator('.opened-result').waitFor({ timeout: 5000 });
			assert.equal(await panel.locator('.opened-result').getAttribute('data-result'), 'change');
			assert.match(await panel.locator('.opened-result').textContent(), /Step 40/);
			const scroller = panel.locator('.messages');
			await scroller.evaluate((el) => (el.scrollTop = el.scrollHeight / 2)); // scrolling is the thing under test, not a tap
			const view = B.page.viewportSize();
			const btns = panel.locator('.btns.pinned button');
			assert.deepEqual(await btns.allTextContents(), ['accept', 'correct']);
			for (const place of ['mid', 'end']) {
				if (place === 'end') await scroller.evaluate((el) => (el.scrollTop = el.scrollHeight));
				for (let i = 0; i < 2; i++) {
					const box = await btns.nth(i).boundingBox();
					assert.ok(
						box &&
							box.y >= 0 &&
							box.y + box.height <= view.height &&
							box.x + box.width <= view.width,
						`button ${i} inside the viewport (${place})`
					);
				}
			}
			await scroller.evaluate((el) => (el.scrollTop = 0));
			const top = await btns.nth(1).boundingBox();
			assert.ok(top.y + top.height <= view.height, 'correct is in view at the top too');
			await btns.nth(1).tap({ timeout: 5000 });
			await B.page.waitForFunction(() => document.activeElement?.id === 'say');
			assert.match(await B.page.locator('#say').inputValue(), /^Not quite on &w-bravo0000000/);
			const before = B.loom.sent.length;
			await B.page.keyboard.type('the second page is missing');
			await panel.getByRole('button', { name: 'send', exact: true }).tap({ timeout: 5000 });
			for (let i = 0; i < 100 && B.loom.sent.length === before; i++)
				await B.page.waitForTimeout(50);
			const sent = B.loom.sent.at(-1);
			assert.deepEqual(
				{
					thread: sent.thread,
					wish: sent.wish,
					verdict: sent.verdict,
					delivery_id: sent.delivery_id
				},
				{ thread: 'bravo', wish: BRAVO, verdict: 'correct', delivery_id: 'd-2' }
			);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}
