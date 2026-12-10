// A Yours card that belongs to no thread (an ask the conversation holds, on a wish with no thread of its own): it
// carries no tag, since a tag names the thread a card lives in. Picking it on a desktop (board-lens PR 3) opens no pane:
// the chat scrolls to the letter the ask was asked in and marks it, and the card keeps its own mark and buttons.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const LOOSE = 'w-looseask00000';
const QUESTION = 'Which email should the weekly summary go to: the work one or the personal one?';
const ASKED = {
	id: 'letter:inbox:loose-ask',
	at: at(41),
	from: 'inbox',
	to: 'person:ada',
	body: QUESTION,
	threads: ['inbox']
};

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
		ref: 's-test-inbx/q1',
		letter: ASKED.id
	});
	inbox.letters.push(ASKED);
	inbox.count += 1;
	// the chat's page: his letter, the ask, then enough after it that the ask is off the screen at rest
	const after = Array.from({ length: 30 }, (_, i) => ({
		id: `letter:after:${i}`,
		at: at(42 + i),
		from: i % 2 ? 'person:ada' : 'inbox',
		to: i % 2 ? 'inbox' : 'person:ada',
		person: i % 2 === 1,
		body: `later line ${i}`,
		threads: ['inbox']
	}));
	parts['conversation/0'] = [letter, ASKED, ...after];
	return reindex(parts);
}

// the element's middle is inside its scrolling pane
function inView(el) {
	const pane = el.closest('.messages');
	const r = el.getBoundingClientRect();
	const p = pane.getBoundingClientRect();
	const mid = r.top + r.height / 2;
	return mid > p.top && mid < p.bottom;
}

const card = (B) => B.page.locator(`#overview [data-yours-wish="${LOOSE}"]`);

test('at 1280 a threadless Yours card has no tag, and picking it scrolls the chat to the letter of the ask', async () => {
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
		// a fresh page: nothing picked, the places and the chat
		const shots = process.env.BRNRD_LOOSE_SHOTS;
		const asked = page.locator(`.desk-chat [data-letter="${ASKED.id}"]`);
		await asked.waitFor({ state: 'attached' });
		assert.equal(await asked.isVisible(), true);
		assert.equal(await asked.evaluate(inView), false, 'the ask is off the screen at rest');
		// pick it by a click on its sentence: the chat scrolls to the letter it was asked in and marks it
		await card(B).locator('p').first().click();
		assert.match(await card(B).getAttribute('class'), /selected/, 'the card carries the mark');
		await page.waitForFunction(
			(id) =>
				document.querySelector(`.desk-chat [data-letter="${id}"]`)?.classList.contains('highlight'),
			ASKED.id
		);
		assert.equal(await asked.evaluate(inView), true, 'the chat brought it into view');
		assert.match(await asked.innerText(), /weekly summary/, 'in its words');
		for (const sel of ['.desk-ask', '.desk-lens', '#board > .slot.opened'])
			assert.equal(await page.locator(sel).count(), 0, `${sel}: no pane for it`);
		// its trail, replies, other and later stay on the card
		assert.match(
			await card(B).locator('.trail').innerText(),
			/wish “a weekly summary reaches him”/
		);
		assert.ok(await card(B).getByRole('button', { name: 'other', exact: true }).isVisible());
		assert.ok(await card(B).getByRole('button', { name: 'later', exact: true }).isVisible());
		if (shots) await page.screenshot({ path: join(shots, 'after-1280.png') });

		// other puts the box's dot on the ask (board-lens): a dot on the card, a stub and an x on the box,
		// the ask's words only for a screen reader, and no row above the box
		await card(B).getByRole('button', { name: 'other', exact: true }).click();
		await card(B).locator('[data-about-dot]').waitFor();
		await page.locator('#compose.about .about-x').waitFor();
		assert.match(await page.locator('#about-what').textContent(), /weekly summary/);
		assert.equal(await page.locator('#about-what').isVisible(), false, 'no row of its own');
		assert.equal(await page.locator('#say').inputValue(), '', 'nothing pasted');

		// a card in a thread opens its thread as the lens, and the loose card's mark goes
		await page.locator('#overview [data-yours-wish="w-bravo0000000"] p').first().click();
		await page.locator('#board > .slot.opened [data-column="bravo"]').waitFor();
		assert.doesNotMatch(await card(B).getAttribute('class'), /selected/);
		// picking the loose one again closes that thread
		await card(B).locator('p').first().click();
		await page.locator('#board > .slot.opened').waitFor({ state: 'detached' });
		// Esc drops the dot first, then the mark
		await page.locator('#overview').focus();
		await page.keyboard.press('Escape');
		assert.equal(await page.locator('#compose.about').count(), 0, 'the dot went');
		await page.keyboard.press('Escape');
		assert.equal(await page.evaluate(() => window.__board.selected), null);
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
			await B.page.locator('.desk-ask, .desk-lens').count(),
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
