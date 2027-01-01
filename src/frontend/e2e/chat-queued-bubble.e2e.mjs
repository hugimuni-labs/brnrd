import { test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

test('a queued attachment is one chat bubble through offline retry, acknowledgement and echo', async (t) => {
	const parts = fixture();
	parts.index.presence = { state: 'empty' };
	parts['conversation/0'] = [
		{
			id: 's-test-inbox/hello',
			at: at(0),
			from: 's-test-inbox',
			body: 'Hello',
			threads: ['inbox']
		}
	];
	const B = await open({
		parts: reindex(parts),
		viewport: { width: 375, height: 812 },
		hasTouch: true,
		navigationTimeout: 90_000
	});
	t.after(() => B.close());
	const { page } = B;
	await page.locator('#compose .face').tap();
	const chat = page.locator('.conversation-sheet');
	const editor = chat.locator('#say');
	await chat.getByText('Hello', { exact: true }).waitFor();
	const body = 'Evidence attached';
	const id = 'letter:mine:queued-proof';
	const fastId = 'letter:mine:fast-proof';
	let posted;
	await page.route('**/v1/loom/letters', async (route) => {
		posted = route.request().postDataJSON();
		await route.fulfill({
			json: { id: posted.body === body ? id : fastId, thread: 'inbox', machine: { online: false } }
		});
	});
	await chat.locator('input[type=file]').setInputFiles({
		name: 'proof.txt',
		mimeType: 'text/plain',
		buffer: Buffer.from('proof')
	});
	// Let IndexedDB commit, then block the delivery. Nothing in the visible editor should duplicate the bubble.
	await page.context().setOffline(true);
	await editor.fill(body);
	await chat.locator('#compose .send').tap();
	const queued = chat.locator('article[data-outbox]').filter({ hasText: body });
	await queued.waitFor();
	equal(await editor.inputValue(), '');
	equal(await queued.getByText('proof.txt', { exact: true }).isVisible(), true);
	const key = await queued.getAttribute('data-chat-message');
	const bubble = chat.locator(`[data-chat-message="${key}"]`);
	const original = await bubble.elementHandle();
	const look = () =>
		bubble.evaluate((el) => {
			const words = el.querySelector('.say');
			return [
				getComputedStyle(words).backgroundColor,
				getComputedStyle(words).color,
				words.getBoundingClientRect().x
			];
		});
	const style = await look();
	await queued.getByRole('button', { name: 'Retry' }).waitFor();
	await page.context().setOffline(false);
	await chat.locator(`[data-letter="${id}"]`).waitFor();
	equal(await bubble.count(), 1);
	equal(await bubble.evaluate((el, prior) => el === prior, original), true);
	equal(JSON.stringify(await look()), JSON.stringify(style));
	equal(await bubble.getByText('proof.txt', { exact: true }).isVisible(), true);
	equal(await bubble.locator('.chat-queue').count(), 0);
	await chat
		.locator('.seat-state')
		.filter({ hasText: 'waiting for computer' })
		.waitFor({ timeout: 5000 });
	ok(posted.files.length === 1);
	equal(B.loom.uploads[0].body.toString(), 'proof');

	parts['conversation/0'].push({
		id,
		at: new Date().toISOString(),
		pressed_at: new Date().toISOString(),
		from_draft: posted.from_draft,
		from: 'person:ada',
		person: true,
		threads: ['inbox'],
		body,
		re: 's-test-inbox/hello'
	});
	B.loom.set(reindex(parts));
	await bubble.locator('.quote-line').waitFor();
	await chat.locator('.seat-state').filter({ hasText: 'resting' }).waitFor({ timeout: 5000 });
	equal(await bubble.count(), 1);
	equal(await bubble.evaluate((el, prior) => el === prior, original), true);
	equal(await editor.inputValue(), '');
	await editor.fill('Fast second letter');
	await chat.locator('#compose .send').tap();
	const fast = chat.locator(`[data-letter="${fastId}"]`);
	await fast.waitFor();
	equal(await chat.getByText('Fast second letter', { exact: true }).count(), 1);
	equal(await editor.inputValue(), '');
	equal(await fast.locator('.chat-queue').count(), 0);
	equal(B.errors.length, 0, B.errors.join('\n'));
});
