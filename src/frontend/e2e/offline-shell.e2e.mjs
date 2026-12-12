// The board opens with no server at all (self threads/ios-app, the split): a production build behind a small server
// that answers as brnrd.dev does (the page, its hashed files, /v1/ from the synthetic parts). A signed-in cloud board
// registers the service worker, which holds the page and the files it loaded. Then the server stops, and a reload
// still draws the board from what the phone holds and says how old it is. The data path alone is offline.e2e.mjs.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync } from 'node:fs';
import { createServer, request } from 'node:http';
import { tmpdir } from 'node:os';
import { extname, join, normalize } from 'node:path';
import { chromium } from 'playwright';
import { fixture } from './fixture.mjs';
import { partsServer } from './parts-server.mjs';

const cloud = { deployment: 'cloud', tree: null, features: ['account', 'consent'] };
const OVERVIEW = '.brd:not([data-partial]) #overview';
const TYPES = {
	'.html': 'text/html',
	'.js': 'text/javascript',
	'.css': 'text/css',
	'.json': 'application/json',
	'.png': 'image/png',
	'.svg': 'image/svg+xml',
	'.woff2': 'font/woff2',
	'.txt': 'text/plain'
};

// brnrd.dev in small: spa.py's files and shell, and /v1/ passed to the parts server
function site(root, loomPort) {
	const server = createServer((req, res) => {
		const path = new URL(req.url, 'http://x').pathname;
		if (path.startsWith('/v1/')) {
			const up = request(
				{
					host: '127.0.0.1',
					port: loomPort,
					path: req.url,
					method: req.method,
					headers: req.headers
				},
				(r) => {
					res.writeHead(r.statusCode, r.headers);
					r.pipe(res);
				}
			);
			up.on('error', () => res.destroy());
			req.pipe(up);
			return;
		}
		const file = normalize(join(root, path === '/' ? 'index.html' : path));
		const found = file.startsWith(root) && existsSync(file) && statSync(file).isFile();
		if (!found && path.startsWith('/_app/')) {
			res.writeHead(404).end();
			return;
		}
		const served = found ? file : join(root, '200.html');
		res.writeHead(200, {
			'content-type': TYPES[extname(served)] ?? 'application/octet-stream',
			'cache-control':
				served.endsWith('.html') || path === '/service-worker.js' ? 'no-cache' : 'max-age=0'
		});
		res.end(readFileSync(served));
	});
	return new Promise((ok) => server.listen(0, '127.0.0.1', () => ok(server)));
}

test('a held board opens with the server gone', async (t) => {
	const out = mkdtempSync(join(tmpdir(), 'offline-shell-'));
	t.after(() => rmSync(out, { recursive: true, force: true }));
	execFileSync(process.execPath, ['node_modules/vite/bin/vite.js', 'build'], {
		env: { ...process.env, BRNRD_SPA_OUT: out }
	});
	assert.ok(existsSync(join(out, 'service-worker.js')), 'the build writes the service worker');

	const loom = await partsServer(fixture(), 0, null, cloud);
	const server = await site(out, loom.port);
	let stopped = false;
	const stop = () => {
		if (stopped) return;
		stopped = true;
		server.closeAllConnections?.();
		server.close();
		loom.server.closeAllConnections?.();
		loom.server.close();
	};
	const browser = await chromium.launch();
	t.after(async () => {
		await browser.close();
		stop();
	});
	const page = await browser.newPage({ viewport: { width: 390, height: 800 }, hasTouch: true });
	const errors = [];
	page.on('pageerror', (e) => errors.push(e.message));
	const base = `http://127.0.0.1:${server.address().port}/`;

	await page.goto(base);
	await page.waitForSelector(OVERVIEW, { state: 'attached', timeout: 60_000 });
	await page.waitForFunction(() => !!navigator.serviceWorker?.controller, null, {
		timeout: 30_000
	});
	await page.waitForFunction(() => localStorage.getItem('board.cached') === '1');
	// one more open with the worker in charge, so every file the board loads passes through it
	await page.reload();
	await page.waitForSelector(OVERVIEW, { state: 'attached', timeout: 60_000 });
	const held = await page.evaluate(async () => {
		const name = (await caches.keys()).find((k) => k.startsWith('shell-'));
		const keys = name ? await (await caches.open(name)).keys() : [];
		return keys.map((r) => new URL(r.url).pathname);
	});
	assert.ok(held.includes('/'), 'the board page is held');
	assert.ok(
		held.some((p) => p.startsWith('/_app/immutable/')),
		'the hashed files are held'
	);
	assert.ok(
		!held.some((p) => p.startsWith('/v1/')),
		'the shell holds no part: the board keeps its own'
	);

	// the server goes away: nothing answers on its port
	stop();
	await page.reload();
	await page.waitForSelector(OVERVIEW, { state: 'attached', timeout: 60_000 });
	await page.waitForFunction(
		() =>
			/^(offline|not live) · as of \d\d:\d\dZ$/.test(
				document.querySelector('#live')?.textContent.trim() ?? ''
			),
		null,
		{ timeout: 20_000 }
	);
	assert.equal(await page.locator('[data-landing]').count(), 0, 'no landing over a held board');
	assert.deepEqual(errors, []);
});
