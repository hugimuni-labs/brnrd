// Real browser and two real loopback origins; no inference provider.
import { before, after, test } from 'node:test';
import { equal, deepEqual, ok } from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { chromium } from 'playwright';
import { readFile } from 'node:fs/promises';
let server, browser, page, context;
const origin = 'http://127.0.0.1:18765',
	peer = 'http://127.0.0.1:18766',
	errors = [];
before(async () => {
	server = spawn(process.execPath, ['../../scripts/serve_handoff.mjs'], {
		env: { ...process.env, HANDOFF_MAIN_PORT: '18765', HANDOFF_PEER_PORT: '18766' },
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
	page.on('request', (req) => {
		if (req.url().startsWith(peer)) contacts.push(req.url());
	});
	await page.goto(`${origin}/demos/handoff/`);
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
	await page.goto(`${origin}/demos/handoff/`);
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
	deepEqual(errors, []);
});
test('checks page runs delegation, peer, action, four failures and canaries', async () => {
	page.on('dialog', (dialog) => dialog.accept());
	await page.goto(`${origin}/demos/handoff/checks.html`);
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
	await page.goto(`${origin}/demos/handoff/`);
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
	await page.goto(`${origin}/demos/handoff/`);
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
		window.handoff.engine.inference.calls = 8;
	});
	await page.locator('#start').click();
	await page.waitForFunction(() =>
		document.querySelector('#status').textContent.includes('budget exhausted')
	);
	equal(posted, 0);
	page.off('request', count);
});

test('cancelling the exact save proposal writes no capsule', async () => {
	await page.goto(`${origin}/demos/handoff/`);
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
