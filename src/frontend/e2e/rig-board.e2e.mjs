import { test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

for (const [width, height] of [
	[390, 844],
	[1280, 800]
]) {
	test(`decision and composer survive interruption at ${width}px`, async () => {
		const parts = fixture();
		const inbox = parts['thread/inbox'];
		const ask = inbox.board.calls.find((call) => call.kind === 'ask');
		ask.blocks = 'Pilot brief';
		ask.letter = ask.ref;
		parts['conversation/0'] ??= [];
		const B = await open({
			parts: reindex(parts),
			navigationTimeout: 90_000,
			viewport: { width, height },
			hasTouch: width < 800
		});

		try {
			const { page } = B;
			page.setDefaultTimeout(10_000);
			const current = page.getByRole('button', { name: /Current decision/ });
			if (width < 800) await current.tap();
			else await current.click();

			const review = page.getByRole('region', { name: 'Asks' });
			const heading = review.getByRole('heading', { name: ask.line });
			await heading.waitFor();
			equal(await review.getByText('Holds up · Pilot brief').isVisible(), true);
			equal(await review.getByRole('button', { name: ask.letter }).isVisible(), true);
			equal(await review.getByRole('button', { name: 'the new one' }).isVisible(), true);

			equal(new URL(page.url()).searchParams.get('ask'), ask.wish);
			await page.reload({ timeout: 90_000 });
			await heading.waitFor({ timeout: 60_000 });
			if (width < 800 && process.env.BRNRD_VIEWPORT_SHOTS)
				await page.screenshot({
					path: join(process.env.BRNRD_VIEWPORT_SHOTS, 'rig-board-390-decision.png')
				});
			const editor = page.locator('#say');
			await editor.fill('Keep this draft');
			if (width < 800) {
				await page.evaluate(() => {
					Object.defineProperty(visualViewport, 'height', { configurable: true, value: 480 });
					visualViewport.dispatchEvent(new Event('resize'));
				});
				await page.waitForFunction(() => document.querySelector('.brd').offsetHeight === 480);
				const reachable = await page.locator('.say-expand').evaluate((mark) => {
					const box = mark.getBoundingClientRect();
					const x = box.x + box.width / 2;
					return [-21, 21].every((dx) =>
						[1, 42].every((dy) => document.elementFromPoint(x + dx, box.y + dy) === mark)
					);
				});
				ok(reachable, 'the small expand mark has a 44 px hit area');
				const composer = await page.locator('#compose').boundingBox();
				ok(composer.y + composer.height <= 480);
			}

			const body = 'The pilot sent new evidence.';
			parts['conversation/0'].push({
				id: 's-test-inbx/fresh',
				from: 's-test-inbx',
				to: 'person:ada',
				at: '2099-01-01T10:00:00Z',
				body,
				threads: ['inbox']
			});
			B.loom.set(reindex(parts));
			await page
				.locator('.review-conversation [role=status]')
				.getByText(body, { exact: false })
				.waitFor();
			equal(await editor.inputValue(), 'Keep this draft');
			equal(await editor.evaluate((el) => el === document.activeElement), true);
			equal(await heading.isVisible(), true);

			if (process.env.BRNRD_VIEWPORT_SHOTS)
				await page.screenshot({
					path: join(process.env.BRNRD_VIEWPORT_SHOTS, `rig-board-${width}.png`)
				});
			await page.getByRole('button', { name: 'Conversation', exact: true }).click();
			await page.locator('.conversation-sheet').getByRole('button', { name: 'Back' }).click();
			await heading.waitFor();
			equal(await editor.inputValue(), 'Keep this draft');
			equal(B.errors.length, 0, B.errors.join('\n'));
		} finally {
			await B.close();
		}
	});
}
