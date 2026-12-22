import { test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

async function expectMenuItemsReachable(menu) {
	const entries = menu.getByRole('menuitem');
	assert.ok((await entries.count()) > 1);
	for (const item of [entries.first(), entries.last()]) {
		assert.ok(
			await item.evaluate((element) => {
				const box = element.getBoundingClientRect();
				return element.contains(
					document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)
				);
			}),
			`menu item is clipped or covered: ${await item.innerText()}`
		);
	}
}

test('the body menu opens at its trigger, rounds fuel, and dismisses without closing the thread', async () => {
	const parts = fixture();
	parts.index.bodies = { choices: ['claude/opus', 'codex/gpt-6.2-sol'] };
	parts.index.fuel[0].gauges[1].left_pct = 48.290079832077026;
	reindex(parts);
	const board = await open({ parts, opened: 'bravo', viewport: { width: 1877, height: 825 } });
	try {
		const { page } = board;
		const pill = page.getByRole('button', { name: 'Change the body on bravo' });
		const menu = page.getByRole('menu', { name: 'Switch the body on bravo' });
		const row = page.locator('[data-column="bravo"] .thread-status');
		const dash = await row.locator('.pulse').boundingBox();
		const name = await pill.boundingBox();
		const status = await row.locator('.say').boundingBox();
		assert.ok(dash.x < name.x && name.x + name.width <= status.x);
		assert.equal(
			await row.locator('.say').evaluate((element) => {
				const range = document.createRange();
				range.selectNodeContents(element);
				return range.getClientRects().length;
			}),
			1
		);
		await pill.click();
		assert.match(await menu.innerText(), /week 48% left/);
		await expectMenuItemsReachable(menu);
		assert.ok(Math.abs((await pill.boundingBox()).x - (await menu.boundingBox()).x) <= 1);
		await page.keyboard.press('Escape');
		await menu.waitFor({ state: 'hidden' });
		assert.ok(await page.locator('[data-column="bravo"]').isVisible());
		await pill.click();
		await page.locator('[data-column="bravo"] h2 .name').click();
		await menu.waitFor({ state: 'hidden' });
	} finally {
		await board.close();
	}
});

test('the inbox heading and slash completion share the body catalog', async () => {
	const parts = fixture();
	parts.index.bodies = {
		commands: ['/molt', '/wake'],
		choices: ['claude/opus', 'codex/gpt-6.2-sol']
	};
	reindex(parts);
	const board = await open({ parts, viewport: { width: 1877, height: 825 } });
	try {
		const { page } = board;
		const pill = page.getByRole('button', { name: 'Change the body on inbox' });
		assert.match(await pill.innerText(), /Claude Opus · version unknown/);
		await pill.click();
		const menu = page.getByRole('menu', { name: 'Switch the body on inbox' });
		await expectMenuItemsReachable(menu);
		const choices = await menu
			.getByRole('menuitem')
			.evaluateAll((items) => items.map((item) => item.dataset.choice));
		assert.deepEqual(choices, parts.index.bodies.choices);
		await page.keyboard.press('Escape');
		const box = page.locator('#say');
		await box.fill('/molt ');
		await page.getByRole('option').first().waitFor();
		assert.deepEqual(
			await page.getByRole('option').allTextContents(),
			choices.map((choice) => '/molt ' + choice)
		);
		await pill.click();
		const sent = page.waitForRequest(
			(request) => request.method() === 'POST' && request.url().endsWith('/v1/loom/letters')
		);
		await menu.locator('[data-choice="claude/opus"]').click();
		const { body, thread } = (await sent).postDataJSON();
		assert.deepEqual({ body, thread }, { body: '/wake claude/opus', thread: 'inbox' });
	} finally {
		await board.close();
	}
});

for (const width of [390, 1877]) {
	test(`the thread control and composer share one pressed state at ${width}px`, async () => {
		const parts = fixture();
		parts.index.bodies = { choices: ['claude/opus', 'codex/gpt-6.2-sol'] };
		const board = await open({ parts: reindex(parts), viewport: { width, height: 825 } });
		try {
			const { page } = board;
			for (const [mode, release] of [
				['light', 'toggle'],
				['dark', 'box']
			]) {
				await page.emulateMedia({ colorScheme: mode });
				await board.show('bravo', { unfold: false });
				if (width === 390 && mode === 'light') {
					await page.getByRole('button', { name: 'Change the body on bravo' }).click();
					await expectMenuItemsReachable(
						page.getByRole('menu', { name: 'Switch the body on bravo' })
					);
					await page.keyboard.press('Escape');
				}
				const control = page.getByRole('button', { name: 'Write to this thread' });
				const background = () => control.evaluate((item) => getComputedStyle(item).backgroundColor);
				const unpressed = await background();
				await control.click();
				await page.locator('#compose[data-about="bravo"]').waitFor();
				assert.equal(await control.getAttribute('aria-pressed'), 'true');
				assert.notEqual(await background(), unpressed);
				if (release === 'toggle') await control.click();
				else await page.getByRole('button', { name: 'Drop what this is about' }).click();
				await page.locator('#compose:not([data-about])').waitFor();
				assert.equal(await control.getAttribute('aria-pressed'), 'false');
				await page.getByPlaceholder('write to brnrd…').fill('Released through ' + release);
				const sent = page.waitForRequest(
					(request) => request.method() === 'POST' && request.url().endsWith('/v1/loom/letters')
				);
				await page.locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
				assert.equal((await sent).postDataJSON().thread, undefined);
				await page.waitForFunction(() => document.querySelector('#say')?.value === '');
				if (width === 390) {
					const inbox = page.locator('[data-sheet="conversation"]');
					const trigger = inbox.getByRole('button', { name: 'Change the body on inbox' });
					await trigger.click();
					const menu = inbox.getByRole('menu', { name: 'Switch the body on inbox' });
					await menu.waitFor();
					await expectMenuItemsReachable(menu);
					const pos = await menu.boundingBox();
					const composer = await inbox.locator('#compose').boundingBox();
					assert.ok(pos.x >= 0 && pos.x + pos.width <= width);
					assert.ok(pos.y >= (await trigger.boundingBox()).y && pos.y + pos.height < composer.y);
					await page.keyboard.press('Escape');
				}
			}
		} finally {
			await board.close();
		}
	});
}
