// One write box (board-lens, his rules 1 and 2): with a thread open beside the chat on a desktop, the screen draws one
// box, under the chat, and it always says "to brnrd". What he types goes to the conversation unless a dot says
// otherwise: Reply on a chat message puts the dot on that message and the letter names it by `re`; the dot on a
// thread's title sends to that thread. The text in the box stays where it is when the dot moves.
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
	await B.page.locator('#board > .slot.opened [data-column="bravo"]').waitFor();
});
after(() => B?.close());

const chat = () => B.page.getByRole('region', { name: 'brnrd', exact: true });
const posted = () =>
	B.page.waitForRequest(
		(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
	);
const focused = () => B.page.evaluate(() => document.activeElement?.id);
const send = () => B.page.locator('#compose').getByRole('button', { name: 'send', exact: true });

test('one box with a thread open: it says to brnrd, and Reply on a chat message puts the dot there', async () => {
	equal(await B.page.locator('textarea[id^="say"]').count(), 1, 'one box on the screen');
	equal(await B.page.locator('#compose label').textContent(), 'to brnrd');
	await B.page.locator('#say').fill('half a thought');
	const mine = chat().locator(`article[data-letter="${ID}"]`);
	await mine.waitFor();
	await mine.hover();
	await mine.getByRole('button', { name: 'Reply to this message' }).click();
	await mine.locator('[data-about-dot]').waitFor();
	equal(await B.page.locator('.reply-context').count(), 0, 'no grey row');
	ok((await B.page.locator('#about-what').textContent()).includes('The chat is up'));
	equal(await focused(), 'say');
	equal(await B.page.locator('#say').inputValue(), 'half a thought', 'the text stays');
	equal(await B.page.locator('#compose label').textContent(), 'to brnrd', 'the box never switches');
	await B.page.locator('#say').fill('about the chat');
	const post = posted();
	await send().click();
	const payload = (await post).postDataJSON();
	equal(payload.re, ID);
	equal(payload.body, 'about the chat');
	ok(!payload.thread, 'it goes to the conversation, not to bravo: ' + JSON.stringify(payload));
	await B.page.locator('#compose:not(.about)').waitFor();
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('typing with a thread open goes to brnrd; the dot on the title sends to the thread, and x drops it', async () => {
	await B.page.locator('#board > .slot.opened [data-column="bravo"]').waitFor();
	const title = B.page.locator('[data-about-thread="bravo"]');
	await B.page.locator('#say').fill('to the chat');
	let post = posted();
	await send().click();
	let payload = (await post).postDataJSON();
	ok(!payload.thread, 'no dot, no thread: ' + JSON.stringify(payload));

	await B.page.locator('#board > .slot.opened [data-column="bravo"]').waitFor();
	await title.click();
	equal(await title.getAttribute('aria-pressed'), 'true');
	await B.page.locator('#compose.about[data-about="bravo"]').waitFor();
	equal(await focused(), 'say');
	// x drops it, and Esc drops it too
	await B.page.getByRole('button', { name: 'Drop what this is about' }).click();
	equal(await title.getAttribute('aria-pressed'), 'false');
	await title.click();
	await B.page.locator('#say').focus();
	await B.page.keyboard.press('Escape');
	await B.page.locator('#compose:not(.about)').waitFor();
	await title.click();
	await B.page.locator('#say').fill('for bravo');
	post = posted();
	await send().click();
	payload = (await post).postDataJSON();
	equal(payload.thread, 'bravo');
	equal(payload.body, 'for bravo');
	equal(B.errors.length, 0, B.errors.join('\n'));
});
