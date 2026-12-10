// A Yours card that belongs to no thread (an ask the conversation holds, on a wish with no thread of its own): it
// carries no tag, since a tag names the thread a card lives in, and picking it on a desktop stands the ask itself in
// the thread column (the question, its letter and wish, its replies, other and later) instead of the "Pick a card" line.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const LOOSE = 'w-looseask00000';
const QUESTION = 'Which email should the weekly summary go to: the work one or the personal one?';

// The conversation's own ask: its wish lives in the inbox, said by a letter of his there.
function looseAsk() {
	const parts = fixture();
	const inbox = parts['thread/inbox'];
	const letter = {
		id: 'letter:mine:loose',
		at: at(40),
		from: 'person:ada',
		to: 'inbox',
		person: true,
		body: 'send me a weekly summary',
		threads: ['inbox']
	};
	inbox.letters.push(letter);
	inbox.count += 1;
	inbox.wishes.push({
		wish: LOOSE,
		line: 'a weekly summary reaches him',
		state: 'heard',
		origin: 'derived',
		thread: 'inbox',
		at: at(40),
		stamps: [{ stage: 'heard', at: at(40) }],
		says: [{ id: letter.id, quote: 'send me a weekly summary', cites: 'whole' }],
		letters: [letter.id],
		results: []
	});
	inbox.board.calls.push({
		kind: 'ask',
		wish: LOOSE,
		actionable: true,
		line: QUESTION,
		choices: ['the work one', 'the personal one'],
		at: at(41),
		waits: 'ada',
		ref: 's-test-inbx/q1'
	});
	return reindex(parts);
}

const card = (B) => B.page.locator(`#overview [data-yours-wish="${LOOSE}"]`);

test('at 1280 a threadless Yours card has no tag, and picking it stands the ask in the right column', async () => {
	const B = await open({ parts: looseAsk(), viewport: { width: 1280, height: 860 } });
	try {
		const page = B.page;
		await card(B).waitFor();
		// no "conversation" tag on it; a card in a thread keeps its tag
		assert.equal(await card(B).locator('.thread-name').count(), 0, 'no tag on a threadless card');
		assert.doesNotMatch(await card(B).innerText(), /conversation/);
		assert.equal(
			await page.locator('#overview [data-yours-wish="w-charlie0000000"] .thread-name').innerText(),
			'charlie'
		);
		// a fresh page: nothing picked, the main conversation timeline
		await page.locator('[aria-label="Main conversation timeline"]').waitFor();
		const shots = process.env.BRNRD_LOOSE_SHOTS;
		// pick it by a click on its sentence
		await card(B).locator('p').first().click();
		const pane = page.locator('#board > .desk-ask[aria-label="the picked card"]');
		await pane.waitFor();
		assert.equal(
			await page.locator('[aria-label="Main conversation timeline"]').count(),
			0,
			'the timeline gives way to the picked card'
		);
		assert.match(await card(B).getAttribute('class'), /selected/, 'the card carries the mark');
		const asked = pane.locator(`[data-picked-wish="${LOOSE}"]`);
		assert.equal((await asked.locator('p').first().innerText()).trim(), QUESTION, 'in full');
		assert.match(
			await asked.locator('.trail').innerText(),
			/letter [\d -]*\d\d:\d\d/,
			'the letter'
		);
		assert.match(
			await asked.locator('.trail').innerText(),
			/wish “a weekly summary reaches him”/,
			'the wish it moves'
		);
		assert.equal(await asked.locator('.thread-name').count(), 0, 'no tag here either');
		assert.ok(await asked.getByRole('button', { name: 'other', exact: true }).isVisible());
		assert.ok(await asked.getByRole('button', { name: 'later', exact: true }).isVisible());
		// the right column stands right of the chat, and the chat stays
		const chat = await page.locator('#board > .desk-chat').boundingBox();
		const right = await pane.boundingBox();
		assert.ok(chat && right && chat.x + chat.width <= right.x + 1, 'right of the chat');
		assert.equal(await page.locator('#board > .slot.opened').count(), 0, 'no thread column');
		if (shots) await page.screenshot({ path: join(shots, 'after-1280.png') });

		// other from there puts the box's dot on the ask (board-lens): a dot on the card, a stub and an x on the box,
		// the ask's words only for a screen reader, and no row above the box
		await asked.getByRole('button', { name: 'other', exact: true }).click();
		await asked.locator('[data-about-dot]').waitFor();
		await page.locator('#compose.about .about-x').waitFor();
		assert.match(await page.locator('#about-what').textContent(), /weekly summary/);
		assert.equal(await page.locator('#about-what').isVisible(), false, 'no row of its own');
		assert.equal(await page.locator('#say').inputValue(), '', 'nothing pasted');

		// a card in a thread takes the column back: its thread stands and the ask goes
		await page.locator('#overview [data-yours-wish="w-bravo0000000"] p').first().click();
		await page.locator('#board > .slot.opened [data-column="bravo"]').waitFor();
		assert.equal(await pane.count(), 0);
		// and picking the loose one again puts the ask back in place of that thread
		await card(B).locator('p').first().click();
		await pane.waitFor();
		assert.equal(await page.locator('#board > .slot.opened').count(), 0, 'the thread closed');
		// Esc drops the dot first, then lets the ask go: the main conversation timeline returns
		await page.locator('#overview').focus();
		await page.keyboard.press('Escape');
		assert.equal(await page.locator('#compose.about').count(), 0, 'the dot went');
		await page.keyboard.press('Escape');
		await page.locator('[aria-label="Main conversation timeline"]').waitFor();
		assert.equal(await pane.count(), 0);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('at 390 the threadless card has no tag either, and the phone flow is otherwise the same', async () => {
	const B = await open({
		parts: looseAsk(),
		viewport: { width: 390, height: 844 },
		hasTouch: true
	});
	try {
		await card(B).waitFor();
		assert.equal(await card(B).locator('.thread-name').count(), 0);
		assert.ok(await card(B).getByRole('button', { name: 'other', exact: true }).isVisible());
		assert.equal(
			await B.page.locator('.desk-ask[aria-label="the picked card"]').count(),
			0,
			'no right column on a phone'
		);
		if (process.env.BRNRD_LOOSE_SHOTS)
			await B.page.screenshot({ path: join(process.env.BRNRD_LOOSE_SHOTS, 'after-390.png') });
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
