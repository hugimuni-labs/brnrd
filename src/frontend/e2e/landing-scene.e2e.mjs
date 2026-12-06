import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';

let harness;
before(async () => (harness = await open()));
after(() => harness?.close());

const canvas = 'canvas[data-landing-scene]';
const hero = '[data-landing] section[aria-label="what brnrd delivers"]';

async function landing(t, { optOut = false, reducedMotion = 'no-preference', webgl = true } = {}) {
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
	await page.goto(new URL(optOut ? '?scene=0' : '/', harness.base).href);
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

test('the anonymous landing renders a real WebGL frame behind the hero', async (t) => {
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
	['opted out landing', { optOut: true }, 0],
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

test('the playground loads settings from its hash and can export and restore them', async (t) => {
	const page = await harness.browser.newPage({ viewport: { width: 900, height: 650 } });
	t.after(() => page.close());
	await page.goto(new URL('/landing-playground#session=0.25&copy=false&real=0', harness.base).href);
	await page.getByText('Scene playground', { exact: true }).waitFor();
	assert.equal(await page.locator('meta[name=robots]').getAttribute('content'), 'noindex,nofollow');
	assert.equal(await page.getByRole('heading').count(), 0);
	await page.getByText('Show settings as text', { exact: true }).click();
	const settings = page.getByRole('textbox', { name: 'Scene settings JSON' });
	const values = JSON.parse(await settings.inputValue());
	assert.equal(values.session, 0.25);
	assert.equal(values.real, 0);
	assert.equal(values.slabs, 96);
	assert.equal(values.body, 'iris');
	await settings.fill(JSON.stringify({ session: 0.657, copy: true, real: 2.29 }));
	await page.getByRole('button', { name: 'Load settings' }).click();
	await page.getByRole('heading', { name: /Keep Claude Code/ }).waitFor();
	assert.equal(new URL(page.url()).hash, '');
});
