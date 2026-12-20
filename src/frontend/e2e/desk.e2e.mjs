// The desktop on the phone flow (desk-flow, layout A): the old desk ("waits for you", its counts in a bar under the
// top bar, the stream) is gone; what waits for him is Yours, the phone's list, answerable where it stands in the
// first column, and whatever he opens from it stands in the thread column beside the chat, never as a sheet.
import { after, before, test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { open } from './harness.mjs';

let B;
before(async () => {
	B = await open({ viewport: { width: 1200, height: 871 } });
});
after(() => B?.close());

const thread = (id) => `#board > .slot.opened [data-column="${id}"]`;

test('what waits is Yours in the first column: the delivery and the ask, each answerable in place', async () => {
	const feed = B.page.locator('#overview .messages[aria-label="Yours"]');
	const cards = await feed
		.locator('article')
		.evaluateAll((cs) => cs.map((c) => [c.dataset.yoursWish, c.classList.contains('ask')]));
	deepEqual(cards, [
		['w-charlie0000000', true],
		['w-bravo0000000', false]
	]);
	const bravo = feed.locator('[data-yours-wish="w-bravo0000000"]');
	ok(await bravo.getByRole('button', { name: 'Agree' }).isVisible());
	ok(await bravo.getByRole('button', { name: 'Correct' }).isVisible());
	ok(
		await feed
			.locator('[data-yours-wish="w-charlie0000000"]')
			.getByRole('button', { name: 'other', exact: true })
			.isVisible()
	);
	for (const sel of ['#desk', '.stream', '#waits', '#resident'])
		equal(await B.page.locator(sel).count(), 0, `${sel} is cut`);
	equal(await B.page.locator('#board > .slot.opened').count(), 0, 'no thread until he picks one');
	ok(await B.page.locator('#board > .desk-chat').isVisible(), 'the chat stands');
});

test("a card's trail opens its item in the thread column, highlighted, and no sheet", async () => {
	await B.page
		.locator('#overview [data-yours-wish="w-charlie0000000"] .trail')
		.getByRole('button', { name: 'ask', exact: true })
		.click();
	await B.page
		.locator(`${thread('charlie')} [data-item="w-charlie0000000:ask"].highlight`)
		.waitFor();
	equal(await B.page.locator('[data-sheet]').count(), 0);
	ok(await B.page.locator('#board > .desk-chat').isVisible(), 'the chat stays beside it');
});

test('the result strip opens the exact delivery in its thread history', async () => {
	await B.page.locator('#overview [data-yours-wish="w-bravo0000000"] .result-strip').click();
	const delivery = B.page.locator(
		`${thread('bravo')} [data-item="w-bravo0000000:delivery"].highlight`
	);
	await delivery.waitFor();
	ok((await delivery.innerText()).includes('threads/bravo/README.md'));
	await delivery.evaluate((row) => {
		const pane = row.closest('.messages').getBoundingClientRect();
		const box = row.getBoundingClientRect();
		if (box.top < pane.top - 1 || box.top >= pane.bottom) {
			throw new Error('The marked delivery starts outside the thread viewport');
		}
	});
	equal(await delivery.locator('[data-act]').count(), 0);
	equal(await B.page.locator('[data-sheet]').count(), 0);
});

test('Agree on a desktop card sends his verdict', async () => {
	const before = B.loom.sent.length;
	await B.page
		.locator('#overview [data-yours-wish="w-bravo0000000"]')
		.getByRole('button', { name: 'Agree' })
		.click();
	for (let i = 0; i < 100 && B.loom.sent.length === before; i++) await B.page.waitForTimeout(50);
	equal(B.loom.sent.length, before + 1, 'one letter posted');
	ok(
		JSON.stringify(B.loom.sent.at(-1)).includes('w-bravo0000000'),
		JSON.stringify(B.loom.sent.at(-1))
	);
	deepEqual(B.errors, []);
});

test('a phone shows no chat column and no thread column', async () => {
	await B.page.setViewportSize({ width: 390, height: 844 });
	await B.page.waitForFunction(() => window.__board.phone);
	equal(await B.page.locator('.desk-chat').count(), 0);
	equal(await B.page.locator('#board > .slot.opened').count(), 0);
	await B.page.setViewportSize({ width: 1200, height: 871 });
	await B.page.locator('.desk-chat').waitFor();
	deepEqual(B.errors, []);
});
