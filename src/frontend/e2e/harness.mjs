// One board per test file: the synthetic parts (fixture.mjs) behind parts-server, vite dev proxying /v1 to it, and a
// headless chromium on `/` (localhost, so the board mounts). Timing here is not a measure: §D7 is measured on a build.
import { createServer } from 'vite';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { chromium } from 'playwright';
import { fileURLToPath } from 'node:url';
import { fixture } from './fixture.mjs';
import { partsServer } from './parts-server.mjs';

const root = fileURLToPath(new URL('..', import.meta.url));

// Every width mounts no thread column until one is opened (desk-flow): the places are the board's first column.
const READY = '.brd:not([data-partial]) #overview';
export async function open({
	parts = fixture(),
	browserType = chromium,
	viewport = { width: 1440, height: 900 },
	consent = null,
	site = null,
	// A cold load paints before the parts it names have arrived: the board is ready once it is whole.
	ready = READY,
	path = '/',
	navigationTimeout = 30_000,
	lag = null,
	respond = null,
	persistent = false,
	hasTouch = false,
	timezoneId,
	fixedTime,
	// A desktop opens on the brnrd chat beside the places; `opened` names a thread to open first, as a row tap does.
	opened = null
} = {}) {
	const loom = await partsServer(parts, 0, consent, site, lag, respond);
	process.env.BRNRD_DEV_TARGET = `http://127.0.0.1:${loom.port}`;
	const vite = await createServer({
		root,
		logLevel: 'error',
		server: { port: 0, host: '127.0.0.1' }
	});
	await vite.listen();
	const base = `http://127.0.0.1:${vite.httpServer.address().port}/`;
	// a browser that is not installed must fail the test, not leave vite holding the process open:
	// on 2026-11-11 a WebKit launch on a Chromium-only runner hung main's CI for over an hour
	// WebKit's ephemeral contexts discard Cache API entries on navigation; restoration needs a profile.
	const profile = persistent ? await mkdtemp(join(tmpdir(), 'board-e2e-')) : null;
	const launch = profile
		? browserType.launchPersistentContext(profile, { viewport, hasTouch, timezoneId })
		: browserType.launch();
	const browser = await launch.catch(async (e) => {
		await vite.close();
		loom.server.closeAllConnections?.();
		loom.server.close();
		if (profile) await rm(profile, { recursive: true, force: true });
		throw e;
	});
	const page = profile
		? await browser.newPage()
		: await browser.newPage({ viewport, hasTouch, timezoneId });
	const closeBrowser = async () => {
		await browser.close();
		if (profile) await rm(profile, { recursive: true, force: true });
	};
	const errors = [],
		requests = [];
	page.on('pageerror', (e) => errors.push(e.message));
	page.on('console', (m) => {
		if (m.type() === 'error' && m.text().startsWith('[board-render-error]')) errors.push(m.text());
	});
	// A Svelte boundary catches render exceptions before window.onerror. Count its fallback too,
	// including a transient fallback that immediately retries, so B.errors assertions stay meaningful.
	await page.addInitScript(() => {
		const seen = new WeakSet();
		const record = (node) => {
			if (!(node instanceof Element)) return;
			const found = [...node.querySelectorAll('[data-board-error]')];
			if (node.matches('[data-board-error]')) found.push(node);
			for (const e of found) {
				if (seen.has(e)) continue;
				seen.add(e);
				console.error('[board-render-error]', e.textContent);
			}
		};
		new MutationObserver((records) => {
			for (const r of records) for (const node of r.addedNodes) record(node);
		}).observe(document, { childList: true, subtree: true });
	});
	page.on('request', (r) => requests.push(new URL(r.url()).pathname));
	try {
		if (fixedTime) await page.clock.setFixedTime(fixedTime);
		await page.goto(new URL(path, base).href, { timeout: navigationTimeout });
		await page.waitForSelector(ready, {
			timeout: 60_000,
			...(ready === READY ? { state: 'attached' } : {})
		});
		// the boot frames cover the page for a moment: a click before they go lands on them
		await page.locator('[data-boot]').waitFor({ state: 'detached', timeout: 10_000 });
		if (opened && viewport.width >= 800 && ready === READY) await show(page, opened);
	} catch (e) {
		// a page that never got ready must not leave its browser and servers holding the test process open
		await closeBrowser();
		await vite.close();
		loom.server.closeAllConnections?.();
		loom.server.close();
		throw e;
	}
	return {
		page,
		// a desktop shows one thread column beside the overview: open this one, as a row tap does
		show: (id, o) => show(page, id, o),
		loom,
		errors,
		requests,
		base,
		browser,
		async close() {
			await closeBrowser();
			await vite.close();
			loom.server.closeAllConnections?.();
			loom.server.close();
		}
	};
}

// Open a thread's column the way a row tap does (board.go: on a desktop it stands in the thread column beside the
// places and the chat), then wait until it is on the screen. 'inbox' is the brnrd chat's own column. A thread is its wishes with their letters folded under each, so
// this also opens every fold there, as a reader reading the thread whole would: most files read its letters. The
// open keys persist, so a letter landing later in an opened fold shows; desk.e2e and board.e2e test the folds shut.
export async function show(page, id, { unfold = true } = {}) {
	await page.waitForFunction(() => !!window.__board);
	await page.evaluate((id) => window.__board.go(id), id);
	if (id === 'inbox') return void (await page.locator('.desk-chat').waitFor());
	await page.locator(`[data-column="${id}"]`).waitFor();
	if (unfold) {
		await page.$$eval(`[data-column="${id}"] .outline-head[aria-expanded="false"]`, (bs) =>
			bs.forEach((b) => b.click())
		);
		await page.$$eval(`[data-column="${id}"] .lg-fold:not(.open)`, (bs) =>
			bs.forEach((b) => b.click())
		);
	}
}
