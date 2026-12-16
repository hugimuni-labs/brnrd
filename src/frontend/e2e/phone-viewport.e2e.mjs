import { webkit } from 'playwright';
import { test } from 'node:test';
import { ok, equal } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';

const viewport = { width: 375, height: 812 };
// The app runs on brnrd.dev: its settings open from the top row's account, which only a cloud board shows.
const site = { deployment: 'cloud', tree: null, features: ['account', 'consent'] };
const capture = async (page, name) => {
	if (process.env.BRNRD_VIEWPORT_SHOTS)
		await page.screenshot({ path: join(process.env.BRNRD_VIEWPORT_SHOTS, name + '.png') });
};
const measure = (page) =>
	page.evaluate(() => {
		const rect = (selector) => {
			const e = document.querySelector(selector);
			const r = e.getBoundingClientRect();
			return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom, right: r.right };
		};
		return {
			board: rect('.brd'),
			header: rect('.brd > header'),
			form: rect('#compose'),
			send: rect('#compose .send'),
			box: rect('#say'),
			account: rect('#account'),
			nav: rect('.phone-places'),
			scroll: scrollY,
			docHeight: document.documentElement.scrollHeight,
			vvHeight: visualViewport.height,
			bodyHeight: document.body.getBoundingClientRect().height,
			rootHeight: document.documentElement.getBoundingClientRect().height
		};
	});
test('phone composer, app tabs and keyboard keep the board inside the visible viewport', async () => {
	const B = await open({ viewport, browserType: webkit, site });
	try {
		const page = B.page;
		// Use the app's public bridge, including its Settings behind account, on a fresh page.
		await page.addInitScript(() => {
			window.brnrdApp = {
				settings: () => {
					window.settingsOpened = true;
				}
			};
		});
		await page.reload();
		await page.locator('button#account').waitFor();
		B.loom.counts({ yours: 45, work: 5, made: 3 });
		await page.locator('[data-phone-place="work"] .new').waitFor();
		await page.locator('#say').fill('Kept for later');
		await page.getByRole('button', { name: 'Stash this message', exact: true }).click();
		await page.locator('.phone-feed').click({ position: { x: 10, y: 10 } });
		await page.getByRole('button', { name: '1 draft', exact: true }).waitFor();
		await capture(page, 'idle');
		const idle = await measure(page);
		await page.locator('#account').click();
		equal(await page.evaluate(() => window.settingsOpened), true, 'Settings remains usable');
		await page.locator('#say').fill('A long phone message with a picture attached. '.repeat(15));
		await page.locator('input[type=file]').setInputFiles({
			name: 'picture.png',
			mimeType: 'image/png',
			buffer: Buffer.from(
				'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWQAAAABJRU5ErkJggg==',
				'base64'
			)
		});
		await page.locator('.attached img').waitFor();
		await capture(page, 'typing');
		const typing = await measure(page);
		// A desktop WebKit has no iOS keyboard: emulate its resize/scroll signals separately from layout viewport.
		await page.evaluate(() => {
			const vv = visualViewport;
			Object.defineProperties(vv, {
				height: { configurable: true, value: 440 },
				offsetTop: { configurable: true, value: 80 }
			});
			vv.dispatchEvent(new Event('resize'));
			vv.dispatchEvent(new Event('scroll'));
			window.scrollTo(0, 120);
		});
		await page.waitForTimeout(100);
		await capture(page, 'keyboard');
		const keyboard = await measure(page);
		if (process.env.BRNRD_VIEWPORT_SHOTS) console.log(JSON.stringify({ idle, typing, keyboard }));
		ok(idle.send.x > 250, 'idle send stays at the right');
		ok(typing.send.x > 250, 'typing send stays at the right');
		equal(typing.send.x, idle.send.x, 'send has one horizontal position');

		ok(idle.account.right <= 375, 'account, the door to Settings, fits entirely');
		ok(idle.form.bottom >= idle.board.bottom - 1, 'no empty band below composer');
		equal(keyboard.scroll, 0, 'document cannot scroll');
		equal(keyboard.bodyHeight, 440, 'body ends at the visual viewport, not behind the keyboard');
		equal(keyboard.rootHeight, 440, 'root ends at the visual viewport');
		equal(keyboard.header.y, 80, 'header follows visible viewport top');
		equal(keyboard.board.height, 440, 'board follows keyboard height');
		ok(keyboard.form.bottom <= 520, 'composer clears keyboard');
		ok(
			await page.locator('#compose .send').evaluate((button) => {
				const r = button.getBoundingClientRect();
				return button.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
			}),
			'send is hit-testable above the keyboard, including below the root box when panned'
		);

		const swipes = await page.evaluate(() => {
			const box = document.querySelector('#say');
			const swipe = (target, dy, dx = 0, fingers = 1) => {
				const fire = (type, x, y) => {
					const event = new Event(type, { bubbles: true, cancelable: true, composed: true });
					Object.defineProperty(event, 'touches', {
						value: Array.from({ length: fingers }, () => ({ clientX: x, clientY: y }))
					});
					target.dispatchEvent(event);
					return event.defaultPrevented;
				};
				fire('touchstart', 100, 100);
				return fire('touchmove', 100 + dx, 100 + dy);
			};
			box.scrollTop = 0;
			const top = swipe(box, 30);
			const inside = swipe(box, -30);
			box.scrollTop = box.scrollHeight;
			return {
				overflows: box.scrollHeight > box.clientHeight,
				top,
				inside,
				bottom: swipe(box, -30),
				background: swipe(document.querySelector('.brd > header'), 30),
				horizontal: swipe(box, 2, 30),
				pinch: swipe(box, 30, 0, 2)
			};
		});
		ok(swipes.overflows, 'the real editor has scrollable content');
		equal(swipes.top, true, 'editor top cannot hand a downward swipe to the document');
		equal(swipes.inside, false, 'editor can scroll through its text');
		equal(swipes.bottom, true, 'editor bottom cannot hand an upward swipe to the document');
		equal(swipes.background, true, 'a swipe outside a scroll pane cannot pan the document');
		equal(swipes.horizontal, false, 'horizontal gestures remain available');
		equal(swipes.pinch, false, 'pinch zoom remains available');
		// A shorter keyboard viewport still leaves the send row and picture usable.
		await page.evaluate(() => {
			Object.defineProperty(visualViewport, 'height', { configurable: true, value: 360 });
			visualViewport.dispatchEvent(new Event('resize'));
		});
		await page.waitForTimeout(100);
		const short = await measure(page);
		ok(short.form.bottom <= 440, 'controls fit a shorter keyboard viewport');
		ok(short.box.height >= 46, 'the editor keeps a usable line');
		await page.locator('.attached button').click();
		await page.evaluate(() => {
			delete visualViewport.height;
			delete visualViewport.offsetTop;
			visualViewport.dispatchEvent(new Event('resize'));
		});
		await page.waitForTimeout(100);
		equal((await measure(page)).board.height, 812, 'keyboard dismissal restores the full board');
		await page.setViewportSize({ width: 320, height: 812 });
		await page.waitForTimeout(100);
		const tabs = await page.locator('.phone-places button').evaluateAll((buttons) =>
			buttons.map((b) => {
				const r = b.getBoundingClientRect();
				return { left: r.left, right: r.right };
			})
		);
		ok(
			tabs.every((r) => r.left >= 0 && r.right <= 320),
			'all tabs fit at 320px, wrapping deliberately'
		);
		await page.setViewportSize({ width: 1200, height: 900 });
		await page.waitForTimeout(100);
		equal(
			await page.evaluate(() => document.documentElement.classList.contains('phone-board')),
			false,
			'desktop releases document lock'
		);
		equal(B.errors.length, 0, B.errors.join('\n'));
	} finally {
		await B.close();
	}
});
