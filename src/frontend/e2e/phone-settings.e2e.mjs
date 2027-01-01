// The iPhone app's Settings is not a view of the work: it is out of the Work / Yours / Made row, and the row's tabs
// share its whole width (his 13:02Z screenshot, 2026-12-14). In the app the top row's account opens the app's settings,
// which hold the account page; a browser keeps account as the /account link.
import { webkit } from 'playwright';
import { test } from 'node:test';
import { ok, equal, deepEqual } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';

const viewport = { width: 375, height: 812 };
const site = { deployment: 'cloud', tree: null, features: ['account', 'consent'] };
const capture = async (page, name) => {
	if (process.env.BRNRD_VIEWPORT_SHOTS)
		await page.screenshot({ path: join(process.env.BRNRD_VIEWPORT_SHOTS, name + '.png') });
};

// What apps/ios/Brnrd/BoardWeb.swift injects at document start: the bridge, and the capture-phase click handler that
// sends a link to a web-only page (account, sign-in) to the app's Safari sheet instead of the board.
const appScript = () => {
	window.settingsOpened = 0;
	window.outside = [];
	window.brnrdApp = { settings: () => window.settingsOpened++ };
	const webOnly = /^\/(account|login|connect|dashboard|logout|auth)(\/|$)/;
	addEventListener(
		'click',
		(e) => {
			const a = e.target instanceof Element ? e.target.closest('a[href]') : null;
			if (!a) return;
			const url = new URL(a.getAttribute('href'), location.href);
			if (url.protocol !== 'https:' && url.protocol !== 'http:') return;
			if (url.origin === location.origin && !webOnly.test(url.pathname)) return;
			e.preventDefault();
			e.stopImmediatePropagation();
			window.outside.push(url.pathname);
		},
		true
	);
};

test('in the app at 375px, account opens the app settings and the tab row holds only its places', async () => {
	const B = await open({ viewport, browserType: webkit, site });
	try {
		const page = B.page;
		// A browser: account is the account page's link.
		const link = await page
			.locator('#account')
			.evaluate((e) => ({ tag: e.tagName, href: e.getAttribute('href') }));
		deepEqual(link, { tag: 'A', href: '/account' }, 'a browser keeps account as a link');
		await page.addInitScript(appScript);
		await page.reload();
		await page.locator('#account').waitFor();
		B.loom.counts({ yours: 41, work: 9, made: 5 });
		await page.locator('[data-phone-place="work"] .new').waitFor();
		await page.locator('[data-phone-place="made"] .new').waitFor();
		await capture(page, 'settings-app');
		const row = await page.evaluate(() => {
			const nav = document.querySelector('.phone-places');
			const style = getComputedStyle(nav);
			const box = nav.getBoundingClientRect();
			return {
				buttons: [...nav.querySelectorAll('button')].map(
					(b) => b.dataset.phonePlace ?? b.textContent.trim()
				),
				left: box.left + parseFloat(style.paddingLeft),
				right: box.right - parseFloat(style.paddingRight),
				tabs: [...nav.querySelectorAll('[data-phone-place]')].map((b) => {
					const r = b.getBoundingClientRect();
					return { left: r.left, right: r.right, top: r.top, width: r.width };
				})
			};
		});
		deepEqual(
			row.buttons,
			['work', 'yours', 'made'],
			'the row holds the three places and nothing else'
		);
		const [first, , last] = row.tabs;
		ok(
			row.tabs.every((t) => t.top === first.top),
			'the three tabs stand on one line'
		);
		ok(
			row.tabs.every((t) => Math.abs(t.width - first.width) <= 1),
			`equal widths: ${row.tabs.map((t) => t.width.toFixed(1)).join(', ')}`
		);
		ok(Math.abs(first.left - row.left) <= 1, 'the first tab starts at the row start');
		ok(
			Math.abs(last.right - row.right) <= 1,
			`the last tab ends at the row end (${last.right} vs ${row.right})`
		);
		const top = await page.evaluate(() =>
			['.brd > header > .topics-link', '#account'].map((s) => {
				const r = document.querySelector(s).getBoundingClientRect();
				return { top: r.top, right: r.right };
			})
		);
		equal(top[0].top, top[1].top, 'account stands beside topics');
		ok(top[1].right <= 375, 'account fits on the screen');
		await page.locator('#account').click();
		deepEqual(
			await page.evaluate(() => ({ settings: window.settingsOpened, outside: window.outside })),
			{ settings: 1, outside: [] },
			'account opens the app settings once, not the Safari sheet'
		);
		equal(B.errors.length, 0, B.errors.join('\n'));
	} finally {
		await B.close();
	}
});

// The app's door to Settings (and Sign out) does not wait on /v1/site: that fetch is memoized, so one failure on a bad
// connection would leave the app with no door until a reload.
test('in the app with /v1/site failing, account still opens the app settings', async () => {
	const B = await open({ viewport, browserType: webkit, site });
	try {
		const page = B.page;
		let asked = 0;
		await page.route('**/v1/site', (route) => {
			asked++;
			return route.fulfill({ status: 500, body: 'down' });
		});
		await page.addInitScript(appScript);
		await page.reload();
		await page.locator('[data-phone-place="yours"]').waitFor();
		ok(asked > 0, 'the board asked /v1/site and was refused');
		await page.locator('button#account').click();
		deepEqual(
			await page.evaluate(() => ({ settings: window.settingsOpened, outside: window.outside })),
			{ settings: 1, outside: [] },
			'account opens the app settings once, not the Safari sheet'
		);
		const r = await page
			.locator('button#account')
			.evaluate((e) => e.getBoundingClientRect().toJSON());
		ok(r.right <= 375 && r.width > 0 && r.height > 0, 'account is on the screen');
		if (process.env.BRNRD_VIEWPORT_SHOTS) console.log(JSON.stringify({ account: r }));
	} finally {
		await B.close();
	}
});

test('in the app, an account with no computer is told so and stays signed in', async () => {
	const B = await open({ viewport, browserType: webkit, site });
	try {
		const page = B.page;
		await page.addInitScript(appScript);
		// the cloud's answer with no home connected; every read past /v1/loom lacks the browser's sign-in
		await page.route('**/v1/loom/**', (r) =>
			r.fulfill({ status: 404, json: { error: 'no loom' } })
		);
		await page.route('**/v1/dashboard/**', (r) => r.fulfill({ status: 401, json: {} }));
		await page.reload();
		const told = page.locator('[data-no-computer]');
		await told.waitFor();
		await told.getByRole('button', { name: 'Connect a computer' }).click();
		equal(
			await told.getByRole('link', { name: 'Enter a pairing code' }).getAttribute('href'),
			'/connect'
		);
		equal(await told.getByRole('link', { name: 'brnrd.dev/mac' }).getAttribute('href'), '/mac');
		await page.evaluate(() => {
			Object.defineProperty(navigator, 'share', {
				value: ({ url }) => {
					window.setupShared = url;
				}
			});
		});
		await told.getByRole('button', { name: 'Share setup link' }).click();
		equal(await page.evaluate(() => window.setupShared), 'https://brnrd.dev/mac');
		equal(new URL(page.url()).pathname, '/', 'the app is not sent to the sign-in page');
		await told.getByRole('button', { name: 'Settings' }).click();
		equal(await page.evaluate(() => window.settingsOpened), 1, 'sign-out stays in reach');
		await capture(page, 'no-computer-app');
	} finally {
		await B.close();
	}
});
