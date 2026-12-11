// An inbox-owned ask opens its provenance in the inspector and leaves the chat at its current position.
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

const card = (B) => B.page.locator(`#overview [data-yours-wish="${LOOSE}"]`);

test('at 1280 a threadless Yours card has no tag, and picking it inspects the ask without scrolling the chat', async () => {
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
		const shots = process.env.BRNRD_LOOSE_SHOTS;
		const chat = page.locator('.desk-chat .messages');
		const latest = chat.getByText('later line 29', { exact: true });
		await latest.waitFor();

		await card(B).locator('p').first().click();
		assert.match(await card(B).getAttribute('class'), /selected/);
		const inspector = page.getByRole('region', { name: 'Main conversation timeline' });
		await inspector.getByText(QUESTION, { exact: true }).first().waitFor();
		assert.ok(
			await latest.evaluate((el) => {
				const pane = el.closest('.messages').getBoundingClientRect();
				const row = el.getBoundingClientRect();
				return row.top < pane.bottom && row.bottom > pane.top;
			}),
			'the chat stays at its latest letter'
		);
		assert.equal(await chat.locator('[data-letter].highlight').count(), 0);
		assert.equal(await page.locator('.desk-chat .conversation-wish').count(), 0);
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
		await inspector.waitFor();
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

for (const width of [1440, 390]) {
	for (const home of ['inbox', 'charlie']) {
		test(`an ask traces back to its parent and source in ${home} at ${width}px`, async (t) => {
			const parts = looseAsk();
			const inbox = parts['thread/inbox'];
			const owner = parts['thread/' + home];
			const ask = inbox.board.calls.find(({ wish }) => wish === LOOSE);
			const wish = inbox.wishes.find(({ wish }) => wish === LOOSE);
			const parent = 'w-summary000000';
			const source = inbox.letters.find(({ id }) => id === 'letter:mine:loose');
			Object.assign(ask, { parent });
			Object.assign(wish, { thread: home, origin: 'resident', parent, says: [], letters: [] });
			inbox.board.calls = inbox.board.calls.filter((call) => call !== ask);
			inbox.wishes = inbox.wishes.filter((row) => row !== wish);
			owner.board.calls = [...(owner.board.calls ?? []), ask];
			owner.wishes.push(wish, {
				...wish,
				wish: parent,
				origin: 'derived',
				parent: undefined,
				line: 'A weekly summary reaches Ada',
				says: [{ id: source.id, quote: source.body, cites: 'whole' }],
				letters: [source.id]
			});
			const B = await open({
				parts: reindex(parts),
				viewport: { width, height: 900 },
				hasTouch: width < 800
			});
			t.after(() => B.close());
			await card(B).locator('p').first().click();
			const inspector =
				home === 'inbox'
					? B.page.getByRole('region', { name: 'Main conversation timeline' })
					: B.page.locator('[data-column="charlie"]');
			const timeline = inspector.locator('.timeline');
			await timeline.locator(`[data-trace-node="${LOOSE}:ask"]`).waitFor();
			const shots = process.env.BRNRD_ASK_TRACE_SHOTS;
			if (shots) await B.page.screenshot({ path: join(shots, `${home}-${width}.png`) });
			await timeline.locator(`[data-trace-node="${LOOSE}:ask"] [aria-pressed="true"]`).waitFor({
				timeout: 3000
			});
			for (const id of [parent, source.id])
				await timeline.locator(`[data-trace-node="${id}"].trace-parent`).waitFor();
			await timeline.locator('.trace-lines path.ancestor').first().waitFor({ state: 'attached' });
			assert.deepEqual(B.errors, []);
		});
	}
}
