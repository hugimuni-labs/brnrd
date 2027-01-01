import { test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

for (const browserType of [chromium, webkit]) {
	test(
		browserType.name() +
			' keeps the Desk recipient through offline send, reconnect and explicit retry',
		async (t) => {
			const parts = fixture();
			parts.index.desk_projects = [];
			const { page, errors, close } = await open({
				parts: reindex(parts),
				browserType,
				viewport: { width: 375, height: 812 },
				ready: '.brd:not([data-partial]) .desk5 .shelf'
			});
			t.after(close);
			page.setDefaultTimeout(8000);
			const choose = async (id) => {
				await page.getByRole('button', { name: 'Change', exact: true }).click();
				await page.getByLabel('Choose recipient').selectOption(id);
			};
			const editor = page.locator('#say');
			const openChat = async () => {
				await page.locator('.desk5').waitFor();
				if (!(await editor.isVisible()))
					await page.getByRole('button', { name: 'Chat', exact: true }).click();
				await editor.waitFor();
			};
			await openChat();
			await editor.fill('A new thought');
			await choose('charlie');
			equal(await editor.inputValue(), '');
			await editor.fill('Progress on the parser?');
			await page.reload();
			await openChat();
			equal(await editor.inputValue(), 'Progress on the parser?');
			await page.getByText('To charlie', { exact: true }).waitFor();
			await choose('inbox');
			equal(await editor.inputValue(), 'A new thought');
			await choose('charlie');
			equal(await editor.inputValue(), 'Progress on the parser?');
			const presses = [];
			await page.context().setOffline(true);
			await page.locator('#compose .send').click();
			const queued = page.locator('.outbox-message').filter({ hasText: 'Progress on the parser?' });
			await queued.waitFor();
			await choose('inbox');
			equal(await editor.inputValue(), 'A new thought');
			await page.route('**/v1/loom/letters', async (route) => {
				const req = route.request();
				presses.push({ ...req.postDataJSON(), at: req.headers()['x-pressed-at'] });
				await route.fulfill(
					presses.length === 1
						? { status: 409, json: { error: 'thread unavailable' } }
						: { json: { id: 'letter:accepted', thread: 'charlie' } }
				);
			});
			await page.context().setOffline(false);
			await queued.getByRole('button', { name: 'Retry' }).click();
			await queued.waitFor({ state: 'detached' });
			equal(presses.length, 2);
			deepEqual(presses[1], presses[0]);
			const [first] = presses;
			equal(first.thread, 'charlie');
			equal(first.body, 'Progress on the parser?');
			ok(first.from_draft && first.at);
			deepEqual(first.desk, {});
			equal(first.wish, undefined);
			equal(first.verdict, undefined);
			equal(await editor.inputValue(), 'A new thought');
			deepEqual(errors, []);
		}
	);
}
