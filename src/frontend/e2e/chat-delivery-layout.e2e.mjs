import { test } from 'node:test';
import { ok } from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const id = 'wish.result:chat-layout';
const path = 'threads/stream-record/screens.md';

async function chat(t) {
	const parts = fixture();
	const letter = {
		id: 's-inbox/stream',
		from: 's-inbox',
		threads: ['inbox'],
		at: at(574),
		body: 'Here is the timed transcript from the stream.',
		blobs: [{ sha: 'a'.repeat(64), mime: 'text/plain', size: 12, name: 'stream.srt' }]
	};
	parts['conversation/0'] = [letter];
	parts['thread/inbox'].wishes.push({
		wish: 'w-chatlayout01',
		thread: 'inbox',
		line: 'A timed record of the stream, with the terminal screens in order.',
		state: 'delivered',
		stamps: [{ stamp: 'delivered', at: at(575) }],
		says: [{ id: letter.id, quote: letter.body, cites: 'whole' }],
		results: [
			{
				kind: 'file',
				ref: path,
				line: 'The screen notes are ready.',
				at: at(575),
				delivered: true,
				delivery_id: id
			}
		]
	});
	const B = await open({ parts: reindex(parts), viewport: { width: 390, height: 844 } });
	t.after(() => B.close());
	await B.page.locator('#compose .face').click();
	const pane = B.page.locator('.conversation-sheet');
	const card = pane.locator(`[data-item="${id}"]`);
	const strip = card.getByRole('button', { name: /screens\.md/ });
	await strip.waitFor();
	return { page: B.page, pane, card, strip };
}

test('the chat result labels have gaps and align with the delivery body', async (t) => {
	const { card, strip } = await chat(t);
	const [kind, line, action] = await strip
		.locator('span')
		.evaluateAll((spans) => spans.map((span) => span.getBoundingClientRect().toJSON()));
	const body = await card.locator('.say').boundingBox();
	ok(Math.abs(kind.x - body.x) < 1, 'the result starts at the delivery text edge');
	ok(line.left > kind.right, 'there is a gap after the kind');
	ok(action.left > line.right, 'there is a gap before open');
});

test('a tapped file and its delivery text share a selection outline', async (t) => {
	const { page, card, strip } = await chat(t);
	await strip.click();
	await card.locator('.say[aria-pressed="true"]').waitFor();
	ok(await card.evaluate((el) => getComputedStyle(el).outlineStyle !== 'none'));
	ok(await card.locator('.say').evaluate((el) => getComputedStyle(el).outlineStyle === 'none'));
	if (process.env.CHAT_DELIVERY_SHOT) {
		await page.screenshot({ path: process.env.CHAT_DELIVERY_SHOT });
	}
});

test('a received attachment aligns with its letter body', async (t) => {
	const { pane } = await chat(t);
	const body = await pane.getByText('Here is the timed transcript from the stream.').boundingBox();
	const chip = await pane.getByRole('link', { name: 'stream.srt' }).boundingBox();
	ok(Math.abs(body.x - chip.x) < 1, 'the attachment starts at the letter text edge');
});
