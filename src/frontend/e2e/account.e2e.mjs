// The account link on brnrd.dev's board (his 11408): beside the person's name, not trailing after everything, and on
// a phone in view without scrolling the header. A local loom has no subscription, so no link.
import { test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { open } from './harness.mjs';

const cloud = {
	deployment: 'cloud',
	tree: null,
	features: ['account', 'consent', 'dashboard', 'settings']
};

const json = (body) => ({
	status: 200,
	contentType: 'application/json',
	body: JSON.stringify(body)
});

// brnrd.dev's top bar keeps what the phone keeps (desk-flow section 4, his 12371): the loom line, "N open", "live" and
// `show internal` leave it; the account page carries the loom line and `show internal`.
test('on a desktop the top bar keeps the account, and the account page has the loom line and show internal', async () => {
	const B = await open({ site: cloud });
	try {
		await B.page.waitForSelector('#account');
		for (const sel of ['#at', '#internal', '#open'])
			equal(await B.page.locator(`header ${sel}`).count(), 0, `${sel} left the top bar`);
		equal(await B.page.locator('header #live').isVisible(), false, 'a live board says nothing');
		equal(await B.page.evaluate(() => window.__board.showAll), false);

		await B.page.route('**/v1/dashboard/repos*', (r) =>
			r.fulfill(json({ account: { github_login: 'ada' }, connected_repos: [] }))
		);
		await B.page.route('**/v1/dashboard/paired-chats', (r) =>
			r.fulfill(json({ paired_chats: [] }))
		);
		await B.page.route('**/v1/stats/pricing', (r) => r.fulfill(json({})));
		await B.page.route('**/v1/accounts/subscription', (r) =>
			r.fulfill(
				json({
					tier: 'free',
					status: null,
					cohort: null,
					cadence: null,
					cancel_at_period_end: false
				})
			)
		);
		await B.page.locator('#account').click();
		await B.page.waitForSelector('.acct #this-board');
		ok(
			/^loom \d\d:\d\d:\d\dZ · \d+ letters · as /.test(
				await B.page.locator('#this-board #at').innerText()
			),
			'the loom line'
		);
		await B.page.locator('#this-board #internal input').check();
		await B.page.locator('.acct header a[href="/"]').click();
		await B.page.waitForSelector('#overview');
		equal(await B.page.evaluate(() => window.__board.showAll), true, 'the board shows internal');
		deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('a local loom has no account page: the loom line and show internal stay in the top bar', async () => {
	const B = await open();
	try {
		ok(await B.page.locator('header #at').isVisible());
		ok(await B.page.locator('header #internal').isVisible());
		equal(await B.page.locator('#account').count(), 0);
		deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('on a phone the account link is in view beside topics', async () => {
	const B = await open({
		site: cloud,
		viewport: { width: 390, height: 844 },
		ready: '.brd header'
	});
	try {
		await B.page.waitForSelector('#account');
		const r = await B.page.$eval('#account', (e) => e.getBoundingClientRect().toJSON());
		ok(r.width > 0 && r.right <= 390, `account at ${r.left}..${r.right}`);
		deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('a local loom shows no account link', async () => {
	const B = await open({ site: { deployment: 'loopback', tree: null, features: [] } });
	try {
		equal(await B.page.locator('#account').count(), 0);
	} finally {
		await B.close();
	}
});
