// A person's answer to an ask is visibly tied to it in the chat (self threads/ask-reply-link): a press shows its
// pick with a link to the ask, never "B &w-…"; an "other" answer carries the ask as `re` and quotes it; an ask asked
// in a letter shows once, as its card, with every choice it named. Shots: BRNRD_CHAT_FILES_SHOTS=<dir>, the dir CI already uploads.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { fixture, reindex, at } from './fixture.mjs';
import { open } from './harness.mjs';

const WISH = 'w-charlie0000000';
const ASK_LETTER = 's-test-inbx/ask01';

function parts() {
	const p = fixture();
	const inbox = p['thread/inbox'];
	const call = inbox.board.calls.find((c) => c.wish === WISH);
	// as raised on 2026-12-15: an action ask, answered by reply, three choices
	Object.assign(call, {
		letter: ASK_LETTER,
		ask_type: 'action',
		answered_by: 'reply',
		choices: ['Xcode signed in', 'Sasha pressed it', 'both done'],
		line: 'B needs Sasha once. Can you sign Xcode in tonight, and ask Sasha to press Request Access?'
	});
	p['conversation/0'] = [
		...(p['conversation/0'] ?? []),
		{
			id: ASK_LETTER,
			at: at(100),
			from: 's-test-inbx',
			to: 'person:ada',
			threads: ['inbox'],
			body: `ask ${WISH} from thread:inbox: ${call.line}\nrec: both`
		},
		{
			id: 'letter:mine:press',
			at: at(101),
			from: 'person:ada',
			to: 'inbox',
			person: true,
			threads: ['inbox'],
			body: `Sasha pressed it &${WISH}`,
			wish: WISH,
			verdict: 'agree'
		},
		{
			id: 'letter:mine:other',
			at: at(102),
			from: 'person:ada',
			to: 'inbox',
			person: true,
			threads: ['inbox'],
			body: "Hmm, I think I am an admin, so can't my user do that?",
			wish: WISH,
			verdict: 'agree',
			re: ASK_LETTER
		}
	];
	const wish = p['thread/charlie'].wishes.find((w) => w.wish === WISH);
	wish.says = [
		...(wish.says ?? []),
		{ id: ASK_LETTER, quote: 'B needs Sasha once', cites: 'whole' }
	];
	return reindex(p);
}

for (const [name, viewport] of [
	['phone', { width: 390, height: 844 }],
	['desktop', { width: 1440, height: 900 }]
]) {
	test(`${name}: the ask shows once with every choice; a press and an other answer point at it`, async (t) => {
		const B = await open({ parts: parts(), viewport });
		t.after(() => B.close());
		const { page } = B;
		let chat;
		if (name === 'phone') {
			await page.locator('#compose .face').click();
			chat = page.getByRole('region', { name: 'brnrd', exact: true });
		} else {
			await B.show('inbox');
			chat = page.locator('.desk-chat');
		}
		await chat.waitFor();
		// the press: its pick, and a link to the ask, never the raw tag
		const ref = chat.locator(`[data-ask-ref="${WISH}"]`);
		await ref.first().waitFor({ timeout: 8000 });
		const text = await chat.innerText();
		assert.ok(!text.includes('&w-'), 'no raw tag in the chat: ' + text);
		assert.ok(text.includes('Sasha pressed it'));
		// the ask's letter is not drawn beside its card
		assert.equal(await chat.locator(`[data-letter="${ASK_LETTER}"]`).count(), 0);
		// the other answer quotes the ask (not "ask w-…: " noise)
		const quote = await chat.locator('[data-letter="letter:mine:other"] .quote-words').innerText();
		assert.ok(quote.startsWith('B needs Sasha once'), quote);
		// the card carries every choice
		const labels = await chat.locator('.ask-buttons').first().locator('button').allInnerTexts();
		assert.deepEqual(labels.slice(0, 4), [
			'Xcode signed in',
			'Sasha pressed it',
			'both done',
			'other'
		]);
		const dir = process.env.BRNRD_CHAT_FILES_SHOTS;
		if (dir) {
			mkdirSync(dir, { recursive: true });
			await page.screenshot({ path: join(dir, `ask-reply-${name}.png`) });
		}
		assert.deepEqual(B.errors, []);
	});
}

for (const [width, height] of [
	[375, 812],
	[1280, 800]
]) {
	test(`chat ask links, direct reply and scoped choice at ${width}px`, async (t) => {
		const fixtureParts = parts();
		const inbox = fixtureParts['thread/inbox'];
		const live = inbox.board.calls.find(({ wish }) => wish === WISH);
		// Shape of the historical dia96 ask: a closed wish card without a source letter.
		const closedWish = 'w-historical00';
		const url = 'https://example.com/decision';
		const line = 'May I post the [single reply](' + url + ') if the rules allow?';
		inbox.board.calls.push({
			...live,
			wish: closedWish,
			letter: undefined,
			at: '2026-12-19T13:21:51Z',
			line,
			closed: { verdict: 'answered', at: '2026-12-19T13:25:39Z', letter: 'letter:mine:closed' }
		});
		const source = fixtureParts['thread/charlie'].wishes.find((wish) => wish.wish === WISH);
		fixtureParts['thread/charlie'].wishes.push({
			...source,
			wish: closedWish,
			sender: 'resident',
			line,
			says: [{ id: ASK_LETTER, quote: 'May I post', cites: 'whole' }]
		});
		const assignments = ['w-0ym2h7zq2nmp', 'w-hhjijree983t'];
		for (const wish of assignments)
			fixtureParts['thread/charlie'].wishes.push({
				...source,
				wish,
				sender: 'resident',
				parent: closedWish,
				line: 'Resident work ' + wish,
				internal_assignment: true
			});
		const B = await open({
			parts: reindex(fixtureParts),
			viewport: { width, height },
			hasTouch: width < 800,
			navigationTimeout: 90_000
		});
		t.after(() => B.close());
		const { page } = B;
		const chat = page.locator(width < 800 ? '.conversation-sheet' : '.desk-chat');
		if (width < 800) await page.locator('#compose .face').tap();
		const card = chat.locator(`[data-item="${closedWish}:ask"]`);
		await card.getByRole('link', { name: 'single reply' }).waitFor();
		assert.equal(await card.getByRole('link').getAttribute('href'), url);
		assert.equal(await card.getByText('Closed', { exact: true }).isVisible(), true);
		const chatText = await chat.innerText();
		assert.ok(!chatText.includes('[single reply]('), chatText);
		assert.equal(await card.locator('[data-act]').count(), 0);
		for (const wish of assignments) {
			const assignment = chat.locator(`[data-trace-node="${wish}"]`);
			await assignment.getByText('Resident work ' + wish).waitFor();
			assert.equal(await assignment.locator('[data-act], .ask-reply').count(), 0);
		}

		await card.scrollIntoViewIfNeeded();
		const dir = process.env.BRNRD_CHAT_FILES_SHOTS;
		if (dir) await page.screenshot({ path: join(dir, `chat-ask-${width}.png`) });

		await page.route('**/v1/loom/letters', async (route) => {
			await route.fulfill({
				json: { id: 'letter:mine:' + route.request().postDataJSON().from_draft, thread: 'inbox' }
			});
		});
		const openAsk = chat.locator(`[data-ask-letter="${ASK_LETTER}"]`);
		await openAsk.getByRole('button', { name: 'other', exact: true }).click();
		const reply = card.getByRole('button', { name: 'Reply', exact: true });
		if (width < 800) await reply.tap();
		else await reply.click();
		const editor = chat.locator('#say');
		assert.equal(await editor.evaluate((el) => document.activeElement === el), true);
		await editor.fill('Following up on this ask');
		const sentLetter = page.waitForRequest(
			(req) => req.method() === 'POST' && req.url().endsWith('/v1/loom/letters')
		);
		await chat.locator('#compose .send').click();
		const followUp = (await sentLetter).postDataJSON();
		assert.equal(followUp.wish, closedWish);
		assert.equal(followUp.verdict, undefined);
		assert.equal(followUp.re, undefined);
		// its buttons say it is open; the word is not drawn beside them
		assert.equal(
			await openAsk.getByRole('button', { name: 'other', exact: true }).isVisible(),
			true
		);
		assert.equal(await openAsk.getByText('Open', { exact: true }).count(), 0);
		// one control for a reply in one's own words: `other` while the ask is open, Reply once it is answered
		assert.equal(await openAsk.getByRole('button', { name: 'Reply', exact: true }).count(), 0);
		const sentChoice = page.waitForRequest(
			(req) => req.method() === 'POST' && req.url().endsWith('/v1/loom/letters')
		);
		await openAsk.getByRole('button', { name: 'Sasha pressed it', exact: true }).click();
		const posted = (await sentChoice).postDataJSON();
		assert.equal(posted.body, 'Sasha pressed it &' + WISH);
		assert.equal(posted.wish, WISH);
		assert.equal(posted.verdict, 'agree');
		await openAsk.getByRole('button', { name: 'Reply', exact: true }).click();
		await editor.fill('A reply to the source letter');
		const sentReply = page.waitForRequest(
			(req) => req.method() === 'POST' && req.url().endsWith('/v1/loom/letters')
		);
		await chat.locator('#compose .send').click();
		assert.equal((await sentReply).postDataJSON().re, ASK_LETTER);

		assert.deepEqual(B.errors, []);
	});
}
