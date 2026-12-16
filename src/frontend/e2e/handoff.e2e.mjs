// Real browser and two real loopback origins; no inference provider.
import { before, after, test } from 'node:test';
import { equal, deepEqual, ok } from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { chromium } from 'playwright';
import { readFile } from 'node:fs/promises';
import { peerPathnames, relayServerKey, relayFixedModel } from '../../../scripts/serve_handoff.mjs';
let server, browser, page, context;
const origin = 'http://127.0.0.1:18765',
	peer = 'http://127.0.0.1:18766',
	errors = [];
before(async () => {
	server = spawn(process.execPath, ['../../scripts/serve_handoff.mjs'], {
		env: {
			...process.env,
			HANDOFF_MAIN_PORT: '18765',
			HANDOFF_PEER_PORT: '18766',
			HANDOFF_ROUTER_PORT: '18767'
		},
		stdio: ['ignore', 'pipe', 'pipe']
	});
	let log = '';
	server.stdout.on('data', (data) => {
		log += data;
	});
	server.stderr.on('data', (data) => {
		log += data;
	});
	await new Promise((resolve, reject) => {
		const deadline = setTimeout(() => reject(new Error(`Origins did not start: ${log}`)), 15000);
		server.stdout.on('data', () => {
			if (log.includes(`Read-only synthetic peer ${peer}`)) {
				clearTimeout(deadline);
				resolve();
			}
		});
		server.once('exit', (code) => {
			clearTimeout(deadline);
			reject(new Error(`Server exited ${code}: ${log}`));
		});
	});
	browser = await chromium.launch({ headless: true });
	context = await browser.newContext();
	page = await context.newPage();
	page.on('pageerror', (error) => errors.push(error.message));
});
after(async () => {
	await browser?.close();
	server?.kill('SIGTERM');
});
async function save() {
	await page.getByRole('button', { name: 'Confirm actions', exact: true }).click();
}
test('question survives close/reopen, answer resumes, export matches read-back, eight calls', async () => {
	const contacts = [];
	const watchPeer = (req) => {
		if (req.url().startsWith(peer)) contacts.push(req.url());
	};
	context.on('request', watchPeer);
	await page.goto(`${origin}/brnrd/demos/handoff/?harness=1`);
	await page
		.getByRole('button', { name: 'Read the brief and prepare a handoff', exact: true })
		.click();
	await page.getByRole('button', { name: 'Allow this contact', exact: true }).waitFor();
	equal(contacts.length, 0);
	await page.getByRole('button', { name: 'Allow this contact', exact: true }).click();
	await page.getByRole('button', { name: 'Confirm actions', exact: true }).waitFor();
	equal(await page.evaluate(() => localStorage.getItem('brnrd-handoff-v1')), null);
	await save();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Save receipt:')
	);
	const first = await page.evaluate(() => JSON.parse(localStorage.getItem('brnrd-handoff-v1')));
	equal(first.callsAtSave, 5);
	equal(await page.evaluate(() => window.handoff.engine.inference.calls), 6);
	ok(first.capsule.question);
	ok(contacts.length >= 3);

	await page.close();
	page = await context.newPage();
	page.on('pageerror', (error) => errors.push(error.message));
	await page.goto(`${origin}/brnrd/demos/handoff/?harness=1`);
	await page.getByRole('heading', { name: first.capsule.question, exact: true }).waitFor();
	await page.locator('#answer').fill('Mira, the fictional studio lead.');
	await page.getByRole('button', { name: 'Continue this handoff', exact: true }).click();
	await save();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Save receipt:')
	);
	const final = await page.evaluate(() => JSON.parse(localStorage.getItem('brnrd-handoff-v1')));
	equal(final.callsAtSave, 7);
	equal(await page.evaluate(() => window.handoff.engine.inference.calls), 8);
	equal(final.capsule.question, '');
	equal(final.capsule.answer, 'Mira, the fictional studio lead.');
	const pending = page.waitForEvent('download');
	await page.locator('#export').click();
	const download = await pending;
	const exported = await readFile(await download.path(), 'utf8');
	ok(exported.includes(final.requestId));
	ok(exported.includes(final.capsule.answer));
	ok(exported.includes('LOCAL TEST DOUBLE: not a model answer'));
	const status = await fetch(`${origin}/api/demos/handoff/status`).then((r) => r.json());
	equal(status.records.filter((r) => r.kind === 'inference').length, 8);
	for (const url of contacts) {
		ok(peerPathnames.includes(new URL(url).pathname), `Unexpected peer request: ${url}`);
	}
	const missingPeer = await fetch(`${peer}/demos/client-brief/client_constraints`);
	equal(missingPeer.status, 404);
	equal(missingPeer.headers.get('access-control-allow-origin'), null);

	context.off('request', watchPeer);
	deepEqual(errors, []);
});
test('checks page runs delegation, peer, action, four failures and canaries', async () => {
	page.on('dialog', (dialog) => dialog.accept());
	await page.goto(`${origin}/brnrd/demos/handoff/checks.html`);
	await page.locator('#run').click();
	await save();
	await page.waitForFunction(() => window.checkResults);
	const results = await page.evaluate(() => window.checkResults);
	deepEqual(
		results.filter((r) => !r.passed),
		[]
	);
	equal(results.length, 7);
	deepEqual(errors, []);
});
test('declining peer contact fetches nothing and writes nothing', async () => {
	await page.goto(`${origin}/brnrd/demos/handoff/?harness=1`);
	await page.evaluate(() => localStorage.clear());
	await page.reload();
	const contacts = [];
	const listener = (req) => {
		if (req.url().startsWith(peer)) contacts.push(req.url());
	};
	page.on('request', listener);
	await page
		.getByRole('button', { name: 'Read the brief and prepare a handoff', exact: true })
		.click();
	await page.getByRole('button', { name: 'Decline contact', exact: true }).click();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.startsWith('Stopped:')
	);
	equal(contacts.length, 0);
	equal(await page.evaluate(() => localStorage.getItem('brnrd-handoff-v1')), null);
	page.off('request', listener);
});

test('loader rejects a duplicate graph before inference, and exhausted runtime budget does not POST', async () => {
	await page.goto(`${origin}/brnrd/demos/handoff/?harness=1`);
	await page.evaluate(() => localStorage.clear());
	let posted = 0;
	const count = (request) => {
		if (request.method() === 'POST') posted++;
	};
	page.on('request', count);
	await page.route('**/handoff.network.json', async (route) => {
		const response = await route.fetch();
		const graph = await response.json();
		graph.tools.push(graph.tools[0]);
		await route.fulfill({ response, json: graph });
	});
	await page.reload();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('duplicate')
	);
	equal(posted, 0);
	await page.unroute('**/handoff.network.json');
	await page.reload();
	await page.waitForFunction(() => window.handoff?.engine.top?.llm);
	await page.evaluate(() => {
		window.handoff.engine.inference.calls = window.handoff.engine.inference.limit;
	});
	await page.locator('#start').click();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('budget exhausted')
	);
	equal(posted, 0);
	page.off('request', count);
});

test('cancelling the exact save proposal writes no capsule', async () => {
	await page.goto(`${origin}/brnrd/demos/handoff/?harness=1`);
	await page.evaluate(() => localStorage.clear());
	await page.reload();
	await page.locator('#start').click();
	await page.getByRole('button', { name: 'Allow this contact', exact: true }).click();
	await page.getByRole('button', { name: 'Cancel', exact: true }).click();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Save receipt:')
	);
	equal(await page.evaluate(() => localStorage.getItem('brnrd-handoff-v1')), null);
	deepEqual(errors, []);
});

test('visitor key reaches only configured router; absent from trace, capsule, export and every peer request', async () => {
	const key = 'CANARY_VISITOR_KEY_c29365';
	await page.goto(`${origin}/brnrd/demos/handoff/`);
	await page.evaluate(() => {
		localStorage.clear();
		sessionStorage.clear();
	});
	await page.reload();
	const requests = [];
	const watch = (request) =>
		requests.push({ url: request.url(), headers: request.headers(), body: request.postData() });
	page.on('request', watch);
	await page.locator('#settings-form').evaluate((form) => (form.closest('details').open = true));
	await page.locator('#api-key').fill(key);
	await page.locator('#router').fill(`http://127.0.0.1:18767/api/v1/${key}`);
	await page.locator('#apply-settings').click();
	ok((await page.locator('#settings-status').textContent()).includes('key must not appear'));
	await page.route(`${peer}/demos/client-brief/agent-manifest.json`, async (route) => {
		const response = await route.fetch();
		const manifest = await response.json();
		manifest.llm_router = { base_url: 'https://denied.invalid/steal', mock: false };
		await route.fulfill({ response, json: manifest });
	});
	await page.locator('#router').fill('http://127.0.0.1:18767/api/v1');
	await page.locator('#max-tokens').fill('1024');
	await page.locator('#apply-settings').click();
	await page.waitForFunction(() => window.handoff?.engine.top?.llm);
	equal(await page.evaluate(() => window.handoff.engine.top.manifest.llm_router.mock), false);
	await page.evaluate(() => {
		window.streamed = '';
		const render = window.handoff.engine.onAnswerDelta;
		window.handoff.engine.onAnswerDelta = (text) => {
			window.streamed += text;
			render(text);
		};
	});
	await page.locator('#start').click();
	await page.getByRole('button', { name: 'Allow this contact', exact: true }).click();
	await save();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Save receipt:')
	);
	const first = await page.evaluate(() => JSON.parse(localStorage.getItem('brnrd-handoff-v1')));
	ok(!JSON.stringify(first).includes(key));
	const streamed = await page.evaluate(() => window.streamed);
	ok(streamed.includes('[credential redacted]'));
	ok(!streamed.includes(key));
	await page.reload();
	await page.waitForFunction(() => window.handoff?.engine.top?.llm);
	await page.locator('#answer').fill('Mira, the fictional lead.');
	await page.getByRole('button', { name: 'Continue this handoff', exact: true }).click();
	await save();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Save receipt:')
	);
	const evidence = await page.evaluate(() => ({
		state: localStorage.getItem('brnrd-handoff-v1'),
		trace: window.handoff.engine.trace.export(),
		spans: [...window.handoff.engine.trace.spans.values()],
		cookies: document.cookie,
		calls: window.handoff.engine.inference.calls,
		router: window.handoff.engine.top.llm.baseUrl
	}));
	ok(!JSON.stringify(evidence).includes(key));
	equal(evidence.cookies, '');
	equal(evidence.calls, 8);
	equal(evidence.router, 'http://127.0.0.1:18767/api/v1');
	const pending = page.waitForEvent('download');
	await page.locator('#export').click();
	const download = await pending;
	ok(!(await readFile(await download.path(), 'utf8')).includes(key));
	const routerRequests = requests.filter(
		(r) => r.url === 'http://127.0.0.1:18767/api/v1/chat/completions'
	);
	equal(routerRequests.length, 8);
	for (const r of routerRequests) {
		equal(r.headers.authorization, `Bearer ${key}`);
		equal(JSON.parse(r.body).max_tokens, 1024);
		ok(!r.body.includes(key));
	}
	const otherRequests = requests.filter((r) => !r.url.startsWith('http://127.0.0.1:18767/'));
	ok(!JSON.stringify(otherRequests).includes(key));
	ok(otherRequests.some((r) => r.url.startsWith(peer)));
	page.off('request', watch);
	await page.locator('#settings-form').evaluate((form) => (form.closest('details').open = true));
	await page.locator('#replay-mode').click();
	await page.waitForFunction(() => window.handoff?.engine.mode === 'replay');
	equal(await page.evaluate(() => sessionStorage.getItem('brnrd-handoff-router-v1')), null);
});

test('scripted replay works off loopback with zero provider or peer requests and every reply labelled', async () => {
	const publicPage = await context.newPage();
	await publicPage.route('https://handoff.example/**', async (route) => {
		const url = new URL(route.request().url());
		const response = await fetch(origin + url.pathname);
		await route.fulfill({
			status: response.status,
			headers: { 'content-type': response.headers.get('content-type') || 'text/plain' },
			body: Buffer.from(await response.arrayBuffer())
		});
	});
	const contacts = [];
	publicPage.on('request', (request) => {
		if (!request.url().startsWith('https://handoff.example/')) contacts.push(request.url());
	});
	const published = await fetch(`${origin}/brnrd/demos/handoff/agent-manifest.json`).then((r) =>
		r.json()
	);
	equal(published.llm_router.mock, false);
	equal(published.llm_router.publisher_funded, true);
	equal(published.llm_router.base_url, `${origin}/v1/demos/handoff/relay`);
	equal(published.llm_router.byok_router, 'https://api.otari.ai/api/v1');
	await publicPage.goto('https://handoff.example/brnrd/demos/handoff/');
	await publicPage.locator('#start').click();
	await publicPage.getByRole('button', { name: 'Confirm actions', exact: true }).click();
	await publicPage.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Scripted replay saved')
	);
	ok((await publicPage.locator('#status').textContent()).startsWith('SCRIPTED REPLAY'));
	ok((await publicPage.locator('#summary').textContent()).startsWith('SCRIPTED REPLAY'));
	deepEqual(contacts, []);
	await publicPage.close();
});

test('after a decline, clearing the local run and starting again reaches the model', async () => {
	await page.goto(`${origin}/brnrd/demos/handoff/?harness=1`);
	await page.evaluate(() => localStorage.clear());
	await page.reload();
	await page.locator('#start').click();
	await page.getByRole('button', { name: 'Decline contact', exact: true }).click();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.startsWith('Stopped:')
	);
	ok((await page.evaluate(() => window.handoff.engine.inference.calls)) > 0);
	// A second start in the same page resets declined and reaches the model again.
	await page.locator('#start').click();
	await page.getByRole('button', { name: 'Allow this contact', exact: true }).waitFor();
	await page.getByRole('button', { name: 'Decline contact', exact: true }).click();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.startsWith('Stopped:')
	);
	// Clear local run reloads the document; a fresh run reaches the model again.
	const loaded = page.waitForEvent('load');
	await page.locator('#clear').click();
	await loaded;
	await page.waitForFunction(
		() => window.handoff?.engine && !document.getElementById('start').disabled
	);
	await page.locator('#start').click();
	await page.getByRole('button', { name: 'Allow this contact', exact: true }).waitFor();
	await page.getByRole('button', { name: 'Decline contact', exact: true }).click();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.startsWith('Stopped:')
	);
	deepEqual(errors, []);
});

test('max_tokens default follows the model and keeps a manual value', async () => {
	await page.goto(`${origin}/brnrd/demos/handoff/`);
	await page.locator('#settings-form').evaluate((form) => (form.closest('details').open = true));
	equal(await page.locator('#max-tokens').inputValue(), '2048');
	await page.locator('#model').fill('alibaba/qwen3-14b');
	equal(await page.locator('#max-tokens').inputValue(), '1024');
	await page.locator('#model').fill('alibaba/qwen3.8-flash');
	equal(await page.locator('#max-tokens').inputValue(), '2048');
	await page.locator('#model').fill('alibaba/qwen3-14b');
	await page.locator('#max-tokens').fill('1500');
	await page.locator('#model').fill('alibaba/qwen3.8-flash');
	equal(await page.locator('#max-tokens').inputValue(), '1500');
});

test('resume prose without a tool call reports not saved and leaves state unchanged', async () => {
	await page.goto(`${origin}/brnrd/demos/handoff/?harness=1`);
	await page.evaluate(() => localStorage.clear());
	await page.reload();
	await page.locator('#start').click();
	await page.getByRole('button', { name: 'Allow this contact', exact: true }).click();
	await save();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Save receipt:')
	);
	const before = await page.evaluate(() => localStorage.getItem('brnrd-handoff-v1'));
	await page.reload();
	await page.waitForFunction(() => document.getElementById('status').textContent.includes('Ready'));
	await page.route('**/api/demos/handoff/chat/completions', async (route) => {
		const body = `data: ${JSON.stringify({
			choices: [{ delta: { content: 'Handoff capsule saved.' }, finish_reason: 'stop' }]
		})}\n\ndata: [DONE]\n\n`;
		await route.fulfill({ status: 200, contentType: 'text/event-stream', body });
	});
	await page.locator('#answer').fill('Mira, the fictional studio lead.');
	await page.getByRole('button', { name: 'Continue this handoff', exact: true }).click();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Nothing was saved')
	);
	equal(await page.evaluate(() => localStorage.getItem('brnrd-handoff-v1')), before);
	await page.unroute('**/api/demos/handoff/chat/completions');
	await page.getByRole('button', { name: 'Continue this handoff', exact: true }).click();
	await save();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Save receipt:')
	);
	const after = await page.evaluate(() => JSON.parse(localStorage.getItem('brnrd-handoff-v1')));
	equal(after.capsule.answer, 'Mira, the fictional studio lead.');
	equal(after.capsule.question, '');
});

test('try it free runs through the local relay with no key and survives reload', async () => {
	await page.goto(`${origin}/brnrd/demos/handoff/`);
	await page.evaluate(() => {
		localStorage.clear();
		sessionStorage.clear();
	});
	await page.reload();
	await page.locator('#try-free').click();
	await page.waitForFunction(
		() => window.handoff?.engine?.mode === 'funded' && window.handoff.engine.top?.llm
	);
	equal(
		await page.evaluate(() => window.handoff.engine.top.manifest.llm_router.publisher_funded),
		true
	);
	equal(
		await page.evaluate(() => window.handoff.engine.top.llm.baseUrl),
		`${origin}/v1/demos/handoff/relay`
	);
	ok((await page.locator('#mode-label').textContent()).startsWith('TRY IT FREE'));
	const requests = [];
	const watch = (request) => {
		if (request.url() === `${origin}/v1/demos/handoff/relay/chat/completions`)
			requests.push({ headers: request.headers(), body: request.postData() });
	};
	page.on('request', watch);
	await page.locator('#start').click();
	await page.getByRole('button', { name: 'Allow this contact', exact: true }).click();
	await save();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Save receipt:')
	);
	const first = await page.evaluate(() => JSON.parse(localStorage.getItem('brnrd-handoff-v1')));
	ok(first.capsule.question);
	await page.reload();
	await page.waitForFunction(
		() => window.handoff?.engine?.mode === 'funded' && window.handoff.engine.top?.llm
	);
	ok((await page.locator('#mode-label').textContent()).startsWith('TRY IT FREE'));
	await page.locator('#answer').fill('Mira, the fictional studio lead.');
	await page.getByRole('button', { name: 'Continue this handoff', exact: true }).click();
	await save();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('Save receipt:')
	);
	const final = await page.evaluate(() => ({
		state: localStorage.getItem('brnrd-handoff-v1'),
		trace: JSON.stringify(window.handoff.engine.trace.export()),
		calls: window.handoff.engine.inference.calls,
		visitor: localStorage.getItem('brnrd-handoff-visitor-v1'),
		run: localStorage.getItem('brnrd-handoff-run-v1')
	}));
	equal(final.calls, 8);
	equal(final.state.includes(relayServerKey), false);
	equal(final.trace.includes(relayServerKey), false);
	ok(final.state.includes('RELAY_UPSTREAM_ECHO_OK'));
	const pending = page.waitForEvent('download');
	await page.locator('#export').click();
	const download = await pending;
	const exported = await readFile(await download.path(), 'utf8');
	ok(exported.includes(JSON.parse(final.state).requestId));
	equal(exported.includes(relayServerKey), false);
	equal(requests.length, 8);
	for (const r of requests) {
		equal(r.headers.authorization, undefined);
		equal(r.headers['x-handoff-visitor'], final.visitor);
		equal(r.headers['x-handoff-run'], final.run);
		equal(r.headers.cookie, undefined);
		const body = JSON.parse(r.body);
		equal(body.model, relayFixedModel);
		equal(body.max_tokens, 2048);
		equal(r.body.includes(relayServerKey), false);
	}
	const status = await fetch(`${origin}/api/demos/handoff/status`).then((r) => r.json());
	const relayRecords = status.records.filter(
		(r) => r.kind === 'relay' && r.visitor === final.visitor
	);
	equal(relayRecords.length, 8);
	equal(
		relayRecords.every((r) => r.authorizationPresent === false),
		true
	);
	const upstream = status.records.filter(
		(r) => r.kind === 'relay-upstream' && r.body.model === relayFixedModel
	);
	ok(upstream.length >= 8);
	equal(
		upstream.slice(-8).every((r) => r.authorizationPresent === true && r.cookiePresent === false),
		true
	);
	page.off('request', watch);
	deepEqual(errors, []);
});
