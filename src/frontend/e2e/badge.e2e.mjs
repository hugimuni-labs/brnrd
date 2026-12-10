// The badge on a place (server-ui design §4): "N new" on a tab the person is not in, from the server's counts on the event
// stream. The tab in front of the person is told as seen, so its count goes to zero on every screen.
import { test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { open } from './harness.mjs';

test('a place shows its new rows until it is opened', async (t) => {
	const B = await open({ viewport: { width: 390, height: 800 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	const yours = page.locator('[data-phone-place="yours"]');
	const work = page.locator('[data-phone-place="work"]');
	equal(await yours.getAttribute('aria-pressed'), 'true');
	equal(await page.locator('.phone-places .new').count(), 0, 'no counts from the server, no badge');
	deepEqual(B.loom.seen, [], 'nothing is told seen while the server sends no counts');

	B.loom.counts({ yours: 2, work: 3 });
	await page.waitForFunction(() => document.querySelector('[data-phone-place="work"] .new'));
	equal((await work.locator('.new').textContent()).trim(), '3 new');
	await expectSeen(B, 'yours');
	equal(await yours.locator('.new').count(), 0, 'the open place shows no badge');

	await work.tap();
	await expectSeen(B, 'work');
	await page.waitForFunction(() => !document.querySelector('[data-phone-place="work"] .new'));
});

async function expectSeen(B, view) {
	for (let i = 0; i < 50 && !B.loom.seen.includes(view); i++)
		await new Promise((r) => setTimeout(r, 50));
	ok(B.loom.seen.includes(view), `${view} told as seen (${B.loom.seen})`);
}
