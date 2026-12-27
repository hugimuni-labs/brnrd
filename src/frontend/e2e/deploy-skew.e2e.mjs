// A real A -> B rollout: the phone holds A, the server has only B. /pricing is a SvelteKit route node,
// dynamically imported by the client manifest on navigation, not by the board. Change its rendered markup in B
// so its hash must change, and require a real missing A chunk before accepting recovery as proven.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import {
	cpSync,
	existsSync,
	mkdtempSync,
	readFileSync,
	readdirSync,
	rmSync,
	statSync,
	symlinkSync,
	writeFileSync
} from 'node:fs';
import { createServer, request } from 'node:http';
import { tmpdir } from 'node:os';
import { basename, extname, join, normalize, resolve } from 'node:path';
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
function site(build, loomPort, worker, misses) {
	const server = createServer((req, res) => {
		const path = new URL(req.url, 'http://x').pathname;
		const root = build();
		// Hold the old worker through the rollout: update checks can be delayed on a real phone too.
		if (path === '/service-worker.js') {
			res.writeHead(200, { 'content-type': 'text/javascript', 'cache-control': 'no-cache' });
			res.end(worker);
			return;
		}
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
			misses.push(path);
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

function build(work, out, mark) {
	const pricing = join(work, 'src/routes/pricing/+page.svelte');
	const original = readFileSync(pricing, 'utf8');
	assert.equal(original.split('id="pricing-title"').length, 2);
	writeFileSync(
		pricing,
		original.replace('id="pricing-title"', `id="pricing-title" data-deploy-build="${mark}"`)
	);
	const css = join(work, 'src/routes/layout.css');
	writeFileSync(css, readFileSync(css, 'utf8') + `\nhtml { --deploy-build: ${mark}; }\n`);
	const home = join(work, 'src/routes/+page.svelte');
	writeFileSync(
		home,
		readFileSync(home, 'utf8').replace(
			'<BoardDoor />',
			`<div data-home-build="${mark}"><BoardDoor /></div>`
		)
	);
	const html = join(work, 'src/app.html');
	writeFileSync(
		html,
		readFileSync(html, 'utf8').replace(
			'<html lang="en">',
			`<html lang="en" data-deploy-build="${mark}">`
		)
	);
	execFileSync(process.execPath, [resolve('node_modules/vite/bin/vite.js'), 'build'], {
		cwd: work,
		env: { ...process.env, BRNRD_SPA_OUT: out },
		stdio: 'pipe'
	});
}

function scripts(root, dir = root) {
	return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
		const path = join(dir, entry.name);
		return entry.isDirectory()
			? scripts(root, path)
			: path.endsWith('.js')
				? ['/' + path.slice(root.length + 1)]
				: [];
	});
}

test(
	'a held old board reaches an unvisited lazy route after a deploy',
	{ timeout: 240_000 },
	async (t) => {
		const temp = mkdtempSync(join(tmpdir(), 'deploy-skew-'));
		t.after(() => rmSync(temp, { recursive: true, force: true }));
		const a = join(temp, 'a');
		const b = join(temp, 'b');
		const c = join(temp, 'c');
		// Independent build workspaces: no mutation of the checkout or another test's .svelte-kit output.
		for (const mark of ['A', 'B', 'C']) {
			const work = join(temp, 'work-' + mark);
			cpSync(process.cwd(), work, {
				recursive: true,
				filter: (path) =>
					![
						'node_modules',
						'.svelte-kit',
						'build',
						'build.next',
						'build.old',
						'e2e',
						'repro'
					].includes(basename(path))
			});
			symlinkSync(resolve('node_modules'), join(work, 'node_modules'), 'dir');
			build(work, join(temp, mark.toLowerCase()), mark);
		}
		const oldOnly = scripts(a).filter((path) => !existsSync(join(b, path)));
		assert.ok(oldOnly.length > 0, 'B replaces hashed chunks from A');
		let served = a;
		const misses = [];
		const loom = await partsServer(fixture(), 0, null, cloud);
		const server = await site(
			() => served,
			loom.port,
			readFileSync(join(a, 'service-worker.js')),
			misses
		);
		t.after(() => {
			server.closeAllConnections?.();
			server.close();
			loom.server.closeAllConnections?.();
			loom.server.close();
		});
		const browser = await chromium.launch();
		t.after(() => browser.close());
		const page = await browser.newPage({ viewport: { width: 390, height: 800 }, hasTouch: true });
		const errors = [];
		page.on('pageerror', (e) => errors.push(e.message));
		const base = `http://127.0.0.1:${server.address().port}`;
		await page.goto(base + '/');
		await page.waitForSelector(OVERVIEW, { state: 'attached', timeout: 60_000 });
		await page.waitForFunction(() => !!navigator.serviceWorker?.controller);
		await page.reload();
		await page.waitForSelector(OVERVIEW, { state: 'attached', timeout: 60_000 });
		await page.waitForFunction(() => localStorage.getItem('board.cached') === '1');
		// Pricing really is cold on this phone: its changed module has not been requested or held.
		const pricingA = scripts(a).filter((path) =>
			readFileSync(join(a, path), 'utf8').includes('data-deploy-build')
		);
		assert.ok(pricingA.length > 0, 'the marked pricing component is emitted as a module');
		const held = await page.evaluate(async () => {
			const keys = await caches.keys();
			return (
				await Promise.all(
					keys.map(async (key) =>
						(await (await caches.open(key)).keys()).map((r) => new URL(r.url).pathname)
					)
				)
			).flat();
		});
		for (const path of pricingA)
			assert.ok(!held.includes(path), `pricing is lazy and unheld: ${path}`);
		// Isolate a second phone whose held root document has lost a stylesheet.
		const damaged = await browser.newPage();
		await damaged.goto(base + '/');
		await damaged.waitForSelector(OVERVIEW, { state: 'attached' });
		await damaged.waitForFunction(() => !!navigator.serviceWorker?.controller);
		const homeA = oldOnly.find((path) =>
			readFileSync(join(a, path), 'utf8').includes('data-home-build')
		);
		assert.ok(homeA, 'the server dropped the old home route module');
		const oldCss = await damaged.evaluate(async (home) => {
			const href = [...document.querySelectorAll('link[rel=stylesheet]')]
				.map((link) => link.href)
				.find((url) =>
					[...document.styleSheets].some(
						(sheet) =>
							sheet.href === url &&
							[...sheet.cssRules].some((rule) => rule.cssText.includes('--deploy-build: A'))
					)
				);
			for (const key of await caches.keys()) {
				const cache = await caches.open(key);
				await cache.delete(href);
				await cache.delete(home);
			}
			return new URL(href).pathname;
		}, homeA);
		assert.ok(!existsSync(join(b, oldCss)), 'the server dropped the old stylesheet');
		const phone = await browser.newContext();
		const first = await phone.newPage();
		await first.goto(base + '/');
		await first.waitForSelector(OVERVIEW, { state: 'attached' });
		await first.waitForFunction(() => !!navigator.serviceWorker?.controller);
		served = b;
		await first.goto(base + '/');
		assert.equal(await first.locator('html').getAttribute('data-deploy-build'), 'A');
		await first.waitForFunction(async () => {
			const root = await caches.match('/');
			return (await root?.text())?.includes('data-deploy-build="B"');
		});
		await first.close();

		await page.reload();
		await page.waitForSelector(OVERVIEW, { state: 'attached', timeout: 60_000 });
		assert.equal(
			await page.locator('html').getAttribute('data-deploy-build'),
			'A',
			'first open runs the held old page'
		);
		// A real router-handled link, without hover preloading or a native page.goto that would bypass the defect.
		await page.evaluate(() => {
			const link = document.createElement('a');
			link.href = '/pricing';
			link.textContent = 'lazy pricing';
			link.id = 'deploy-pricing';
			link.dataset.sveltekitPreloadData = 'off';
			// The phone board owns the viewport; a link after it is covered by its fixed header.
			document.querySelector('.brd > header').prepend(link);
		});
		await page.locator('#deploy-pricing').click();
		await page.waitForSelector('#pricing-title[data-deploy-build="B"]', { timeout: 30_000 });
		assert.equal(
			await page.locator('html').getAttribute('data-deploy-build'),
			'B',
			'recovery loaded the new document'
		);
		assert.equal(
			await page.evaluate(() => document.documentElement.classList.contains('phone-board')),
			false,
			'leaving the board releases its document scroll lock'
		);
		assert.ok(
			misses.some((path) => oldOnly.includes(path)),
			'navigation actually requested a dropped A chunk'
		);
		t.diagnostic(`Dropped A chunks requested: ${JSON.stringify(misses)}`);
		assert.deepEqual(errors, []);
		await damaged.goto(base + '/');
		assert.equal(
			await damaged.evaluate(() =>
				getComputedStyle(document.documentElement).getPropertyValue('--deploy-build').trim()
			),
			'B',
			'the app entry URL loads the current stylesheet when its held copy is incomplete'
		);
		await damaged.waitForSelector(OVERVIEW, { state: 'attached' });
		assert.equal(await damaged.locator('[data-landing]').count(), 0);

		served = c;
		const reopened = await phone.newPage();
		await reopened.goto(base + '/');
		assert.equal(
			await reopened.evaluate(() =>
				getComputedStyle(document.documentElement).getPropertyValue('--deploy-build').trim()
			),
			'B',
			'the background refresh cached B and its stylesheet before C replaced them'
		);
		await reopened.waitForSelector(OVERVIEW, { state: 'attached' });
	}
);
