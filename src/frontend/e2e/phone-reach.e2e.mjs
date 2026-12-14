// What a phone keeps in reach (his iPhone, 2026-12-14 01:27Z): an opened goal's close from any scroll position, and a
// write box that grows while the keyboard is up. WebKit at 390x844 with touch, through the route he used.
import { webkit } from 'playwright';
import { test } from 'node:test';
import { ok, equal } from 'node:assert/strict';
import { join } from 'node:path';
import { fixture } from './fixture.mjs';
import { open } from './harness.mjs';

const viewport = { width: 390, height: 844 };
const shot = (page, name) =>
	process.env.BRNRD_PHONE_SHOTS &&
	page.screenshot({ path: join(process.env.BRNRD_PHONE_SHOTS, name + '.png') });
const hits = (locator) =>
	locator.evaluate((el) => {
		const r = el.getBoundingClientRect();
		const at = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
		return r.bottom > 0 && r.top < innerHeight && !!at && el.contains(at);
	});
const PNG = Buffer.from(
	'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWQAAAABJRU5ErkJggg==',
	'base64'
);

test('an opened goal closes from any scroll position', async () => {
	const parts = fixture();
	parts.index.goals = [
		{
			id: 'growth',
			stands: 'No pipeline for independent customers yet. '.repeat(120),
			now: 'Pilot outreach',
			next: 'A repeatable route',
			stake: 'Paying users'
		}
	];
	const B = await open({ parts, viewport, browserType: webkit, hasTouch: true });
	try {
		const { page } = B;
		await page.locator('[data-phone-goal="growth"]').tap();
		const sheet = page.locator('[data-sheet="inspector"]');
		await sheet.waitFor();
		await page.waitForTimeout(150);
		await shot(page, 'goal-open');
		const close = page.getByRole('button', { name: 'Close inspector' });
		ok(await hits(close), 'close is in reach when the goal opens');
		await sheet.evaluate((el) => (el.scrollTop = el.scrollHeight));
		await page.waitForTimeout(100);
		ok(await sheet.evaluate((el) => el.scrollTop > 400), 'the goal is long enough to scroll');
		await shot(page, 'goal-scrolled');
		ok(await hits(close), 'close is in reach at the end of the goal');
		await close.tap();
		await sheet.waitFor({ state: 'detached' });
	} finally {
		await B.close();
	}
});

test('back closes an opened goal, the button leaves no entry behind, a reload does not trap', async () => {
	const parts = fixture();
	parts.index.goals = [{ id: 'growth', stands: 'No pipeline yet', now: 'Pilot outreach' }];
	const B = await open({ parts, viewport, browserType: webkit, hasTouch: true });
	try {
		const { page } = B;
		const sheet = page.locator('[data-sheet="inspector"]');
		const at = () => page.evaluate(() => history.state?.['sveltekit:history']);
		const before = await at();
		await page.locator('[data-phone-goal="growth"]').tap();
		await sheet.waitFor();
		// The system edge swipe and a back button both arrive as a history step.
		await page.evaluate(() => history.back());
		await sheet.waitFor({ state: 'detached' });
		ok(await page.locator('#overview').isVisible(), 'back stays on the board');
		equal(await at(), before, 'back returns to where the goal was opened');
		await page.locator('[data-phone-goal="growth"]').tap();
		await sheet.waitFor();
		await page.getByRole('button', { name: 'Close inspector' }).tap();
		await sheet.waitFor({ state: 'detached' });
		await page.waitForTimeout(200);
		equal(await at(), before, 'closing by the button leaves no entry behind');
		await page.locator('[data-phone-goal="growth"]').tap();
		await sheet.waitFor();
		await page.reload();
		await page.locator('#overview').waitFor();
		await page.waitForTimeout(300);
		if (await sheet.isVisible()) {
			await page.evaluate(() => history.back());
			await sheet.waitFor({ state: 'detached' });
		}
		ok(
			await page.locator('#overview').isVisible(),
			'after a reload one back at most leaves the goal'
		);
		ok(!(await sheet.isVisible()), 'and the goal stays closed');
	} finally {
		await B.close();
	}
});

test('the write box grows while the keyboard is up, and the page stays put', async () => {
	const B = await open({ viewport, browserType: webkit, hasTouch: true });
	try {
		const { page } = B;
		await page.locator('#say').waitFor();
		await page.locator('input[type=file]').setInputFiles([
			{ name: 'one.png', mimeType: 'image/png', buffer: PNG },
			{ name: 'two.png', mimeType: 'image/png', buffer: PNG }
		]);
		await page.locator('.attached img').nth(1).waitFor();
		// His phone with the keyboard up: 382 px visible under the status bar (his picture, 2026-12-14 01:27Z).
		await page.evaluate(() => {
			Object.defineProperties(visualViewport, {
				height: { configurable: true, value: 382 },
				offsetTop: { configurable: true, value: 0 }
			});
			visualViewport.dispatchEvent(new Event('resize'));
		});
		await page.locator('#say').tap();
		await page
			.locator('#say')
			.fill(
				'He tapped a goal, and to go back he had to scroll all the way to the top; there is apparently no other way. '.repeat(
					3
				)
			);
		await page.waitForTimeout(150);
		await shot(page, 'box-typing');
		const m = await page.evaluate(() => {
			const box = document.querySelector('#say');
			const form = document.querySelector('#compose:not([hidden])') ?? box.closest('form');
			return {
				box: box.getBoundingClientRect().height,
				inside: box.scrollHeight > box.clientHeight,
				formBottom: form.getBoundingClientRect().bottom,
				scroll: scrollY
			};
		});
		if (process.env.BRNRD_PHONE_SHOTS) console.log(JSON.stringify(m));
		ok(m.box >= 110, `the box grows past four lines with the keyboard up (${m.box}px)`);
		ok(m.box <= 382 / 2 + 1, `the box stays within half the visible height (${m.box}px)`);
		ok(m.inside, 'a longer text scrolls inside the box');
		ok(
			m.formBottom <= 382,
			`the write box and its buttons stay above the keyboard (${m.formBottom})`
		);
		equal(m.scroll, 0, 'the page behind does not scroll');
		ok(await hits(page.locator('#compose .send')), 'send takes a tap');
	} finally {
		await B.close();
	}
});
