// A reply opens where the message lives (self threads/reply-home): the chat's Reply on a desktop with a thread open
// beside it lands in the chat's own box and goes to the conversation, never into the thread's box; text typed in the
// thread's box is set aside, not sent. A row's reply inside a thread is the pure decision's test (replyBox.test.ts):
// the thread timeline draws no Reply control on its rows today.
import { after, before, test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const ID = 'out-1';
const SAYS = 'The chat is up: tell me what it misses.';
function talk() {
	const parts = fixture();
	const message = (id, when, body, person = false) => ({
		id,
		at: at(when),
		from: person ? 'person:ada' : 's-inbox/x',
		body,
		person,
		threads: ['inbox']
	});
	parts['conversation/0'] = [
		message('in-1', 200, 'Can I see the chat?', true),
		message(ID, 210, SAYS)
	];
	return reindex(parts);
}
let B;
before(async () => {
	B = await open({ parts: talk(), opened: 'bravo' });
	await B.page.locator('#say-thread').waitFor();
});
after(() => B?.close());

const chat = () => B.page.getByRole('region', { name: 'brnrd', exact: true });
const posted = () =>
	B.page.waitForRequest(
		(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
	);
const quoteIn = (sfx) => B.page.locator('#reply-context' + sfx);
const focused = () => B.page.evaluate(() => document.activeElement?.id);

test('Reply on a chat message goes to the chat box and the conversation, with a thread open', async () => {
	await B.page.locator('#say-thread').fill('half a thought for bravo');
	const mine = chat().locator(`article[data-letter="${ID}"]`);
	await mine.waitFor();
	await mine.hover();
	await mine.getByRole('button', { name: 'Reply to this message' }).click();
	await quoteIn('').waitFor();
	ok((await quoteIn('').innerText()).startsWith('The chat is up'));
	equal(await quoteIn('-thread').count(), 0, "the thread's box takes no quote");
	equal(await focused(), 'say', "the chat's own box has the focus");
	equal(await B.page.locator('#say-thread').inputValue(), '', "the thread's text is set aside");
	const kept = await B.page.evaluate(() =>
		window.__board.draftItems.map((d) => [d.thread, d.body])
	);
	ok(
		kept.some(([t, body]) => t === 'bravo' && body === 'half a thought for bravo'),
		'the typed thread draft survives on bravo: ' + JSON.stringify(kept)
	);
	await B.page.locator('#say').fill('about the chat');
	const post = posted();
	await B.page.locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
	const payload = (await post).postDataJSON();
	equal(payload.re, ID);
	equal(payload.body, 'about the chat');
	ok(!payload.thread, 'it goes to the conversation, not to bravo: ' + JSON.stringify(payload));
	equal(B.errors.length, 0, B.errors.join('\n'));
});
