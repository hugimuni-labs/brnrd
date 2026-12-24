import { test } from 'node:test';
import { equal } from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

for (const reply of [false, true]) {
	test(`a ${reply ? 'delivery reply' : 'letter'} stays on its reopened sheet`, async (t) => {
		const parts = fixture();
		const thread = parts['thread/golf'];
		const delivery = {
			id: 's-test-golf6/done',
			at: at(990),
			from: 's-test-golf6',
			to: 'thread:inbox',
			body: 'The landing look is ready.',
			threads: ['golf', 'inbox'],
			delivery_receipt: 'wish.result:landing-look'
		};
		thread.letters.push(delivery);
		const B = await open({ parts: reindex(parts) });
		t.after(() => B.close());
		await B.show('golf');
		const page = B.page;
		const sheet = page.locator('#board > .slot.opened [data-column="golf"]');
		const settled = sheet.locator('button[title="back into the settled stack"]');
		await settled.waitFor();
		if (reply) {
			await sheet
				.locator('[data-letter="' + delivery.id + '"]')
				.getByRole('button', { name: 'Reply', exact: true })
				.click();
		} else {
			await sheet.getByRole('button', { name: 'Write to this thread' }).click();
		}
		await page.locator('#say').fill('Please revisit the landing.');
		const posted = page.waitForRequest(
			(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
		);
		await page.locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
		const payload = (await posted).postDataJSON();
		equal(payload.thread, 'golf');
		equal(payload.re, reply ? delivery.id : undefined);

		const index = parts.index.threads.find((row) => row.id === 'golf');
		index.status = thread.status = 'open';
		index.board = { state: 'seated' };
		thread.board = { state: 'seated', strand: thread.strands[0].id };
		thread.strands[0].state = 'working';
		B.loom.set(reindex(parts));
		await settled.waitFor({ state: 'hidden' });
		await sheet.getByText(/is working/).waitFor();
		equal(B.errors.length, 0, B.errors.join('\n'));
	});
}
