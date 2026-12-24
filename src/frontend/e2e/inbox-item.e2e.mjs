import { test } from 'node:test';
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const judge = 'w-bravo0000000';
const ask = 'w-charlie0000000';
const delivery = 'd-inbox-fixture';

function inboxFixture() {
	const parts = fixture();
	const inbox = parts['thread/inbox'];
	for (const name of ['bravo', 'charlie']) {
		const part = parts['thread/' + name];
		const wish = part.wishes.shift();
		wish.thread = 'inbox';
		inbox.wishes.push(wish);
		part.opened_for = [];
		part.letters = [];
	}
	const wish = inbox.wishes.find((w) => w.wish === judge);
	wish.results[0].delivery_id = delivery;
	inbox.board.calls.find((c) => c.wish === judge).delivery_id = delivery;
	return reindex(parts);
}

for (const width of [1440, 390]) {
	test(`Main conversation items open in its thread block at ${width}px`, async (t) => {
		const board = await open({ parts: inboxFixture(), viewport: { width, height: 844 } });
		try {
			const { page } = board;
			for (const [label, wish, button, target] of [
				['judge card', judge, null, `[data-item="${delivery}"]`],
				['letter link', judge, /^letter /, '[data-letter="letter:mine:101"]'],
				['wish link', judge, 'wish', `.outline-wish[data-wish="${judge}"]`],
				['delivery link', judge, 'delivery', `[data-item="${delivery}"]`],
				['ask card', ask, 'ask', `[data-item="${ask}:ask"]`]
			]) {
				await t.test(label, async () => {
					const card = page.locator(`#overview [data-yours-wish="${wish}"]`);
					const link = button
						? card.getByRole('button', { name: button, exact: true })
						: card.getByText('bravo happens', { exact: true });
					await link.click();
					const block = page.locator(
						width === 390 ? '[data-sheet="inbox"] [data-column="inbox"]' : '[data-column="inbox"]'
					);
					const row = block.locator(`.timeline ${target}.highlight`);
					await row.waitFor({ timeout: 3500 });
					assert.equal(await page.locator('.conversation-wish, .desk-lens').count(), 0);
					assert.ok(
						await row.evaluate((element) => {
							const row = element.getBoundingClientRect();
							const pane = element.closest('.messages').getBoundingClientRect();
							return row.bottom > pane.top && row.top < pane.bottom;
						})
					);
					if (label === 'judge card' && process.env.INBOX_ITEM_SHOTS) {
						await page.screenshot({
							path: join(process.env.INBOX_ITEM_SHOTS, `inbox-item-${width}.png`),
							animations: 'disabled'
						});
					}
				});
				if (width === 390) {
					const sheet = page.locator('[data-sheet="inbox"]');
					await sheet.getByRole('button', { name: 'back to the overview' }).click();
					await sheet.waitFor({ state: 'detached' });
				} else {
					await page.reload();
					await page.locator('.brd:not([data-partial]) #overview').waitFor();
				}
			}
			if (width === 390) {
				await page.getByRole('button', { name: 'Open brnrd', exact: true }).click();
				await page.locator('[data-sheet="conversation"]').waitFor();
				assert.equal(await page.locator('[data-sheet="inbox"]').count(), 0);
			}
			assert.deepEqual(board.errors, []);
		} finally {
			await board.close();
		}
	});
}
