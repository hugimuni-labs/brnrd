import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { fixture } from './fixture.mjs';

const site = { deployment: 'cloud', tree: null, features: ['account', 'consent', 'dashboard'] };
const shots = process.env.BRNRD_E2E_SHOTS;
const boardHint = 'Your board appears here once a computer connects.';

test('a new account sees setup and moves to its hosted board when the computer publishes', async () => {
	for (const [name, viewport] of [
		['desktop', { width: 1440, height: 900 }],
		['phone', { width: 390, height: 844 }]
	]) {
		const B = await open({
			parts: {},
			consent: { state: 'none' },
			site,
			ready: '#setup',
			viewport
		});
		try {
			let state = 'none';
			let failed = false;
			await B.page.route('**/v1/dashboard/repos', (r) =>
				r.fulfill({
					json: {
						account: { github_login: 'ada' },
						connected_repos: [],
						machines: { paired: false }
					}
				})
			);
			await B.page.route('**/v1/accounts/home-trial', (r) =>
				r.fulfill({ json: { status: 'not_started', enforcement_enabled: false } })
			);
			await B.page.route('**/v1/accounts/subscription', (r) =>
				r.fulfill({ json: { tier: 'free', status: null } })
			);
			await B.page.route('**/v1/loom/consent', (r) =>
				r.fulfill({ status: failed ? 500 : 200, json: { state } })
			);
			await B.page.addInitScript(() => {
				Object.defineProperty(navigator, 'clipboard', { value: undefined });
			});
			await B.page.reload();
			const setup = B.page.locator('#setup');
			assert.equal(new URL(B.page.url()).pathname, '/account');
			await setup.waitFor();
			const pending = setup.locator('[data-computer-pending]');
			await pending.waitFor();
			assert.match(await pending.innerText(), /Waiting for your computer to connect/);
			assert.ok(await pending.evaluate((el) => el.getBoundingClientRect().bottom <= innerHeight));
			await B.page.locator('.boot-glitch').waitFor({ state: 'hidden' });
			assert.match(await setup.locator('pre').innerText(), /brnrd setup channel --kind relay/);
			await B.page.getByText('@ada', { exact: true }).waitFor();
			const header = B.page.getByTestId('account').locator('header');
			await header.getByText(boardHint, { exact: true }).waitFor();
			assert.equal(await header.getByRole('link', { name: '‹ board' }).count(), 0);
			await B.page.getByRole('link', { name: 'Switch GitHub account' }).waitFor();
			assert.equal(await B.page.getByRole('link', { name: 'Sign out' }).count(), 1);
			if (shots) await B.page.screenshot({ path: `${shots}/account-setup-${name}.png` });
			await setup.getByRole('button', { name: 'Copy commands' }).click();
			await setup.getByText('Could not copy.', { exact: false }).waitFor();
			failed = true;
			await B.page.getByRole('button', { name: 'Check again' }).click();
			await B.page.getByText('Could not check for your computer.').waitFor();
			assert.equal(await pending.count(), 0);
			failed = false;
			state = 'granted';
			await B.page.locator('[data-consent="waiting"]').waitFor({ timeout: 8000 });
			B.loom.set(fixture());
			await B.page.waitForSelector('.brd #overview', {
				state: 'attached',
				timeout: 8000
			});

			await B.page.goto(new URL('/account', B.base).href);
			const boardLink = header.getByRole('link', { name: '‹ board' });
			await boardLink.waitFor();
			assert.equal(await header.getByText(boardHint, { exact: true }).count(), 0);
			await boardLink.click();
			await B.page.waitForSelector('.brd #overview', { state: 'attached' });
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	}
});

test('trial, member, and subscribed accounts see their access on the board', async () => {
	const B = await open({ site });
	try {
		for (const [state, text] of [
			[{}, 'Home trial · 9 days left'],
			[{ member: true }, 'Member access'],
			[{ subscribed: true }, 'Subscribed']
		]) {
			await B.page.route('**/v1/accounts/home-trial', (r) =>
				r.fulfill({
					json: {
						status: 'active',
						enforcement_enabled: true,
						ends_at: new Date(Date.now() + 8.5 * 86400000).toISOString(),
						...state
					}
				})
			);
			await B.page.reload();
			await B.page.getByText(text, { exact: true }).waitFor();
		}
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('a 402 on a previously loaded board shows the next step', async () => {
	const B = await open({ site, consent: { state: 'none' } });
	try {
		await B.page.route('**/v1/loom/index', (r) =>
			r.fulfill({
				status: 402,
				json: {
					detail: { reason: 'home_subscription_required' }
				}
			})
		);
		await B.page.reload();
		await B.page.getByRole('heading', { name: 'Home trial ended' }).waitFor();
		assert.equal(await B.page.locator('.column.threadcol').count(), 0);
		await B.page.getByRole('link', { name: 'Subscribe' }).click();
		await B.page.waitForURL('**/account#subscription');
		await B.page.getByRole('heading', { name: 'Home trial ended' }).waitFor();
		assert.equal(new URL(B.page.url()).pathname, '/account');
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('the public sign-in goes through the GitHub explanation first', async () => {
	const B = await open({ site });
	try {
		await B.page.route('**/v1/loom/index', (r) => r.fulfill({ status: 401, json: {} }));
		await B.page.route('**/v1/dashboard/login-context*', (r) =>
			r.fulfill({
				json: {
					authenticated: false,
					oauth_ready: true,
					signin_url: '/auth/github/start?next=/',
					next: '/'
				}
			})
		);
		await B.page.reload();
		const signIn = B.page
			.locator('[data-landing]')
			.getByRole('link', { name: 'sign in', exact: true })
			.first();
		await signIn.click();
		await B.page.waitForURL('**/login');
		const panel = B.page.getByRole('region', { name: 'GitHub sign in' });
		await panel.getByText(/hugimuni-labs on GitHub/).waitFor();
		await panel.getByText(/install the GitHub App separately/).waitFor();
		assert.equal(
			await panel.getByRole('link', { name: 'Sign in with GitHub' }).getAttribute('href'),
			'/auth/github/start?next=/'
		);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('the iPhone shell displays account access without a purchase prompt', async () => {
	const B = await open({ site, viewport: { width: 390, height: 844 } });
	try {
		await B.page.addInitScript(() => {
			window.brnrdApp = { settings() {} };
		});
		let subscribed = false;
		await B.page.route('**/v1/accounts/home-trial', (r) =>
			r.fulfill({
				json: {
					status: 'active',
					enforcement_enabled: true,
					ends_at: new Date(Date.now() + 8.5 * 86400000).toISOString(),
					subscribed
				}
			})
		);
		for (const text of ['Home trial · 9 days left', 'Subscribed']) {
			await B.page.reload();
			const status = B.page.getByText(text, { exact: true });
			await status.waitFor();
			assert.equal(await status.getAttribute('title'), null);
			assert.equal(await B.page.getByRole('link', { name: 'Subscribe', exact: true }).count(), 0);
			subscribed = true;
		}
		await B.page.route('**/v1/loom/index', (r) =>
			r.fulfill({ status: 402, json: { detail: { reason: 'home_subscription_required' } } })
		);
		await B.page.reload();
		const panel = B.page.getByRole('region', { name: 'Home access' });
		await panel.getByRole('heading', { name: 'This account has no access right now' }).waitFor();
		assert.equal(await panel.getByRole('link').count(), 0);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

for (const browserType of [chromium, webkit]) {
	test(`pairing browser session hides purchase links (${browserType.name()})`, async () => {
		const B = await open({ site, browserType, path: '/login', ready: 'nav[aria-label="Site"]' });
		try {
			await B.page.route('**/v1/connect/BR-TEST', (route) => route.fulfill({ status: 401 }));
			await B.page.goto(new URL('/connect/BR-TEST#x', B.base).href);
			await B.page.getByRole('link', { name: 'log in', exact: true }).click();
			await B.page.waitForURL((url) => url.pathname === '/login', { waitUntil: 'networkidle' });
			for (const path of ['/login', '/terms', '/privacy', '/faq']) {
				if (path !== '/login') {
					await B.page.goto(new URL(path, B.base).href, { waitUntil: 'networkidle' });
				}
				await B.page.getByRole('navigation', { name: 'Site' }).waitFor();
				assert.equal(await B.page.locator('a[href="/pricing"]').count(), 0, path);
				assert.equal(
					await B.page.getByRole('link', { name: 'install', exact: true }).count(),
					0,
					path
				);
			}
			assert.equal(await B.page.locator('#what-does-it-cost').count(), 0);

			const fresh = await B.browser.newPage();
			try {
				await fresh.goto(new URL('/login', B.base).href);
				await fresh.locator('a[href="/pricing"]').waitFor();
				const callback = new URL('/login', B.base);
				callback.searchParams.set('next', '/connect/BR-TEST#x');
				await fresh.goto(callback.href, { waitUntil: 'networkidle' });
				assert.equal(await fresh.locator('a[href="/pricing"]').count(), 0);
				assert.equal(await fresh.getByRole('link', { name: 'install', exact: true }).count(), 0);
				await fresh.goto(new URL('/faq', B.base).href, { waitUntil: 'networkidle' });
				assert.equal(await fresh.locator('a[href="/pricing"]').count(), 0);
				assert.equal(await fresh.locator('#what-does-it-cost').count(), 0);
			} finally {
				await fresh.close();
			}
		} finally {
			await B.close();
		}
	});

	test(`public headers hide pricing in the iPhone shell (${browserType.name()})`, async () => {
		const B = await open({ site, browserType, viewport: { width: 390, height: 844 } });
		try {
			for (const path of ['/landing', '/faq', '/learn', '/login', '/terms']) {
				await B.page.goto(new URL(path, B.page.url()).href, { waitUntil: 'networkidle' });
				await B.page
					.getByRole('navigation', { name: 'Site' })
					.getByRole('link', { name: 'pricing' })
					.waitFor();
			}
			await B.page.addInitScript(() => {
				window.brnrdApp = { settings() {} };
			});
			for (const path of ['/landing', '/faq', '/learn', '/login', '/terms']) {
				await B.page.goto(new URL(path, B.page.url()).href, { waitUntil: 'networkidle' });
				const nav = B.page.getByRole('navigation', { name: 'Site' });
				await nav.waitFor();
				assert.equal(await nav.locator('a[href="/pricing"]').count(), 0, path);
			}
		} finally {
			await B.close();
		}
	});
}

test('login continues the current session, switches GitHub accounts, and handles unavailable OAuth', async () => {
	const B = await open({ site });
	try {
		const next = '/account?from=login';
		const authorization = '/auth/github/start?switch=1';
		let oauthReady = true;
		await B.page.route('**/v1/dashboard/login-context*', (route) =>
			route.fulfill({
				json: {
					authenticated: true,
					github_login: 'ada',
					oauth_ready: oauthReady,
					switch_account: new URL(route.request().url()).searchParams.get('switch') === '1',
					signin_url: authorization,
					next
				}
			})
		);
		await B.page.route('**/auth/github/start?switch=1', (route) =>
			route.fulfill({ contentType: 'text/plain', body: 'GitHub authorization' })
		);
		const login = new URL('/login', B.base).href;
		await B.page.goto(login);
		await B.page.getByRole('button', { name: 'Continue as ada' }).click();
		await B.page.waitForURL(new URL(next, B.base).href);
		await B.page.goto(login);
		const switchAccount = B.page.getByRole('link', { name: 'Switch GitHub account' });
		assert.equal(
			await switchAccount.getAttribute('href'),
			'/login?switch=1&next=' + encodeURIComponent(next)
		);
		await switchAccount.click();
		await B.page.getByRole('link', { name: 'Choose a GitHub account' }).click();
		await B.page.waitForURL(new URL(authorization, B.base).href);
		oauthReady = false;
		await B.page.goto(login + '?switch=1');
		const unavailable = B.page.getByRole('button', { name: 'GitHub login unavailable' });
		await unavailable.waitFor();
		assert.ok(await unavailable.isDisabled());
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
