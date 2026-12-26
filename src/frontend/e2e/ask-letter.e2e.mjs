// An ask in the chat shows the whole letter it was asked in, as any message of mine is shown (self threads/ask-card,
// 2026-12-22): a message with four questions drew only a line cut from its middle. Shots: ASK_SHOTS=<dir>; with
// ASK_BEFORE=1 the file only takes them, for a tree without the change.
import { test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { webkit } from 'playwright';
import { fixture, reindex, at } from './fixture.mjs';
import { open } from './harness.mjs';

const FOUR = `**Why the kiln form won't send**
A required box is probably still empty. The length is only advice, so a short note won't block it.

These are easy to miss, all Yes/No menus:
- Glaze policy
- Studio two days a week
- The **two** shelf questions (your answer: No, you own the kiln)
- Moving
- The last three, about your firings

**The note**
The studio wants your own words, so I can't write this one. I can ask, and help polish.

Your start is good. Answer these out loud, 3 or 4 sentences each:

1. When did the kiln stop at the right heat, or run past what you set? Tell one real story.
2. You fire it every day to make bowls. What did that teach you about working with clay?
3. Where do glazes still fail? What would you want to fix?
4. Why this studio, and not another one?

Put the four together and you have about 250 words. Send it to me and I'll help with the order.

**Is it worth it?**
It is the weakest match on the list, so it can wait until tomorrow, or never.

If you do want it: is there any red text on the page when you press Send?`;
// the line an ask of that shape was filed with before: every line ending in "?", joined and cut
const CUT = FOUR.split('\n')
	.filter((l) => l.endsWith('?'))
	.join(' ')
	.slice(0, 160);
const LONG =
	'Shall I fire the kiln again ' + 'with another shelf of small bowls '.repeat(9) + 'tonight?';
const flat = (s) => s.replace(/\*\*/g, '').replace(/\s+/g, ' ').trim();
const times = (text, part) => text.split(part).length - 1;

function talk() {
	const parts = fixture();
	const calls = parts['thread/inbox'].board.calls;
	const base = calls.find((c) => c.kind === 'ask');
	const asks = [
		['w-askletterone1', 'ask-one', 'Merge the glaze chart?'],
		['w-askletterlong', 'ask-long', LONG.slice(0, 160), LONG],
		['w-asklettergone', 'not-here', 'Keep the old shelf?', null],
		['w-asklettertwin', 'ask-four', 'Is the second ask in that letter still a line?', null],
		['w-askletterfour', 'ask-four', CUT, FOUR]
	];
	parts['thread/inbox'].board.calls = [
		...calls.filter((c) => c !== base),
		...asks.map(([wish, letter, line], i) => ({
			...base,
			wish,
			letter,
			line,
			choices: undefined,
			at: at(700 + i * 10 + (wish === 'w-asklettertwin' ? 11 : 0)),
			ref: 's-test-inbx/' + wish
		}))
	];
	// an ask whose letter this screen no longer has is drawn for its wish, which a letter here still speaks of
	parts['thread/inbox'].wishes.push({
		wish: 'w-asklettergone',
		thread: 'inbox',
		sender: 'resident',
		line: 'Keep the old shelf?',
		state: 'heard',
		stamps: [],
		says: [{ id: 'ask-one', quote: 'Merge the glaze', cites: 'whole' }]
	});
	parts['conversation/0'] = asks.flatMap(([, id, line, body = line], i) =>
		body ? [{ id, at: at(700 + i * 10), from: 's-test-inbx', threads: ['inbox'], body }] : []
	);
	return reindex(parts);
}

for (const width of [390, 1440]) {
	test(`an ask shows the whole message it was asked in, once, at ${width}px`, async (t) => {
		const B = await open({ parts: talk(), browserType: webkit, viewport: { width, height: 844 } });
		t.after(() => B.close());
		if (width < 800) await B.page.locator('#compose .face').click();
		const pane = B.page.locator('.conversation-messages');
		const card = (wish) => pane.locator(`[data-item="${wish}:ask"]`);
		const four = card('w-askletterfour');
		await four.waitFor();
		const shot = async (name) => {
			if (!process.env.ASK_SHOTS) return;
			await mkdir(process.env.ASK_SHOTS, { recursive: true });
			await four.evaluate((el) => el.scrollIntoView({ block: 'start' }));
			await B.page.screenshot({ path: `${process.env.ASK_SHOTS}/ask-${name}-${width}.png` });
		};
		if (process.env.ASK_BEFORE) return void (await shot('before'));

		// it waits for him, so it stands whole (his letter, 2026-12-23: the question was there, what it asked about
		// was not); Less folds it as a plain message of that length is, to its first lines and More
		const say = four.locator('[aria-expanded]');
		const body = four.locator('.body');
		equal(await say.getAttribute('aria-expanded'), 'true');
		ok(await body.evaluate((el) => el.scrollHeight <= el.clientHeight + 1), 'whole unasked');
		await four.locator('.more').click();
		equal(await say.getAttribute('aria-expanded'), 'false');
		equal(await four.locator('.more').textContent(), 'More');
		ok(await body.evaluate((el) => el.scrollHeight > el.clientHeight + 1), 'folded');
		equal(await four.locator('.body strong').first().textContent(), "Why the kiln form won't send");
		await shot('folded');

		// More: every word can be reached, the card stays where it was pressed
		const top = (l) => l.evaluate((el) => el.getBoundingClientRect().top);
		await four.locator('.more').scrollIntoViewIfNeeded();
		const pressed = await top(four);
		await four.locator('.more').click();
		equal(await say.getAttribute('aria-expanded'), 'true');
		equal(await four.locator('.more').textContent(), 'Less');
		ok(await body.evaluate((el) => el.scrollHeight <= el.clientHeight + 1), 'whole, no clamp');
		await B.page.evaluate(
			() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
		);
		ok(Math.abs((await top(four)) - pressed) <= 1, 'the card did not jump');
		equal(flat(await body.innerText()), flat(FOUR));
		const chat = flat(await pane.innerText());
		for (const line of FOUR.split('\n').map(flat).filter(Boolean))
			equal(times(chat, line), 1, 'once: ' + line);
		equal(await pane.locator('[data-letter="ask-four"]').count(), 0, 'no plain copy of it');
		await shot('open');

		// its mark, and one control to reply
		ok(/^ask · /i.test(await four.locator('.at').first().innerText()));
		equal(await four.getByText('Open', { exact: true }).count(), 0, 'its buttons say it is open');
		equal(await four.getByRole('button', { name: /^reply$/i }).count(), 1);
		await four.getByRole('button', { name: /^reply$/i }).click();
		await B.page.locator('#say').fill('The story is about Tuesday.');
		const post = B.page.waitForRequest(
			(r) => r.method() === 'POST' && r.url().endsWith('/v1/loom/letters')
		);
		await pane.page().locator('#compose .send').click();
		equal((await post).postDataJSON().re, 'ask-four');

		// one question: its words once, nothing to unfold; a long one stands whole
		equal(await card('w-askletterone1').locator('.more').count(), 0);
		equal(times(flat(await pane.innerText()), 'Merge the glaze chart?'), 1);
		equal(flat(await card('w-askletterlong').locator('.body').innerText()), LONG);
		// no letter on this screen, or one another ask's card already shows: the ask's own line
		equal(await card('w-asklettergone').locator('.ask-line').innerText(), 'Keep the old shelf?');
		equal(
			await card('w-asklettertwin').locator('.ask-line').innerText(),
			'Is the second ask in that letter still a line?'
		);
		equal(B.errors.length, 0, B.errors.join('\n'));
	});
}

test('the bar over the box goes once the ask itself is on the screen', async (t) => {
	const parts = talk();
	const calls = parts['thread/inbox'].board.calls;
	const late = calls.find((c) => c.wish === 'w-askletterone1');
	parts['thread/inbox'].board.calls = calls.filter((c) => c !== late);
	const B = await open({
		parts: reindex(parts),
		browserType: webkit,
		viewport: { width: 1440, height: 844 }
	});
	t.after(() => B.close());
	const pane = B.page.locator('.conversation-messages');
	const bar = B.page.locator(`[data-fresh="${late.wish}"]`);
	const card = pane.locator(`[data-item="${late.wish}:ask"]`);
	await pane.locator('[data-item="w-askletterfour:ask"]').waitFor();
	// the ask lands above what he reads: only the bar says so
	equal(await card.count(), 0);
	const next = talk();
	B.loom.set(next);
	await bar.waitFor();
	await card.waitFor({ state: 'attached' });
	equal(await bar.count(), 1);
	// a tap on it goes to the message, and the ask's buttons there replace the bar's
	await bar.locator('.sentence').click();
	await bar.waitFor({ state: 'detached' });
	ok(
		await card.locator('.ask-buttons').evaluate((el) => {
			const box = el.getBoundingClientRect();
			const view = el.closest('.messages').getBoundingClientRect();
			return box.top >= view.top && box.bottom <= view.bottom;
		}),
		'the ask is on the screen'
	);
	equal(B.errors.length, 0, B.errors.join('\n'));
});
