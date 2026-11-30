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

test('conversation shows sent and processed envelopes with the reply and wish under their source', async () => {
	const B = await open({ parts: conversationFixture() });
	try {
		const col = B.page.locator('[data-column="inbox"]');
		const source = col.locator('[data-letter="' + sourceId + '"]');
		assert.equal(await source.locator('svg.mark').getAttribute('data-state'), 'processed');
		const pending = col.locator('[data-letter="letter:mine:pending"]');
		assert.equal(await pending.locator('svg.mark').getAttribute('data-state'), 'sent');
		await B.show('bravo');
		const written = B.page.locator('[data-column="bravo"] [data-letter="letter:mine:in-bravo"]');
		assert.equal(await written.locator('svg.mark').getAttribute('data-state'), 'sent');
		await B.show('inbox');
		const branch = col
			.locator('.chat > div')
			.filter({ has: B.page.locator('[data-letter="' + sourceId + '"]') });
		await branch
			.locator('[data-letter="s-test-alph1/reply"] .body')
			.getByText('The parser is ready to review.', { exact: true })
			.waitFor();
		await branch.getByText(/became:.*alpha/).click();
		await B.page.locator('[data-column="alpha"] .outline-wish.highlight').waitFor();
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('at 390px a wish mark reveals the delivery in its thread and the composer sends to that thread', async () => {
	const B = await open({ parts: conversationFixture(), viewport: { width: 390, height: 844 } });
	try {
		await B.page.locator('#overview [data-place="judge"]').click();
		await B.page.locator('#overview [data-wish="' + bravo + '"] .sentence').click();
		const thread = B.page.locator('[data-column="bravo"]');
		const wish = thread.locator('[data-wish="' + bravo + '"]');
		await wish.locator('.outline-head[aria-expanded=true]').waitFor();
		await wish.getByText('to judge', { exact: true }).waitFor();
		assert.ok(await wish.locator('.outline-head').evaluate((e) => e.offsetHeight >= 44));
		assert.equal(await B.page.locator('#bead').count(), 0);
		await B.page.getByPlaceholder('write in bravo…').fill('Thanks for the delivery');
		await B.page.getByRole('button', { name: 'send', exact: true }).click();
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
