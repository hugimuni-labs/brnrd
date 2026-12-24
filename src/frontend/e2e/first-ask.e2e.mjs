import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const site = { deployment: 'cloud', tree: null, features: ['account', 'consent', 'dashboard'] };
const key = 'brnrd.firstAsk';
const ask = 'FirstAskPrivateSentinel <strong>write a migration plan</strong>';
const existing = 'Already writing a letter';
const resident = {
	id: 'letter:resident:first',
	at: '2026-10-27T09:01:00Z',
	from: 'resident',
	to: 'channel:relay/ada',
	threads: ['inbox'],
	body: 'The resident wrote first.'
};
const regressions = ['resident-arrives', 'resident-first', 'expires-in-editor'];

function board(scenario) {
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
			'conversation/0':
				scenario === 'history'
					? [...inbox.letters, welcome]
					: scenario === 'resident-first'
						? [welcome, resident]
						: [welcome],
			beads: {}
		},
		{ ...parts.index, threads: parts.index.threads.filter((t) => t.id === 'inbox') }
	);
}

// Stand in for GitHub OAuth and the computer's publication, behind the same
// HTTP paths the sign-in, setup, approval and chat screens use.
function setupBackend(scenario) {
	let signedIn = false;
	return async (req, res, url, publish) => {
		const json = (body, status = 200) => {
			res.writeHead(status, { 'content-type': 'application/json' });
			res.end(JSON.stringify(body));
			return true;
		};
		switch (url.pathname) {
			case '/v1/loom/index':
				return signedIn ? false : json({}, 401);
			case '/v1/dashboard/login-context':
				return json({
					authenticated: false,
					oauth_ready: true,
					signin_url: '/auth/github/start?next=/',
					next: '/'
				});
			case '/auth/github/start':
				signedIn = true;
				res.writeHead(302, { location: '/' });
				res.end();
				return true;
			case '/v1/connect/BR-TEST': {
				if (req.method === 'POST') {
					const chunks = [];
					for await (const chunk of req) chunks.push(chunk);
					if (JSON.parse(Buffer.concat(chunks).toString()).board !== true)
						return json({ ok: false, notice: 'Board sharing is required in this fixture' }, 400);
					publish(board(scenario));
					return json({ ok: true, notice: 'Computer connected' });
				}
				return json({
					status: 'pending',
					repos: [],
					suggested_repo_full_name: 'ada/self',
					suggested_forge: 'github',
					kind: 'loom'
				});
			}
			default:
				return false;
		}
	};
}

for (const browserType of [chromium, webkit]) {
	for (const scenario of ['send', 'clear', 'expired', 'draft', 'history', ...regressions]) {
		test(`first ask · ${browserType.name()} · ${scenario}`, async () => {
			const B = await open({
				parts: {},
				consent: { state: 'none' },
				site,
				path: '/?wait=600',
				respond: setupBackend(scenario),
				ready: 'h1',
				browserType
			});
			const { page } = B;
			const beforeSend = [];
			const logs = [];
			page.on('request', (r) => beforeSend.push(r.url() + (r.postData() ?? '')));
			page.on('console', (m) => logs.push(m.text()));
			try {
				// Wait for the anonymous landing to hydrate before clicking its prerendered link.
				await page.waitForFunction(
					() => performance.getEntriesByName(location.origin + '/v1/loom/index').length > 0
				);
				await page.locator('.pips .on').waitFor({ state: 'attached' });
				await page.locator('[data-boot]').waitFor({ state: 'detached' });
				await page.getByRole('textbox', { name: 'Your ask' }).fill(ask);
				await page.getByRole('button', { name: 'Ask', exact: true }).click({ force: true });
				await page.getByText('It is awake. One limb is on it.').waitFor();
				assert.equal(
					await page.evaluate((key) => JSON.parse(localStorage.getItem(key))?.body, key),
					ask
				);
				await page.evaluate(
					({ scenario, key, existing }) => {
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
					{ scenario, key, existing }
				);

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
				const regression = regressions.includes(scenario);
				if (scenario === 'send' || scenario === 'clear' || regression) {
					await page.waitForFunction(
						(ask) => document.querySelector('.desk-chat textarea')?.value === ask,
						ask,
						{ timeout: 5000 }
					);
					await box.fill(ask + ' with edits');
					if (scenario === 'resident-arrives') {
						B.loom.set(board('resident-first'));
						await page.getByText(resident.body, { exact: true }).waitFor();
						// Wait for the board load's outbox reconciliation, which also checks the ask.
						await page.evaluate(() => window.__board.resumeOutbox());
						assert.equal(await box.inputValue(), ask + ' with edits');
					} else if (scenario === 'expires-in-editor') {
						await page.evaluate((key) => {
							const { expiresAt } = JSON.parse(localStorage.getItem(key));
							Date.now = () => expiresAt + 1;
						}, key);
					} else if (!regression) {
						await box.blur(); // Ordinary board drafts sync on blur.
						await page.reload();
						await page.waitForFunction(
							(ask) => document.querySelector('.desk-chat textarea')?.value === ask,
							ask + ' with edits'
						);
					}
				} else {
					await page.waitForFunction((key) => localStorage.getItem(key) === null, key);
					assert.equal(await box.inputValue(), scenario === 'draft' ? existing : '');
				}
				assert.deepEqual(B.loom.drafts, []);
				assert.deepEqual(B.loom.sent, []);
				for (const value of [...beforeSend, ...logs, page.url()])
					assert.ok(!value.includes('FirstAskPrivateSentinel'));
				if (scenario === 'send' || regression) {
					await Promise.all([
						page.waitForResponse(
							(r) =>
								new URL(r.url()).pathname === '/v1/loom/letters' &&
								r.request().method() === 'POST' &&
								r.ok(),
							{ timeout: 5000 }
						),
						page.locator('.desk-chat button.send').click()
					]);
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
