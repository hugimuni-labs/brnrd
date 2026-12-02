// The signed-out landing on a phone (threads/landing-phone in brnrd-self): at 390x844 the h1's type-reveal ends on
// the headline even when frames stop arriving, and the install line shows through `| sh` without a hidden scroll.
import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';

const HEADLINE = 'Message it the work. Come back to a result you can check.';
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

// What the round-4 shell did: the reveal draws its first frame, then rAF never fires again. Every frame requested
// once the h1 holds its per-character cells is dropped after the first, so only the timer fallback can settle it.
function starveFramesAfterTheFirstDraw() {
	const raf = window.requestAnimationFrame.bind(window);
	let drawn = 0;
	window.requestAnimationFrame = (cb) => {
		const building = document.querySelector('[data-landing] h1 span');
		if (building && drawn++ >= 1) return 0;
		return raf(cb);
	};
}

test('the h1 ends on the headline even when frames stop after the first draw', async () => {
	const { ctx, page } = await landing({}, starveFramesAfterTheFirstDraw);
	await page.waitForFunction(() => document.querySelector('[data-landing] h1 span'), null, {
		polling: 100,
		timeout: 10_000
	});
	await page.waitForFunction(
		(want) => document.querySelector('[data-landing] h1').textContent.trim() === want,
		HEADLINE,
		// Interval polling: waitForFunction's default polls on rAF, which this test starves.
		{ polling: 100, timeout: 10_000 }
	);
	assert.equal(await page.locator('[data-landing] h1 span').count(), 0, 'no cell scaffolding left');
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
	assert.equal(lines.length, 2, 'the hero line and the install section line');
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
		test(`${engine}: the install line and its copy button sit in the first ${name} viewport`, async () => {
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
				await page.route('**/v1/loom/**', (r) => r.fulfill({ status: 401, body: '{}' }));
				await page.route('**/v1/dashboard/**', (r) => r.fulfill({ status: 401, body: '{}' }));
				await page.goto(E.base);
				await page.locator('[data-landing] h1').waitFor();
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
							const cs = getComputedStyle(pre);
							const pad = [
								'paddingTop',
								'paddingBottom',
								'borderTopWidth',
								'borderBottomWidth'
							].reduce((n, k) => n + parseFloat(cs[k]), 0);
							return (pre.getBoundingClientRect().height - pad) / parseFloat(cs.lineHeight);
						})()
					};
				});
				assert.equal(fit.scrolled, 0);
				assert.ok(fit.lineIn, 'the install line is inside the first viewport');
				assert.ok(fit.btnIn, 'the copy button is inside the first viewport');
				assert.equal(fit.sideways, 0, 'nothing scrolls sideways');
				assert.ok(fit.lines <= 2.05, `the install line wraps over ${fit.lines} lines, at most two`);
				const text = await page.locator('pre[aria-label="install brnrd"]').innerText();
				assert.equal(text.replace(/^\$\s*/, '').trim(), INSTALL);
				// The button is server-rendered before it hydrates: press until the handler is there.
				const copied = page.getByRole('status').getByText('Install command copied');
				for (let i = 0; i < 60 && !((await copied.isVisible()) || (await copied.count())); i++) {
					await page.locator('[data-copy-install]').click();
					await page.waitForTimeout(300);
				}
				const written = () =>
					engine === 'chromium'
						? page.evaluate(() => navigator.clipboard.readText())
						: page.evaluate(() => window.__clip);
				await copied.waitFor({ state: 'attached' });
				assert.equal(await written(), INSTALL);
				assert.equal(await page.getByRole('status').innerText(), 'Install command copied');
				const h = (await page.locator('[data-copy-install]').boundingBox()).height;
				assert.ok(h >= 44, `copy button is ${h}px high`);
				await ctx.close();
			} finally {
				await E.close();
			}
		});
	}
