import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';

let harness;
before(async () => (harness = await open()));
after(() => harness?.close());

const canvas = 'canvas[data-landing-scene]';
const hero = '[data-landing] section[aria-label="what brnrd delivers"]';

async function landing(t, { flag = true, reducedMotion = 'no-preference', webgl = true } = {}) {
	const context = await harness.browser.newContext({
		viewport: { width: 1440, height: 900 },
		reducedMotion
	});
	t.after(() => context.close());
	const page = await context.newPage();
	const errors = [];
	const requests = [];
	page.on('pageerror', (error) => errors.push(error.message));
	page.on('console', (message) => {
		if (message.type() !== 'error') return;
		const { url } = message.location();
		// Chromium reports the intentional sign-out response as a console error.
		if (url.endsWith('/v1/loom/index') && message.text().includes('401')) return;
		errors.push(message.text());
	});
	page.on('request', (request) => requests.push(new URL(request.url()).pathname));
	await page.addInitScript((webgl) => {
		const getContext = HTMLCanvasElement.prototype.getContext;
		window.sceneContexts = 0;
		window.sceneDraws = 0;
		HTMLCanvasElement.prototype.getContext = function (type, ...args) {
			if (!type.startsWith('webgl')) return getContext.call(this, type, ...args);
			window.sceneContexts++;
			window.sceneStartedUnderIntro = Boolean(
				document.querySelector('[data-boot], [data-landing] h1[aria-label]')
			);
			if (!webgl) return null;
			const context = getContext.call(this, type, ...args);
			if (context) {
				const draw = context.drawElements;
				context.drawElements = (...args) => {
					draw.apply(context, args);
					window.sceneDraws++;
				};
			}
			return context;
		};
	}, webgl);
	await page.route('**/v1/loom/index', (route) => route.fulfill({ status: 401, body: '{}' }));
	await page.route('**/v1/site', (route) =>
		route.fulfill({ json: { deployment: 'cloud', tree: null, features: [] } })
	);
	await page.route('**/v1/stats/support', (route) => route.fulfill({ json: {} }));
	const anonymous = page.waitForRequest('**/v1/stats/support');
	await page.goto(new URL(flag ? '?scene=1' : '/', harness.base).href);
	await anonymous;
	await page.locator('[data-boot]').waitFor({ state: 'detached' });
	await page.waitForFunction(
		(selector) =>
			document.querySelector(selector)?.textContent.trim() ===
			'Keep Claude Code or Codex working while you are away.',
		`${hero} h1`
	);
	await page.evaluate(
		() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
	);
	return { page, errors, requests };
}

test('the flag renders a real WebGL frame behind the hero', async (t) => {
	const { page, errors } = await landing(t);
	await page.locator(canvas).waitFor();
	assert.ok(await page.evaluate(() => window.sceneDraws > 0));
	assert.equal(await page.evaluate(() => window.sceneStartedUnderIntro), false);
	await page.locator(hero).getByRole('button', { name: 'copy' }).click();
	assert.deepEqual(errors, []);
	await page.emulateMedia({ reducedMotion: 'reduce' });
	await page.locator(canvas).waitFor({ state: 'detached' });
	assert.equal(await page.locator(hero).count(), 1);
});

for (const [name, options, contexts] of [
	['default landing', { flag: false }, 0],
	['reduced motion', { reducedMotion: 'reduce' }, 0],
	['unavailable WebGL', { webgl: false }, 2]
]) {
	test(`${name} never imports the scene`, async (t) => {
		const { page, requests } = await landing(t, options);
		if (contexts)
			await page.waitForFunction((expected) => window.sceneContexts === expected, contexts);
		assert.equal(await page.locator(canvas).count(), 0);
		assert.equal(await page.evaluate(() => window.sceneContexts), contexts);
		assert.ok(!requests.some((path) => path.endsWith('/landingScene/attachScene.ts')));
	});
}
