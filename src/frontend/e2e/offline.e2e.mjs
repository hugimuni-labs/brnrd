// A phone with no network opens on the board it last held (self threads/ios-app, the split): the parts come from the
// browser's cache, the top bar says how old they are, and the cache is kept. Until this, a probe that got no answer
// was read as "not his board": the cache was wiped and the landing drawn. Here vite still serves the page; every
// /v1/ read is cut, as a phone with no signal sees it. The shell with no server at all is offline-shell.e2e.mjs.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';

const cloud = { deployment: 'cloud', tree: null, features: ['account', 'consent'] };
const OVERVIEW = '.brd:not([data-partial]) #overview';

test('with no network the held board stays, says how old it is, and comes back live', async (t) => {
	const B = await open({ site: cloud, viewport: { width: 390, height: 800 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	await page.waitForFunction(
		() => localStorage.getItem('board.cached') === '1' && !!localStorage.getItem('board.cachedAt')
	);

	// the phone says it is offline, and nothing under /v1/ answers
	await page.addInitScript(() => {
		window.__online = false;
		Object.defineProperty(Navigator.prototype, 'onLine', {
			configurable: true,
			get: () => window.__online !== false
		});
	});
	await page.route('**/v1/**', (route) => route.abort('internetdisconnected'));
	await page.reload();
	await page.waitForSelector(OVERVIEW, { state: 'attached', timeout: 60_000 });
	// nothing syncs with no network, so the stored time is the one the held board was painted from
	const stored = await page.evaluate(() => localStorage.getItem('board.cachedAt'));
	const words = `offline · as of ${stored.slice(11, 16)}Z`;
	await page.waitForFunction(
		(w) => document.querySelector('#live')?.textContent.trim() === w,
		words,
		{ timeout: 20_000 }
	);
	assert.ok(
		await page.locator('#live').isVisible(),
		'the top bar says the board is the stored one'
	);
	assert.equal(await page.locator('[data-landing]').count(), 0, 'no landing over a held board');
	await page.waitForTimeout(500);
	assert.equal(
		await page.evaluate(() => localStorage.getItem('board.cached')),
		'1',
		'a probe with no answer keeps the cache'
	);
	assert.ok(await page.evaluate(() => caches.has('brnrd-board')));

	// the network comes back: the next poll syncs and the stale line goes
	await page.unroute('**/v1/**');
	await page.evaluate(() => {
		window.__online = true;
		window.dispatchEvent(new Event('online'));
	});
	await page.waitForFunction(
		() => !/as of/.test(document.querySelector('#live')?.textContent ?? ''),
		null,
		{ timeout: 20_000 }
	);
	assert.deepEqual(B.errors, []);
});
