import { test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const bravo = 'w-bravo0000000';
const sourceId = 'letter:mine:100';

function conversationFixture() {
	const parts = fixture();
	parts.index.threads.find((t) => t.id === 'bravo').row = [[bravo, 'due']];
	const letters = parts['thread/inbox'].letters;
	const source = letters.find((l) => l.id === sourceId);
	source.wishes = parts['thread/alpha'].wishes.slice(0, 1);
	// board.py's one rule, the only thing the envelope reads (the wishes above are for the "became" row)
	source.processed = true;
	letters.push(
		{
			id: 's-test-alph1/reply',
			re: sourceId,
			at: at(55),
			from: 's-test-alph1',
			to: 'person:ada',
			body: 'The parser is ready to review.',
			threads: ['alpha']
		},
		{
			id: 'letter:mine:pending',
			at: at(60),
			from: 'person:ada',
			to: 'thread:inbox',
			body: 'Can we check the mobile board?',
			person: true,
			threads: ['inbox']
		}
	);
	// written in a thread just now: sent until the loom says otherwise, never born processed
	parts['thread/bravo'].letters.push({
		id: 'letter:mine:in-bravo',
		at: at(61),
		from: 'person:ada',
		to: 'thread:bravo',
		body: 'One more thing on bravo',
		person: true,
		threads: ['bravo']
	});
	return reindex(parts);
}

// The conversation's envelopes (sent, processed, the reply and wish under their source) were the inbox column's, which
// no width draws since desk-flow; the brnrd chat reads the conversation parts (chat.e2e, you-and-me.e2e).
test('a letter written in a thread reads sent in its timeline, never born processed', async () => {
	const B = await open({ parts: conversationFixture(), opened: 'bravo' });
	try {
		const written = B.page.locator('[data-column="bravo"] [data-letter="letter:mine:in-bravo"]');
		assert.equal(await written.locator('svg.mark').getAttribute('data-state'), 'sent');
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('at 390px a wish mark reveals a delivery and the thread control routes a message there', async () => {
	const B = await open({ parts: conversationFixture(), viewport: { width: 390, height: 844 } });
	try {
		await B.page
			.locator('#overview [data-yours-wish="' + bravo + '"] .trail button:last-child')
			.click();
		const thread = B.page.locator('[data-column="bravo"]');
		const delivery = thread.locator('[data-item="' + bravo + ':delivery"]');
		await delivery.locator('[data-kind="delivery"][data-state="open"]').waitFor();
		assert.ok(await delivery.getByRole('button', { name: 'agree' }).isVisible());
		assert.equal(await B.page.locator('#bead').count(), 0);
		await B.page.getByPlaceholder('write to brnrd…').waitFor();
		await thread.getByRole('button', { name: 'Write to this thread' }).click();
		await B.page.getByPlaceholder('write to bravo…').fill('Thanks for the delivery');
		await B.page.getByRole('button', { name: /^send(?: to .+)?$/ }).click();
		await B.page.waitForFunction(() => document.querySelector('#say').value === '');
		// every letter goes under a send id of its own, so a retry after a lost answer names the same letter
		const { from_draft, ...sent } = B.loom.sent.at(-1);
		assert.ok(from_draft);
		assert.deepEqual(sent, { body: 'Thanks for the delivery', thread: 'bravo' });
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
