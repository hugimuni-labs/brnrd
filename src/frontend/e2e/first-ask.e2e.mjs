import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const site = { deployment: 'cloud', tree: null, features: ['account', 'consent', 'dashboard'] };
const key = 'brnrd.firstAsk';
const ask = 'Unique landing ask <strong>write a migration plan</strong>';
const existing = 'Already writing a letter';

function board(history) {
	const parts = fixture();
	const inbox = parts['thread/inbox'];
	const welcome = {
		id: 'loom/welcome-fixture',
		at: '2026-10-27T09:00:00Z',
		from: 'loom',
		to: 'channel:relay/ada',
		body: 'Welcome to brnrd',
		notice: true,
		threads: ['inbox']
	};
	return reindex(
		{
			'thread/inbox': { ...inbox, letters: [welcome], wishes: [], ask_sources: [] },
			'conversation/0': history ? [...inbox.letters, welcome] : [welcome],
			beads: {}
		},
		{ ...parts.index, threads: parts.index.threads.filter((t) => t.id === 'inbox') }
	);
}

for (const browserType of [chromium, webkit]) {
	for (const scenario of ['send', 'clear', 'expired', 'draft', 'history']) {
		test(`first ask · ${browserType.name()} · ${scenario}`, async () => {
			const B = await open({
				parts: {},
				consent: { state: 'none' },
				site,
				path: '/landing?scene=0',
				ready: 'h1',
				browserType
			});
			const { page } = B;
			const beforeSend = [];
			const logs = [];
			page.on('request', (r) => beforeSend.push(r.url() + (r.postData() ?? '')));
			page.on('console', (m) => logs.push(m.text()));
			try {
				let signedIn = false;
				await page.route('**/v1/loom/index', (r) =>
					signedIn ? r.continue() : r.fulfill({ status: 401, json: {} })
				);
				await page.route('**/v1/dashboard/login-context*', (r) =>
					r.fulfill({
						json: {
							authenticated: false,
							oauth_ready: true,
							signin_url: '/auth/github/start?next=/',
							next: '/'
						}
					})
				);
				// Replace GitHub and the external installer at their boundaries. The browser
				// follows the app's sign-in link, setup screen and computer approval itself.
				await page.route('**/auth/github/start?next=/', (r) => {
					signedIn = true;
					return r.fulfill({
						contentType: 'text/html',
						body: '<script>location.replace("/")</script>'
					});
				});
				await page.route('**/v1/connect/BR-TEST', async (r) => {
					if (r.request().method() === 'POST') {
						assert.equal(r.request().postDataJSON().board, true);
						B.loom.set(board(scenario === 'history'));
						return r.fulfill({ json: { ok: true, notice: 'Computer connected' } });
					}
					return r.fulfill({
						json: {
							status: 'pending',
							repos: [],
							suggested_repo_full_name: 'ada/self',
							suggested_forge: 'github',
							kind: 'loom'
						}
					});
				});

				// The production landing stays unwired while its design is in review.
				await page.evaluate(
					async ({ ask, scenario, key, existing }) => {
						const { rememberFirstAsk } = await import('/src/lib/firstAsk.ts');
						rememberFirstAsk(ask);
						if (scenario === 'expired') {
							const raw = JSON.parse(localStorage.getItem(key));
							localStorage.setItem(key, JSON.stringify({ ...raw, expiresAt: Date.now() - 1 }));
						}
						if (scenario === 'draft') {
							localStorage.setItem(
								'board.drafts',
								JSON.stringify({
									items: [],
									closed: [],
									editor: { body: existing }
								})
							);
						}
					},
					{ ask, scenario, key, existing }
				);

				await page.goto(new URL('/?scene=0', B.base).href);
				await page
					.locator('[data-landing]')
					.getByRole('link', { name: 'sign in', exact: true })
					.first()
					.click();
				await page.getByRole('link', { name: 'Sign in with GitHub' }).click();
				await page.locator('#setup').waitFor();
				await page.goto(new URL('/connect/BR-TEST#fixture-proof', B.base).href);
				await page.getByTestId('show-board').check();
				await page.getByTestId('approve-computer').click();
				await page.getByText('Computer connected', { exact: true }).first().waitFor();
				await page.goto(B.base);
				await page.locator('.brd:not([data-partial]) #overview').waitFor({ state: 'attached' });
				const box = page.locator('.desk-chat textarea').first();
				if (scenario === 'send' || scenario === 'clear') {
					await page.waitForFunction(
						(ask) => document.querySelector('.desk-chat textarea')?.value === ask,
						ask
					);
					await box.fill(ask + ' with edits');
					await box.blur(); // Ordinary board drafts sync on blur.
					await page.reload();
					await page.waitForFunction(
						(ask) => document.querySelector('.desk-chat textarea')?.value === ask,
						ask + ' with edits'
					);
				} else {
					await page.waitForFunction((key) => localStorage.getItem(key) === null, key);
					assert.equal(await box.inputValue(), scenario === 'draft' ? existing : '');
				}
				assert.deepEqual(B.loom.drafts, []);
				assert.deepEqual(B.loom.sent, []);
				for (const value of [...beforeSend, ...logs, page.url()])
					assert.ok(
						!value.includes('Unique landing ask') && !value.includes('Unique%20landing%20ask')
					);
				if (scenario === 'send') {
					const sent = page.waitForResponse(
						(r) =>
							new URL(r.url()).pathname === '/v1/loom/letters' &&
							r.request().method() === 'POST' &&
							r.ok()
					);
					await page.locator('.desk-chat button.send').click();
					await sent;
					await page.waitForFunction((key) => localStorage.getItem(key) === null, key);
					await page
						.getByText(ask + ' with edits', { exact: true })
						.first()
						.waitFor();
					assert.equal(B.loom.sent.length, 1);
					assert.equal(B.loom.sent[0].body, ask + ' with edits');
				} else if (scenario === 'clear') {
					await box.fill('');
					await page.waitForFunction((key) => localStorage.getItem(key) === null, key);
					await page.reload();
					assert.equal(await box.inputValue(), '');
				}
				assert.deepEqual(B.errors, []);
			} finally {
				await B.close();
			}
		});
	}
}
