// The signed-out landing on a phone (threads/landing-phone, then threads/landing-story in brnrd-self): the h1 is the
// headline from the first look (no typewriter, W9), and the install line, one nav click away (P40), shows through
// `| sh` without a hidden scroll.
import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';

const HEADLINE = 'Intelligence that carries work forward.';
const PHONE = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true };

let B;
before(async () => (B = await open()));
after(() => B?.close());

async function landing(options = {}, init = null) {
	const ctx = await B.browser.newContext({ ...PHONE, ...options }),
		page = await ctx.newPage();
	if (init) await page.addInitScript(init);
	await page.route('**/v1/loom/**', (r) => r.fulfill({ status: 401, body: '{}' }));
	await page.route('**/v1/dashboard/**', (r) => r.fulfill({ status: 401, body: '{}' }));
	await page.goto(B.base);
	await page.locator('[data-landing] h1').waitFor();
	return { ctx, page };
}

const h1 = (page) =>
	page.evaluate(() => document.querySelector('[data-landing] h1').textContent.trim());

test('the h1 is the headline from the first look, with no reveal', async () => {
	const { ctx, page } = await landing();
	assert.equal(await h1(page), HEADLINE);
	assert.equal(await page.locator('[data-landing] h1 span').count(), 0);
	await ctx.close();
});

test('with reduced motion the h1 is the headline from the first look', async () => {
	const { ctx, page } = await landing({ reducedMotion: 'reduce' });
	assert.equal(await h1(page), HEADLINE);
	await page.waitForTimeout(3000);
	assert.equal(await h1(page), HEADLINE);
	assert.equal(await page.locator('[data-landing] h1 span').count(), 0);
	await ctx.close();
});

test('both install lines show through `| sh` at 390 wide, wrapped rather than scrolled', async () => {
	const { ctx, page } = await landing();
	const lines = await page.$$eval('[data-landing] pre', (pres) =>
		pres
			.filter((p) => p.textContent.includes('brnrd.dev/install'))
			.map((p) => ({
				text: p.textContent,
				hidden: p.scrollWidth - p.clientWidth,
				right: p.getBoundingClientRect().right
			}))
	);
	assert.equal(lines.length, 1, 'the install line on the start slide');
	for (const line of lines) {
		assert.match(line.text, /curl -fsSL https:\/\/brnrd\.dev\/install \| sh/);
		assert.ok(line.hidden <= 0, `nothing scrolled out of view (${line.hidden}px hidden)`);
		assert.ok(line.right <= 390, `inside the viewport (right edge ${line.right})`);
	}
	assert.ok(
		(await page.evaluate(() => document.documentElement.scrollWidth)) <= 390,
		'the page itself does not scroll sideways'
	);
	await ctx.close();
});

// The install line on the signed-out first screen (threads/install-line in brnrd-self): inside the first viewport
// before any scroll, one press of copy puts exactly the install constant on the clipboard, nothing scrolls sideways.
const INSTALL = 'curl -fsSL https://brnrd.dev/install | sh';
for (const [engine, browserType] of [
	['chromium', chromium],
	['webkit', webkit]
])
	for (const [name, viewport, touch] of [
		['phone', { width: 390, height: 844 }, true],
		['narrow phone', { width: 360, height: 740 }, true],
		['desktop', { width: 1280, height: 800 }, false]
	]) {
		test(`${engine}: the nav's install link brings the line and its copy button into the ${name} viewport`, async () => {
			const E = await open({ browserType });
			try {
				const ctx = await E.browser.newContext({ viewport, isMobile: touch, hasTouch: touch });
				if (engine === 'chromium')
					await ctx.grantPermissions(['clipboard-read', 'clipboard-write']);
				const page = await ctx.newPage();
				// Where the browser grants no clipboard permission (webkit), a stub records what the press writes.
				if (engine === 'webkit')
					await page.addInitScript(() => {
						window.__clip = null;
						Object.defineProperty(navigator, 'clipboard', {
							value: { writeText: async (t) => void (window.__clip = t) },
							configurable: true
						});
					});
				// The status text is cleared 1.5 s after a press. A slow click returns after that,
				// so the text has to be kept from the moment it appears.
				await page.addInitScript(() => {
					window.__installStatus = '';
					const latch = () => {
						const t = document.querySelector('[role="status"]')?.textContent || '';
						if (t) window.__installStatus = t;
					};
					const arm = () =>
						new MutationObserver(latch).observe(document.documentElement, {
							subtree: true,
							childList: true,
							characterData: true
						});
					if (document.documentElement) arm();
					else addEventListener('DOMContentLoaded', arm);
				});
				await page.route('**/v1/loom/**', (r) => r.fulfill({ status: 401, body: '{}' }));
				await page.route('**/v1/dashboard/**', (r) => r.fulfill({ status: 401, body: '{}' }));
				await page.goto(E.base);
				await page.locator('[data-landing] h1').waitFor();
				await page.locator('[data-boot]').waitFor({ state: 'detached', timeout: 60_000 });
				await page.locator('[data-landing] a[href="#install"]').click();
				await page.waitForFunction(() => {
					const r = document
						.querySelector('pre[aria-label="install brnrd"]')
						.getBoundingClientRect();
					return r.top >= 0 && r.bottom <= innerHeight;
				});
				const fit = await page.evaluate(() => {
					const box = (el) => el.getBoundingClientRect();
					const line = box(document.querySelector('pre[aria-label="install brnrd"]'));
					const btn = box(document.querySelector('[data-copy-install]'));
					return {
						scrolled: scrollY,
						vh: innerHeight,
						vw: innerWidth,
						lineIn:
							line.top >= 0 &&
							line.bottom <= innerHeight &&
							line.left >= 0 &&
							line.right <= innerWidth,
						btnIn:
							btn.top >= 0 && btn.bottom <= innerHeight && btn.left >= 0 && btn.right <= innerWidth,
						sideways: document.documentElement.scrollWidth - innerWidth,
						lines: (() => {
							const pre = document.querySelector('pre[aria-label="install brnrd"]');
							// Line boxes counted by their tops: a font with a taller strut does not add a line.
							const tops = new Set();
							const walk = document.createTreeWalker(pre, NodeFilter.SHOW_TEXT);
							for (let t = walk.nextNode(); t; t = walk.nextNode()) {
								const range = document.createRange();
								range.selectNodeContents(t);
								for (const r of range.getClientRects())
									if (r.width > 0) tops.add(Math.round(r.top));
							}
							return tops.size;
						})()
					};
				});
				assert.ok(fit.scrolled > 0, 'the link scrolled the page');
				assert.ok(fit.lineIn, 'the install line is inside the viewport');
				assert.ok(fit.btnIn, 'the copy button is inside the viewport');
				assert.equal(fit.sideways, 0, 'nothing scrolls sideways');
				assert.ok(fit.lines <= 2, `the install line wraps over ${fit.lines} lines, at most two`);
				const text = await page.locator('pre[aria-label="install brnrd"]').innerText();
				assert.equal(text.replace(/^\$\s*/, '').trim(), INSTALL);
				// The button is server-rendered before it hydrates: press until the handler is there.
				let seen = false;
				for (let i = 0; i < 40 && !seen; i++) {
					await page.locator('[data-copy-install]').click();
					seen = await page.evaluate(() => window.__installStatus === 'Install command copied');
					if (!seen) await new Promise((r) => setTimeout(r, 200));
				}
				assert.ok(seen, 'the status said "Install command copied" after a press');
				const written =
					engine === 'chromium'
						? await page.evaluate(() => navigator.clipboard.readText())
						: await page.evaluate(() => window.__clip);
				assert.equal(written, INSTALL);
				const h = (await page.locator('[data-copy-install]').boundingBox()).height;
				assert.ok(h >= 44, `copy button is ${h}px high`);
				await ctx.close();
			} finally {
				await E.close();
			}
		});
	}
