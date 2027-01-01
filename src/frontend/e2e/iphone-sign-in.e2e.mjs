import { test } from 'node:test';
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { webkit } from 'playwright';
import { open } from './harness.mjs';

const path = '/connect/BR-TESTCODE';
const proof = 'P'.repeat(43);

function backend({
	signedIn = false,
	accepted = false,
	expired = false,
	cancel = false,
	kind = 'ios'
} = {}) {
	let handoff = false;
	const state = { providerVisits: 0, approvals: 0 };
	state.respond = async (req, res, url) => {
		const json = (body, status = 200) => {
			res.writeHead(status, { 'content-type': 'application/json' });
			res.end(JSON.stringify(body));
			return true;
		};
		const redirect = (location) => {
			res.writeHead(303, { location });
			res.end();
			return true;
		};
		assert.ok(!req.url.includes(proof), 'the phone proof stays out of request URLs');
		switch (url.pathname) {
			case '/auth/github/start':
				assert.equal(url.searchParams.get('next'), path);
				return redirect('/auth/test-provider');
			case '/auth/test-provider':
				state.providerVisits++;
				if (cancel) {
					res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
					res.end('<h1>GitHub authorization canceled</h1>');
					return true;
				}
				signedIn = true;
				return redirect('/terms?next=' + path);
			case '/v1/dashboard/terms-status':
				return json({
					authenticated: signedIn,
					documents: { tos: { needs_accept: !accepted, version: 'test', sha256: '0'.repeat(64) } }
				});
			case '/v1/terms/accept':
				accepted = true;
				return json({ ok: true });
			case '/v1' + path + '/iphone-entry': {
				if (kind !== 'ios') return json({}, 404);
				if (expired) return json({}, 410);
				const chunks = [];
				for await (const chunk of req) chunks.push(chunk);
				assert.ok(JSON.parse(Buffer.concat(chunks).toString()).approve_secret === proof);
				handoff = true;
				return json({ ok: true });
			}
			case '/v1' + path: {
				if (!signedIn) return json({ iphone_handoff: handoff }, 401);
				if (req.method === 'POST') {
					const chunks = [];
					for await (const chunk of req) chunks.push(chunk);
					const payload = JSON.parse(Buffer.concat(chunks).toString());
					assert.ok(payload.iphone_handoff && !payload.approve_secret && handoff);
					assert.ok(accepted, 'approval follows terms acceptance');
					state.approvals++;
					return json({ ok: true });
				}
				return json({
					kind,
					iphone_handoff: handoff,
					status: expired ? 'expired' : 'pending',
					github_login: 'phone-review',
					repos: [],
					suggested_repo_full_name: '',
					terms_url: accepted ? '' : '/terms?next=' + path
				});
			}
			default:
				return false;
		}
	};
	return state;
}

async function checkWidthAndCapture(page, name) {
	await page.locator('[data-boot]').waitFor({ state: 'detached' });
	assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
	assert.ok(!(await page.locator('body').innerText()).includes(proof));
	const directory = process.env.BRNRD_VIEWPORT_SHOTS;
	if (directory) await page.screenshot({ path: join(directory, name + '.png') });
}

async function start(state, withoutStorage = false) {
	const B = await open({
		browserType: webkit,
		viewport: { width: 375, height: 812 },
		path: withoutStorage ? '/connect' : path + '#' + proof,
		ready: 'h1',
		respond: state.respond
	});
	if (withoutStorage) {
		await B.page.addInitScript(() => {
			for (const key of ['localStorage', 'sessionStorage']) {
				Object.defineProperty(window, key, {
					get() {
						throw new DOMException('Storage disabled', 'SecurityError');
					}
				});
			}
		});
		await B.page.goto(new URL(path + '#' + proof, B.base).href);
	}
	return B;
}

test('shipped iPhone link goes through GitHub, terms and explicit approval without browser storage', async () => {
	const state = backend();
	const B = await start(state, true);
	try {
		const { page } = B;
		const accept = page.getByRole('button', { name: 'accept and continue' });
		await accept.waitFor();
		await accept.scrollIntoViewIfNeeded();
		await checkWidthAndCapture(page, 'iphone-terms');
		assert.ok(!(await page.locator('body').innerText()).includes(path));
		await page.getByRole('checkbox').check();
		await accept.click();

		const connect = page.getByRole('button', { name: 'Connect iPhone' });
		await connect.waitFor();
		assert.equal(state.providerVisits, 1);
		assert.equal(state.approvals, 0);
		assert.equal(new URL(page.url()).hash, '');
		assert.ok(
			(
				await page.getByRole('link', { name: 'Switch GitHub account' }).getAttribute('href')
			).includes('switch=1')
		);
		await checkWidthAndCapture(page, 'iphone-approval');
		await page.reload();
		await connect.click();
		await page.getByRole('heading', { name: 'Your iPhone is connected' }).waitFor();
		assert.equal(state.approvals, 1);
	} finally {
		await B.close();
	}
});

test('an existing browser session reaches iPhone approval without GitHub', async () => {
	const state = backend({ signedIn: true, accepted: true });
	const B = await start(state);
	try {
		await B.page.getByRole('button', { name: 'Connect iPhone' }).waitFor();
		assert.equal(state.providerVisits, 0);
		assert.equal(state.approvals, 0);
	} finally {
		await B.close();
	}
});

test('an expired iPhone link asks for a fresh sign-in', async () => {
	const state = backend({ signedIn: true, accepted: true, expired: true });
	const B = await start(state);
	try {
		await B.page.getByText('This sign-in link has expired', { exact: false }).waitFor();
		assert.equal(await B.page.getByRole('button', { name: 'Connect iPhone' }).count(), 0);
		assert.equal(state.approvals, 0);
	} finally {
		await B.close();
	}
});

test('canceling at the provider leaves the iPhone unapproved', async () => {
	const state = backend({ cancel: true });
	const B = await start(state);
	try {
		await B.page.getByRole('heading', { name: 'GitHub authorization canceled' }).waitFor();
		assert.equal(state.providerVisits, 1);
		assert.equal(state.approvals, 0);
	} finally {
		await B.close();
	}
});

test('an unavailable pairing service offers a retry', async () => {
	const B = await start({
		respond: (_req, res, url) => {
			if (url.pathname !== '/v1' + path) return false;
			res.writeHead(503);
			res.end();
			return true;
		}
	});
	try {
		await B.page
			.getByRole('alert')
			.getByText(/Check your connection/)
			.waitFor();
		await B.page.getByRole('button', { name: 'Try again' }).waitFor();
	} finally {
		await B.close();
	}
});

test('a phone-shaped fragment on a computer link cannot start GitHub automatically', async () => {
	const state = backend({ kind: 'loom' });
	const B = await start(state);
	try {
		const login = B.page.getByRole('link', { name: 'log in' });
		await login.waitFor();
		assert.ok(!(await login.getAttribute('href')).includes(proof));
		assert.equal(state.providerVisits, 0);
		assert.equal(state.approvals, 0);
	} finally {
		await B.close();
	}
});
