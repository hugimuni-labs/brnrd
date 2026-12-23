import assert from 'node:assert/strict';
import { test } from 'node:test';
import { open } from './harness.mjs';

const booking = 'Add Saturday slots to the booking page';
const question = 'Should we keep the last slot for walk-ins?';
const correction = 'Keep the earlier Saturday slot free.';
const answer = 'Yes, keep the last slot for walk-ins.';
const localReply = 'This is a demo. Your message stayed on this device.';

async function guest(t) {
	const B = await open({ path: '/demo', viewport: { width: 440, height: 956 } });
	t.after(async () => {
		await B.close();
		assert.deepEqual(
			B.requests.filter((path) => path.startsWith('/v1/')),
			[]
		);
		assert.deepEqual(B.errors, []);
	});
	B.page.setDefaultTimeout(10_000);
	return B.page;
}

const place = (page, name) => page.locator(`[data-phone-place="${name}"]`).click();
const ask = (page) => page.locator('#overview [data-yours-wish="w-demoshopslot"]');
const delivery = (page) => page.locator('#overview [data-yours-wish="w-bookingpage000"]');
const chat = (page) => page.locator('.conversation-sheet');
async function send(page, text) {
	const form = page.locator('#compose:visible').last();
	await form.locator('textarea').fill(text);
	await form.getByRole('button', { name: 'send', exact: true }).click();
}

test('demo verdicts agree and correct entirely on the device', async (t) => {
	const page = await guest(t);
	await delivery(page).getByRole('button', { name: 'Agree', exact: true }).click();
	await delivery(page).waitFor({ state: 'hidden' });
	await place(page, 'made');
	const accepted = page.locator('.made-row').filter({ hasText: booking });
	await accepted.waitFor();
	await accepted.locator('.title').click();
	await accepted
		.locator('.closure')
		.getByText(/agreed/i)
		.waitFor();

	await page.reload();
	await delivery(page).getByRole('button', { name: 'Correct', exact: true }).click();
	await delivery(page).locator('[data-about-dot]').waitFor();
	await send(page, correction);
	await chat(page).getByText(correction, { exact: true }).first().waitFor();
	await chat(page).getByText(localReply, { exact: true }).last().waitFor();
	await chat(page).getByRole('button', { name: 'Back', exact: true }).click();
	await place(page, 'work');
	await page.getByRole('button', { name: /Booking page/ }).waitFor();
	await page.locator('[data-thread=booking-page]').first().click();
	await page
		.locator('[data-column=booking-page] title')
		.filter({ hasText: /corrected/i })
		.first()
		.waitFor({ state: 'attached' });
});

test('demo later shows a receipt and replying closes the open ask', async (t) => {
	const page = await guest(t);
	await ask(page).getByRole('button', { name: 'later', exact: true }).click();
	await page
		.getByRole('status')
		.filter({ hasText: /Put off until/ })
		.waitFor();
	await ask(page).waitFor({ state: 'hidden' });

	await page.reload();
	await page.getByRole('button', { name: 'Open brnrd', exact: true }).click();
	const card = chat(page).locator('[data-item="w-demoshopslot:ask"]');
	await card.locator('.body').waitFor();
	assert.ok((await card.locator('.body').innerText()).includes(question));
	await card.getByRole('button', { name: /^reply$/i }).click();
	await send(page, answer);
	await chat(page).getByText(answer, { exact: true }).first().waitFor();
	await chat(page).getByText(localReply, { exact: true }).last().waitFor();
	await card.getByText('Closed', { exact: true }).waitFor();
	await chat(page).getByRole('button', { name: 'Back', exact: true }).click();
	await ask(page).waitFor({ state: 'hidden' });

	await page.reload();
	await ask(page).getByRole('button', { name: 'reply', exact: true }).click();
	await page
		.locator('#compose:visible')
		.last()
		.getByRole('button', { name: 'Drop what this is about' })
		.waitFor();
	await send(page, 'Please keep the slot open.');
	await chat(page).getByText('Please keep the slot open.', { exact: true }).first().waitFor();
	await chat(page)
		.locator('[data-item="w-demoshopslot:ask"]')
		.getByText('Closed', { exact: true })
		.waitFor();
});

test('demo browse controls open fictional results and return to sign-in', async (t) => {
	const page = await guest(t);
	const exit = page.getByRole('link', { name: 'Exit demo' });
	const modal = page.getByRole('dialog');
	await page.getByRole('button', { name: 'newest first' }).click();
	await page.getByRole('button', { name: 'oldest first' }).click();
	await delivery(page).locator('.result-strip').click();
	await modal.getByRole('heading', { name: booking }).waitFor();
	assert.match(await modal.innerText(), /booked slots disappear/);
	await modal.getByRole('button', { name: 'Close result' }).click();
	await modal.waitFor({ state: 'hidden' });

	await place(page, 'work');
	await page.getByRole('button', { name: /Booking reminders.*working/s }).waitFor();
	await page.getByRole('button', { name: /3 settled/ }).click();
	await page.locator('[data-thread=workshop-supplies]').first().waitFor();
	await page.locator('[data-thread=booking-page]').first().click();
	const thread = page.locator('[data-column=booking-page]');
	await thread.getByRole('button', { name: /Trace delivery/ }).click();
	await thread.getByRole('button', { name: 'Open result' }).click();
	await modal.getByRole('heading', { name: booking }).waitFor();
	await modal.getByRole('button', { name: 'Close result' }).click();
	await thread.getByRole('button', { name: 'back to the overview' }).click();

	await place(page, 'made');
	assert.equal(await page.locator('.made-row').count(), 3);
	await page.getByRole('button', { name: 'files', exact: true }).click();
	assert.equal(await page.locator('.made-row').count(), 2);
	await page.getByRole('button', { name: 'letters', exact: true }).click();
	assert.equal(await page.locator('.made-row').count(), 1);
	await page.getByRole('button', { name: 'all', exact: true }).click();
	await page.getByRole('searchbox', { name: 'Search Made' }).fill('checklist');
	const row = page.locator('.made-row').filter({ hasText: 'Parts checklist' });
	await row.click();
	await row.getByRole('button', { name: 'Open result' }).click();
	await modal.getByRole('heading', { name: 'Parts checklist' }).waitFor();
	assert.match(await modal.innerText(), /700c inner tubes/);
	await modal.getByRole('button', { name: 'Close result' }).click();
	for (const kind of ['letter', 'wish', 'this']) {
		const trail = row.locator(`[data-trail="${kind}"]`);
		if (!(await trail.isVisible())) await row.locator('.title').click();
		await trail.click();
		await page.locator('[data-column=workshop-supplies]').waitFor();
		await page.getByRole('button', { name: 'back to the overview' }).click();
	}
	await place(page, 'yours');

	await page.getByRole('button', { name: 'Open brnrd', exact: true }).click();
	await send(page, 'A plain message with https://example.invalid/');
	await chat(page).getByText(localReply, { exact: true }).last().waitFor();
	assert.equal(await chat(page).locator('a[href^="http"]').count(), 0);
	await chat(page)
		.locator('.quote-line')
		.filter({ hasText: 'A plain message with' })
		.last()
		.click();
	await exit.click();
	await page.waitForURL('**/login');
});

test('demo navigation, trails and composer controls stay on the guest board', async (t) => {
	const page = await guest(t);
	const back = page.getByRole('button', { name: 'back to the overview' });
	const bookingThread = page.locator('[data-column="booking-page"]');
	await place(page, 'yours');
	await page.getByRole('button', { name: /Saturday clinic.*Take bookings/s }).click();
	await page.getByRole('button', { name: 'Close inspector' }).click();
	await page.getByRole('button', { name: /Clear goal/ }).click();

	for (const name of ['booking-page', 'letter', 'wish', 'delivery']) {
		const link =
			name === 'letter'
				? delivery(page).getByRole('button', { name: /^letter / })
				: delivery(page).getByRole('button', {
						name: name === 'booking-page' ? 'Booking page' : name,
						exact: true
					});
		await link.click();
		await bookingThread.waitFor();
		await back.click();
	}
	await page.getByRole('button', { name: 'See Made' }).click();
	await page.getByRole('searchbox', { name: 'Search Made' }).waitFor();
	await place(page, 'work');
	await page.getByRole('link', { name: /Your verdict/ }).click();
	await delivery(page).waitFor();
	await place(page, 'work');
	await page.getByRole('link', { name: /Your answer/ }).click();
	await ask(page).waitFor();
	await place(page, 'work');
	await page.getByRole('button', { name: /Booking reminders/ }).click();
	await page.locator('[data-column="booking-reminders"]').waitFor();
	await page.getByRole('button', { name: 'Close sheet' }).click();
	await place(page, 'work');
	await page.getByRole('button', { name: /Main conversation/ }).click();
	await page.getByRole('region', { name: 'Main conversation timeline' }).waitFor();
	await page.getByRole('button', { name: 'Close inspector' }).click();
	await place(page, 'work');
	await page.locator('[data-thread=booking-page]').first().click();
	await bookingThread.getByRole('button', { name: 'Write to this thread' }).click();
	await page.getByRole('button', { name: 'Drop what this is about' }).click();
	const traces = bookingThread.getByRole('button', { name: /^Trace / });
	for (let i = 0; i < (await traces.count()); i++) await traces.nth(i).click();
	await back.click();

	await page.getByRole('button', { name: 'Open the writing page' }).click();
	const writing = page.getByRole('dialog', { name: 'Writing page' });
	await writing.getByRole('button', { name: /back/i }).click();
	await writing.waitFor({ state: 'hidden' });
	await page.getByRole('button', { name: 'Open the writing page' }).click();
	await writing.getByRole('textbox').fill('A private demo draft');
	await writing.getByRole('button', { name: 'keep', exact: true }).click();
	await writing.waitFor({ state: 'hidden' });
	const draft = page.locator('.draft-pick').filter({ hasText: 'A private demo draft' });
	await draft.click();
	const form = page.locator('#compose:visible').last();
	assert.equal(await form.locator('textarea').inputValue(), 'A private demo draft');
	await form.getByRole('button', { name: 'Stash this message' }).click();
	await page.getByRole('button', { name: 'Drop draft A private demo draft' }).click();
	await draft.waitFor({ state: 'hidden' });
	await page
		.getByRole('button', { name: /Open chat/ })
		.last()
		.click();
	await chat(page).waitFor();
	await chat(page).getByRole('button', { name: 'Close sheet' }).click();
	await page.getByRole('button', { name: 'Pull up brnrd' }).click();
	await chat(page).waitFor();
});
