import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';

for (const [engine, browserType] of [
	['chromium', chromium],
	['webkit', webkit]
]) {
	let harness;
	before(async () => {
		harness = await open({ browserType, path: '/landing', ready: '.weaver h1' });
	});
	after(() => harness?.close());

	test(`${engine}: the iPhone app landing hides pricing`, async (t) => {
		const page = await harness.browser.newPage();
		t.after(() => page.context().close());
		await page.addInitScript(() => {
			window.brnrdApp = { settings() {} };
		});
		await page.goto(new URL('/landing', harness.base).href);
		await page.locator('.pips .on').waitFor({ state: 'attached' });
		assert.equal(await page.locator('a[href="/pricing"]').count(), 0);
		assert.equal(await page.getByRole('link', { name: 'sign in', exact: true }).count(), 1);
	});

	for (const [width, height] of [
		[1440, 900],
		[390, 844]
	]) {
		test(`${engine}: the landing settles with its closing note and footer in view at ${width}×${height}`, async (t) => {
			const page = await harness.browser.newPage({
				viewport: { width, height },
				isMobile: width === 390,
				hasTouch: width === 390,
				reducedMotion: 'no-preference'
			});
			t.after(() => page.context().close());
			await page.goto(new URL('/landing', harness.base).href);
			await page.locator('.pips .on').waitFor({ state: 'attached' });
			if (width === 390) {
				assert.deepEqual(
					await page.evaluate(() => {
						const style = getComputedStyle(document.scrollingElement);
						const wheel = new WheelEvent('wheel', {
							deltaMode: WheelEvent.DOM_DELTA_LINE,
							deltaY: 3,
							cancelable: true
						});
						window.dispatchEvent(wheel);
						return [
							style.scrollSnapType,
							Math.round(parseFloat(style.scrollPaddingTop)),
							wheel.defaultPrevented
						];
					}),
					['y mandatory', 464, false]
				);
			}
			await page.evaluate(async () => {
				await document.fonts.ready;
				window.scrollTo(0, document.documentElement.scrollHeight);
				let lastY = scrollY;
				let lastChange = performance.now();
				await new Promise((resolve) => {
					function frame(now) {
						if (scrollY !== lastY) {
							lastY = scrollY;
							lastChange = now;
						}
						if (now - lastChange >= 150) resolve();
						else requestAnimationFrame(frame);
					}
					requestAnimationFrame(frame);
				});
			});
			for (const target of [
				page.locator('#install .note'),
				page.getByRole('link', { name: 'Privacy', exact: true })
			]) {
				assert.ok(
					await target.evaluate((element) => {
						const { top, bottom } = element.getBoundingClientRect();
						return top >= 0 && bottom <= innerHeight;
					}),
					await target.textContent()
				);
			}
			if (width === 390) {
				assert.ok(await page.locator('#cp1').evaluate((button) => button.offsetHeight >= 44));
			}
		});
	}

	for (const [width, height] of [
		[390, 844],
		[390, 664],
		[360, 620],
		[375, 553]
	]) {
		test(`${engine}: the first weaver panel fits ${width}×${height} before and after three asks`, async (t) => {
			const page = await harness.browser.newPage({
				viewport: { width, height },
				isMobile: true,
				hasTouch: true,
				reducedMotion: 'reduce'
			});
			t.after(() => page.context().close());
			await page.goto(new URL('/landing?wait=600', harness.base).href);
			await page.locator('.pips .on').waitFor({ state: 'attached' });
			const fit = async () => {
				assert.ok((await page.evaluate(() => scrollY)) <= 1);
				const overflow = await page
					.locator('#b1')
					.evaluate((panel) =>
						[panel, ...panel.querySelectorAll('h1, p, form, .chips, .next')]
							.filter((el) => el.getBoundingClientRect().bottom > window.innerHeight + 0.5)
							.map((el) => [el.textContent, el.getBoundingClientRect().bottom])
					);
				assert.deepEqual(overflow, []);
			};
			await fit();
			for (const [index, job] of [
				'Write the brief',
				'Check the fixtures',
				'Read the review'
			].entries()) {
				await page.getByRole('textbox', { name: 'Your ask' }).fill(job);
				await page
					.getByRole('button', { name: index ? 'Ask too' : 'Ask', exact: true })
					.click({ force: true });
				await page.getByRole('status').filter({ hasText: job }).waitFor();
			}
			await fit();
			assert.equal(await page.locator('.weaver .hand').count(), 0);
			assert.equal(
				await page.evaluate(() => JSON.parse(localStorage.getItem('brnrd.firstAsk')).body),
				'Write the brief'
			);
			assert.equal(
				await page.getByRole('link', { name: 'sign in', exact: true }).getAttribute('href'),
				'/login'
			);
			assert.equal(
				await page.getByRole('link', { name: 'pricing', exact: true }).getAttribute('href'),
				'/pricing'
			);
			await page.getByRole('link', { name: 'install', exact: true }).click();
			assert.match(page.url(), /#install$/);
			const code = page.locator('#cmd');
			assert.equal(await code.textContent(), 'curl -fsSL https://brnrd.dev/install | sh');
			assert.ok(await code.evaluate((el) => el.getBoundingClientRect().bottom <= innerHeight));
			assert.match(
				await page.locator('#b3').innerText(),
				/You switch that on once; it is off until you do\./
			);
		});
	}

	test(`${engine}: desktop snap, keys and wheel reach the landing footer`, async (t) => {
		const page = await harness.browser.newPage({ viewport: { width: 1440, height: 900 } });
		t.after(() => page.context().close());
		await page.goto(new URL('/landing', harness.base).href);
		await page.locator('.pips .on').waitFor({ state: 'attached' });
		assert.equal(await page.evaluate(() => scrollY), 0);
		assert.deepEqual(
			await page.evaluate(() => ({
				type: getComputedStyle(document.scrollingElement).scrollSnapType,
				points: [...document.querySelectorAll('.weaver .beat')].map((beat) => {
					const style = getComputedStyle(beat);
					return [style.scrollSnapAlign, style.scrollSnapStop];
				})
			})),
			{ type: 'y mandatory', points: Array.from({ length: 4 }, () => ['start', 'always']) }
		);
		const intro = await page.locator('#n1').innerText();
		const atBeat = (id) =>
			page.waitForFunction(
				(id) => Math.abs(document.getElementById(id).getBoundingClientRect().top) <= 1,
				id,
				{ timeout: 5000 }
			);
		const resetScroll = () =>
			page.evaluate(async () => {
				await new Promise((resolve) => {
					document.addEventListener('scrollend', resolve, { once: true });
					window.scrollTo({ top: 0, behavior: 'instant' });
				});
			});
		await page.keyboard.press('ArrowDown');
		await atBeat('b3');
		await page.keyboard.press('Space');
		await atBeat('b5');
		await resetScroll();
		for (let press = 0; press < 4; press++) {
			await page.keyboard.press('ArrowDown');
		}
		await page.waitForFunction(() => {
			const beat = document.getElementById('install').getBoundingClientRect();
			const scroller = document.scrollingElement;
			return (
				beat.top <= 1 &&
				beat.bottom > 0 &&
				Math.abs(scrollY - (scroller.scrollHeight - scroller.clientHeight)) <= 1
			);
		});
		await resetScroll();
		const privacy = page.getByRole('link', { name: 'Privacy', exact: true });
		await page.mouse.move(720, 450);
		for (let tick = 0; tick < 40; tick++) {
			await page.mouse.wheel(0, 120);
			await new Promise((resolve) => setTimeout(resolve, 120));
		}
		const top = await page.evaluate(() => scrollY);
		const bounds = await privacy.boundingBox();
		assert.ok(
			bounds && bounds.y >= 0 && bounds.y + bounds.height <= 900,
			`Privacy should be in view after wheeling from the top (scrollY=${top})`
		);
		assert.match(intro, /Codex\. This page is a demo\./);
	});
}
